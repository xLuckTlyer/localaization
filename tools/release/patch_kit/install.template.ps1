param(
    [string] $GameDir = '',
    [switch] $NonInteractive,
    [switch] $SkipProcessCheck,
    [string] $SteamLibraryVdfOverride = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-Prop {
    param(
        [object] $Obj,
        [string] $Name,
        [object] $Default = $null
    )
    if ($null -eq $Obj) { return $Default }
    $prop = $Obj.PSObject.Properties[$Name]
    if ($null -eq $prop) { return $Default }
    return $prop.Value
}

function ConvertTo-StringArray {
    param([object] $Value)
    $list = [System.Collections.Generic.List[string]]::new()
    if ($null -eq $Value) { return @() }
    foreach ($item in @($Value)) {
        if ($null -ne $item) {
            $s = [string]$item
            if (-not [string]::IsNullOrWhiteSpace($s)) {
                $list.Add($s)
            }
        }
    }
    return @($list.ToArray())
}

function Normalize-RelPath {
    param([Parameter(Mandatory = $true)] [string] $RelPath)

    $p = ($RelPath -replace '\\', '/').Trim()
    while ($p.StartsWith('./')) { $p = $p.Substring(2) }
    $p = $p.TrimStart('/')
    if ([string]::IsNullOrWhiteSpace($p)) {
        throw "Invalid empty relative path."
    }
    if ([System.IO.Path]::IsPathRooted($p) -or $p -match '^[A-Za-z]:') {
        throw "Absolute path is not allowed in manifest: $RelPath"
    }
    foreach ($seg in ($p -split '/')) {
        if ($seg -eq '..' -or $seg -eq '.') {
            throw "Unsafe path traversal segment in manifest: $RelPath"
        }
    }
    return $p
}

function Resolve-SafeChildPath {
    param(
        [Parameter(Mandatory = $true)] [string] $BaseDir,
        [Parameter(Mandatory = $true)] [string] $RelPath
    )

    $normRel = Normalize-RelPath -RelPath $RelPath
    $baseFull = [System.IO.Path]::GetFullPath($BaseDir).TrimEnd('\', '/')
    $combined = [System.IO.Path]::GetFullPath((Join-Path $baseFull ($normRel -replace '/', '\')))
    $prefix = $baseFull + '\'
    if (-not $combined.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Resolved path escapes base directory: $RelPath"
    }
    return $combined
}

function Get-StreamSha256 {
    param([Parameter(Mandatory = $true)] [string] $FilePath)

    $sha = [System.Security.Cryptography.SHA256]::Create()
    $fs = [System.IO.File]::Open($FilePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $hashBytes = $sha.ComputeHash($fs)
        return ([System.BitConverter]::ToString($hashBytes) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $fs.Dispose()
        $sha.Dispose()
    }
}

function Copy-FileStream {
    param(
        [Parameter(Mandatory = $true)] [string] $SourcePath,
        [Parameter(Mandatory = $true)] [string] $DestPath
    )

    $src = [System.IO.File]::Open($SourcePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $dst = [System.IO.File]::Open($DestPath, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        try {
            $src.CopyTo($dst)
        }
        finally {
            $dst.Dispose()
        }
    }
    finally {
        $src.Dispose()
    }
}

function Clear-ReadOnlyIfPresent {
    param([Parameter(Mandatory = $true)] [string] $FilePath)

    if (Test-Path -LiteralPath $FilePath -PathType Leaf) {
        $attrs = [System.IO.File]::GetAttributes($FilePath)
        if (($attrs -band [System.IO.FileAttributes]::ReadOnly) -ne 0) {
            [System.IO.File]::SetAttributes($FilePath, ($attrs -band (-bnot [System.IO.FileAttributes]::ReadOnly)))
        }
    }
}

function Test-GameDirMarkers {
    param(
        [Parameter(Mandatory = $true)] [string] $Dir,
        [string[]] $MarkerFiles
    )

    if ([string]::IsNullOrWhiteSpace($Dir) -or -not (Test-Path -LiteralPath $Dir -PathType Container)) {
        return $false
    }
    foreach ($marker in @($MarkerFiles)) {
        if ([string]::IsNullOrWhiteSpace($marker)) { continue }
        $markerPath = Resolve-SafeChildPath -BaseDir $Dir -RelPath $marker
        if (-not (Test-Path -LiteralPath $markerPath)) {
            return $false
        }
    }
    return $true
}

function Get-MissingMarkers {
    param(
        [Parameter(Mandatory = $true)] [string] $Dir,
        [string[]] $MarkerFiles
    )

    $missing = [System.Collections.Generic.List[string]]::new()
    foreach ($marker in @($MarkerFiles)) {
        if ([string]::IsNullOrWhiteSpace($marker)) { continue }
        $markerPath = Resolve-SafeChildPath -BaseDir $Dir -RelPath $marker
        if (-not (Test-Path -LiteralPath $markerPath)) {
            $missing.Add($marker)
        }
    }
    return @($missing.ToArray())
}

function Get-SteamLibrariesFromVdf {
    param([Parameter(Mandatory = $true)] [string] $VdfPath)

    $paths = [System.Collections.Generic.List[string]]::new()
    if (-not (Test-Path -LiteralPath $VdfPath -PathType Leaf)) {
        return @()
    }

    $lines = [System.IO.File]::ReadAllLines($VdfPath, [System.Text.Encoding]::UTF8)
    foreach ($line in $lines) {
        if ($line -match '^\s*"path"\s+"([^"]+)"\s*$') {
            $raw = $Matches[1] -replace '\\\\', '\'
            $raw = ($raw -replace '/', '\').Trim()
            if (-not [string]::IsNullOrWhiteSpace($raw)) {
                $paths.Add($raw)
            }
        }
        elseif ($line -match '^\s*"\d+"\s+"([^"]+)"\s*$') {
            $raw = $Matches[1] -replace '\\\\', '\'
            $raw = ($raw -replace '/', '\').Trim()
            if (-not [string]::IsNullOrWhiteSpace($raw)) {
                $paths.Add($raw)
            }
        }
    }
    return @($paths.ToArray())
}

function Get-SteamLibraryRoots {
    param([string] $VdfOverride = '')

    $seen = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
    $result = [System.Collections.Generic.List[string]]::new()

    $addPath = {
        param([string] $Candidate)
        if ([string]::IsNullOrWhiteSpace($Candidate)) { return }
        $norm = ($Candidate -replace '/', '\').Trim().TrimEnd('\')
        if ([string]::IsNullOrWhiteSpace($norm)) { return }
        if ($seen.Add($norm)) {
            $result.Add($norm)
        }
    }

    if (-not [string]::IsNullOrWhiteSpace($VdfOverride)) {
        $vdfTrim = $VdfOverride.Trim().Trim('"')
        foreach ($p in @(Get-SteamLibrariesFromVdf -VdfPath $vdfTrim)) {
            & $addPath $p
        }
        return @($result.ToArray())
    }

    $steamInstallRoots = [System.Collections.Generic.List[string]]::new()
    $regSpecs = @(
        @{ Path = 'HKCU:\Software\Valve\Steam'; Names = @('SteamPath', 'InstallPath') },
        @{ Path = 'HKLM:\SOFTWARE\WOW6432Node\Valve\Steam'; Names = @('InstallPath', 'SteamPath') },
        @{ Path = 'HKLM:\SOFTWARE\Valve\Steam'; Names = @('InstallPath', 'SteamPath') }
    )

    foreach ($spec in $regSpecs) {
        try {
            if (Test-Path -LiteralPath $spec.Path) {
                $props = Get-ItemProperty -LiteralPath $spec.Path -ErrorAction SilentlyContinue
                if ($null -ne $props) {
                    foreach ($propName in $spec.Names) {
                        $val = Get-Prop -Obj $props -Name $propName -Default ''
                        if (-not [string]::IsNullOrWhiteSpace([string]$val)) {
                            $steamInstallRoots.Add(([string]$val -replace '/', '\').Trim())
                        }
                    }
                }
            }
        }
        catch {
            # Ignore registry access errors on restricted hosts
        }
    }

    foreach ($steamRoot in $steamInstallRoots) {
        & $addPath $steamRoot
        $vdfCandidates = @(
            (Join-Path (Join-Path $steamRoot 'steamapps') 'libraryfolders.vdf'),
            (Join-Path (Join-Path $steamRoot 'config') 'libraryfolders.vdf')
        )
        foreach ($vdf in $vdfCandidates) {
            foreach ($libPath in @(Get-SteamLibrariesFromVdf -VdfPath $vdf)) {
                & $addPath $libPath
            }
        }
    }

    return @($result.ToArray())
}

function Find-GameDirectory {
    param(
        [string] $ExplicitGameDir,
        [string] $PkgRoot,
        [string[]] $MarkerFiles,
        [string[]] $SteamFolderNames,
        [string] $SteamVdfOverride,
        [bool] $IsNonInteractive
    )

    # Level 1: Explicit -GameDir
    if (-not [string]::IsNullOrWhiteSpace($ExplicitGameDir)) {
        $clean = $ExplicitGameDir.Trim().Trim('"')
        if (-not (Test-Path -LiteralPath $clean -PathType Container)) {
            Write-Host "[错误] 指定的游戏目录不存在：$clean"
            return $null
        }
        $resolved = (Resolve-Path -LiteralPath $clean).Path
        if (-not (Test-GameDirMarkers -Dir $resolved -MarkerFiles $MarkerFiles)) {
            $missing = @(Get-MissingMarkers -Dir $resolved -MarkerFiles $MarkerFiles)
            Write-Host "[错误] 指定目录不是有效的游戏安装目录：$resolved"
            Write-Host "       缺少关键标识文件：$($missing -join ', ')"
            return $null
        }
        Write-Host "[定位] 使用显式指定的游戏目录：$resolved"
        return $resolved
    }

    # Level 2: In-place detection (PkgRoot and its parent)
    $inPlaceCandidates = [System.Collections.Generic.List[string]]::new()
    if (-not [string]::IsNullOrWhiteSpace($PkgRoot)) {
        $inPlaceCandidates.Add($PkgRoot)
        $parent = Split-Path -Parent $PkgRoot
        if (-not [string]::IsNullOrWhiteSpace($parent)) {
            $inPlaceCandidates.Add($parent)
        }
    }
    foreach ($cand in $inPlaceCandidates) {
        if (Test-GameDirMarkers -Dir $cand -MarkerFiles $MarkerFiles) {
            $resolved = (Resolve-Path -LiteralPath $cand).Path
            Write-Host "[定位] 在补丁所在目录/父目录自动定位到游戏：$resolved"
            return $resolved
        }
    }

    # Level 3: Steam auto-detection
    if (@($SteamFolderNames).Count -gt 0) {
        $libRoots = @(Get-SteamLibraryRoots -VdfOverride $SteamVdfOverride)
        foreach ($libRoot in $libRoots) {
            $commonDir = Join-Path (Join-Path $libRoot 'steamapps') 'common'
            if (-not (Test-Path -LiteralPath $commonDir -PathType Container)) { continue }
            foreach ($folderName in @($SteamFolderNames)) {
                $cand = Join-Path $commonDir $folderName
                if (Test-GameDirMarkers -Dir $cand -MarkerFiles $MarkerFiles) {
                    $resolved = (Resolve-Path -LiteralPath $cand).Path
                    Write-Host "[定位] 通过 Steam 库自动定位到游戏：$resolved"
                    return $resolved
                }
            }
        }
    }

    # Level 4: Interactive prompt
    if ($IsNonInteractive) {
        Write-Host "[错误] 未能自动定位游戏目录（已启用 -NonInteractive）。"
        Write-Host "       请通过参数指定游戏根目录：-GameDir `"<游戏安装目录>`""
        return $null
    }

    Write-Host "[提示] 未能自动定位游戏安装目录。"
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $userInput = Read-Host "请输入或拖入游戏根目录路径（直接回车取消）"
        if ($null -eq $userInput -or [string]::IsNullOrWhiteSpace($userInput)) {
            Write-Host "[取消] 用户已取消操作。"
            return $null
        }
        $clean = $userInput.Trim().Trim('"')
        if (-not (Test-Path -LiteralPath $clean -PathType Container)) {
            Write-Host "[错误] 目录不存在：$clean"
            continue
        }
        $resolved = (Resolve-Path -LiteralPath $clean).Path
        if (Test-GameDirMarkers -Dir $resolved -MarkerFiles $MarkerFiles) {
            Write-Host "[定位] 已确认游戏目录：$resolved"
            return $resolved
        }
        $missing = @(Get-MissingMarkers -Dir $resolved -MarkerFiles $MarkerFiles)
        Write-Host "[错误] 该目录缺少关键标识文件：$($missing -join ', ')"
    }

    Write-Host "[错误] 多次输入均未定位到有效游戏目录，已中止。"
    return $null
}

function Test-NoGameProcessRunning {
    param([string[]] $ProcessNames)

    $running = [System.Collections.Generic.List[string]]::new()
    foreach ($rawName in @($ProcessNames)) {
        if ([string]::IsNullOrWhiteSpace($rawName)) { continue }
        $procName = $rawName.Trim()
        if ($procName.EndsWith('.exe', [System.StringComparison]::OrdinalIgnoreCase)) {
            $procName = $procName.Substring(0, $procName.Length - 4)
        }
        $procs = @(Get-Process -Name $procName -ErrorAction SilentlyContinue)
        foreach ($p in $procs) {
            $running.Add("$($p.ProcessName) (PID $($p.Id))")
        }
    }
    return @($running.ToArray())
}

function Test-DirectoryWritable {
    param([Parameter(Mandatory = $true)] [string] $DirPath)

    $probeName = ".zh_patch_write_probe_" + [guid]::NewGuid().ToString('N') + ".tmp"
    $probePath = Join-Path $DirPath $probeName
    try {
        $fs = [System.IO.File]::Open($probePath, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        $fs.Dispose()
        Remove-Item -LiteralPath $probePath -Force
        return $true
    }
    catch {
        if (Test-Path -LiteralPath $probePath) {
            try { Remove-Item -LiteralPath $probePath -Force -ErrorAction SilentlyContinue } catch {}
        }
        return $false
    }
}

function Ensure-ParentDirsTracked {
    param(
        [Parameter(Mandatory = $true)] [string] $GameRoot,
        [Parameter(Mandatory = $true)] [string] $TargetRelPath,
        [AllowEmptyCollection()]
        [System.Collections.Generic.List[string]] $CreatedDirs,
        [System.Collections.Generic.HashSet[string]] $CreatedDirSet
    )

    $parts = @($TargetRelPath -split '/')
    if ($parts.Count -le 1) { return }

    $currentRel = ''
    for ($i = 0; $i -lt ($parts.Count - 1); $i++) {
        if ($i -eq 0) { $currentRel = $parts[$i] } else { $currentRel = "$currentRel/$($parts[$i])" }
        $currentAbs = Resolve-SafeChildPath -BaseDir $GameRoot -RelPath $currentRel
        if (-not (Test-Path -LiteralPath $currentAbs -PathType Container)) {
            [System.IO.Directory]::CreateDirectory($currentAbs) | Out-Null
            if ($CreatedDirSet.Add($currentRel)) {
                $CreatedDirs.Add($currentRel)
            }
        }
    }
}

function Invoke-DiffDecode {
    param(
        [Parameter(Mandatory = $true)] [string] $ToolPath,
        [Parameter(Mandatory = $true)] [string] $OrigPath,
        [Parameter(Mandatory = $true)] [string] $DeltaPath,
        [Parameter(Mandatory = $true)] [string] $OutTmpPath
    )

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($ToolPath.EndsWith('.ps1', [System.StringComparison]::OrdinalIgnoreCase)) {
            $output = @(& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $ToolPath -d -f -s $OrigPath $DeltaPath $OutTmpPath 2>&1)
        }
        else {
            $output = @(& $ToolPath -d -f -s $OrigPath $DeltaPath $OutTmpPath 2>&1)
        }
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }

    return [pscustomobject]@{
        exitCode = $code
        output   = ($output -join "`n")
    }
}

# --- Main ---

$ToolsDir = $PSScriptRoot
$PkgRoot = Split-Path -Parent $ToolsDir
$ManifestPath = Join-Path $ToolsDir 'patch_manifest.json'

if (-not (Test-Path -LiteralPath $ManifestPath -PathType Leaf)) {
    Write-Host "[错误] 缺少清单文件：$ManifestPath"
    Write-Host "       请确认已将压缩包完整解压后再运行。"
    exit 1
}

try {
    $manifestRaw = [System.IO.File]::ReadAllText($ManifestPath, [System.Text.Encoding]::UTF8)
    $manifest = $manifestRaw | ConvertFrom-Json
}
catch {
    Write-Host "[错误] 无法解析 patch_manifest.json：$($_.Exception.Message)"
    exit 1
}

$patchId = [string](Get-Prop $manifest 'patchId' '')
$gameSlug = [string](Get-Prop $manifest 'gameSlug' $patchId)
$gameName = [string](Get-Prop $manifest 'gameName' '')
$gameNameZh = [string](Get-Prop $manifest 'gameNameZh' '')
$patchVersion = [string](Get-Prop $manifest 'patchVersion' '')
$mode = [string](Get-Prop $manifest 'mode' '')
$backupDirName = [string](Get-Prop $manifest 'backupDirName' ("_zh_patch_backup_" + $gameSlug))
$diffToolRel = [string](Get-Prop $manifest 'diffTool' 'xdelta3.exe')
$markerFiles = @(ConvertTo-StringArray (Get-Prop $manifest 'markerFiles' @()))
$steamFolderNames = @(ConvertTo-StringArray (Get-Prop $manifest 'steamFolderNames' @()))
$processNames = @(ConvertTo-StringArray (Get-Prop $manifest 'processNames' @()))
$runtimeNotes = @(ConvertTo-StringArray (Get-Prop $manifest 'runtimeNotes' @()))
$launcherObj = Get-Prop $manifest 'launcherNames' $null
$installLauncherName = [string](Get-Prop $launcherObj 'install' '安装汉化.bat')
$uninstallLauncherName = [string](Get-Prop $launcherObj 'uninstall' '卸载汉化.bat')
$entries = @(Get-Prop $manifest 'entries' @())

$displayName = if (-not [string]::IsNullOrWhiteSpace($gameNameZh)) { "$gameNameZh ($gameName)" } else { $gameName }
Write-Host "============================================================"
Write-Host "  汉化补丁安装程序 - $displayName"
Write-Host "  版本：$patchVersion | 模式：$mode"
Write-Host "============================================================"

if ($entries.Count -eq 0) {
    Write-Host "[错误] patch_manifest.json 中没有任何补丁条目。"
    exit 1
}

if ([string]::IsNullOrWhiteSpace($backupDirName) -or $backupDirName -match '[\\/:\*\?"<>\|]') {
    Write-Host "[错误] patch_manifest.json 中的 backupDirName 非法：$backupDirName"
    exit 1
}

# Step 1: 4-level game directory detection
$resolvedGameDir = Find-GameDirectory `
    -ExplicitGameDir $GameDir `
    -PkgRoot $PkgRoot `
    -MarkerFiles $markerFiles `
    -SteamFolderNames $steamFolderNames `
    -SteamVdfOverride $SteamLibraryVdfOverride `
    -IsNonInteractive ([bool]$NonInteractive)

if ([string]::IsNullOrWhiteSpace($resolvedGameDir)) {
    exit 1
}

# Step 2: Running process check (zero modifications before pass)
if (-not $SkipProcessCheck) {
    $runningProcs = @(Test-NoGameProcessRunning -ProcessNames $processNames)
    if ($runningProcs.Count -gt 0) {
        Write-Host "[错误] 检测到游戏正在运行：$($runningProcs -join ', ')"
        Write-Host "       请先完全关闭游戏，再重新运行安装程序。"
        Write-Host "       本次未对游戏目录做任何改动。"
        exit 4
    }
}

# Step 3: Write permission probe (zero modifications before pass)
if (-not (Test-DirectoryWritable -DirPath $resolvedGameDir)) {
    Write-Host "[错误] 当前没有向游戏目录写入文件的权限：$resolvedGameDir"
    Write-Host "       如果游戏安装在 Program Files 等系统受保护目录，Windows UAC 会拦截普通权限写入。"
    Write-Host "       请右键点击「$installLauncherName」-> 选择「以管理员身份运行」后重试。"
    Write-Host "       本次未对游戏目录做任何改动。"
    exit 5
}

# Step 4: Validate package payload & diff tool availability before touching game directory
$hasDiffEntries = $false
$normalizedEntries = [System.Collections.Generic.List[object]]::new()
foreach ($entry in $entries) {
    $kind = [string](Get-Prop $entry 'kind' '')
    if ($kind -notin @('diff', 'copy', 'add')) {
        Write-Host "[错误] 清单中存在不支持的条目类型：$kind"
        exit 1
    }
    $targetRel = Normalize-RelPath -RelPath ([string](Get-Prop $entry 'targetRelPath' ''))
    $payloadRel = Normalize-RelPath -RelPath ([string](Get-Prop $entry 'payloadPath' ''))
    $payloadAbs = Resolve-SafeChildPath -BaseDir $PkgRoot -RelPath $payloadRel
    if (-not (Test-Path -LiteralPath $payloadAbs -PathType Leaf)) {
        Write-Host "[错误] 补丁包内缺少载荷文件：$payloadRel"
        Write-Host "       请重新下载或完整解压补丁包后重试。本次未对游戏目录做任何改动。"
        exit 1
    }
    $targetSha = ([string](Get-Prop $entry 'targetSha256' '')).Trim().ToLowerInvariant()
    if ($targetSha -notmatch '^[a-f0-9]{64}$') {
        Write-Host "[错误] 清单条目缺少合法 targetSha256：$targetRel"
        exit 1
    }
    $origShaRaw = Get-Prop $entry 'origSha256' $null
    $origSha = if ($null -ne $origShaRaw) { ([string]$origShaRaw).Trim().ToLowerInvariant() } else { '' }
    if ($kind -eq 'diff') {
        $hasDiffEntries = $true
        if ($origSha -notmatch '^[a-f0-9]{64}$') {
            Write-Host "[错误] diff 条目缺少合法 origSha256：$targetRel"
            exit 1
        }
    }
    $dstAbs = Resolve-SafeChildPath -BaseDir $resolvedGameDir -RelPath $targetRel
    $normalizedEntries.Add([pscustomobject]@{
        kind                   = $kind
        targetRelPath          = $targetRel
        payloadRelPath         = $payloadRel
        payloadAbsPath         = $payloadAbs
        dstAbsPath             = $dstAbs
        origSha256             = $origSha
        targetSha256           = $targetSha
        allowMissingOrig       = [bool](Get-Prop $entry 'allowMissingOrig' $false)
        allowOverwriteExisting = [bool](Get-Prop $entry 'allowOverwriteExisting' $false)
    })
}

$diffToolAbs = ''
if ($hasDiffEntries) {
    if ([string]::IsNullOrWhiteSpace($diffToolRel)) {
        Write-Host "[错误] 清单包含 diff 条目，但未声明 diffTool。"
        exit 1
    }
    $diffToolAbs = Resolve-SafeChildPath -BaseDir $ToolsDir -RelPath $diffToolRel
    if (-not (Test-Path -LiteralPath $diffToolAbs -PathType Leaf)) {
        Write-Host "[错误] 缺少差分工具：$diffToolAbs"
        Write-Host "       本次未对游戏目录做任何改动。"
        exit 1
    }
}

# Step 5: Three-state idempotency & version guard (zero modifications before pass)
$statePath = Join-Path $resolvedGameDir 'zh_patch_installed.json'
if (Test-Path -LiteralPath $statePath -PathType Leaf) {
    try {
        $installedState = ([System.IO.File]::ReadAllText($statePath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json
    }
    catch {
        Write-Host "[错误] 检测到已存在的 zh_patch_installed.json 但无法解析：$($_.Exception.Message)"
        Write-Host "       请先运行卸载或通过 Steam 验证游戏文件完整性还原后重试。本次未对游戏目录做任何改动。"
        exit 3
    }

    $installedVersion = [string](Get-Prop $installedState 'patchVersion' '')
    $installedPatchId = [string](Get-Prop $installedState 'patchId' '')
    if (($installedVersion -ne $patchVersion) -or ((-not [string]::IsNullOrWhiteSpace($installedPatchId)) -and ($installedPatchId -ne $patchId))) {
        Write-Host "[提示] 检测到游戏目录已安装其他版本补丁："
        Write-Host "       已装版本：$installedVersion (patchId: $installedPatchId)"
        Write-Host "       当前版本：$patchVersion (patchId: $patchId)"
        Write-Host "       请先运行旧版「$uninstallLauncherName」恢复原版，再安装新版本。"
        Write-Host "       本次未对游戏目录做任何改动。"
        exit 3
    }
}

# Check if ALL entries already match targetSha256 (idempotent fast path)
$allAlreadyTarget = $true
foreach ($item in $normalizedEntries) {
    if (-not (Test-Path -LiteralPath $item.dstAbsPath -PathType Leaf)) {
        $allAlreadyTarget = $false
        break
    }
    $curSha = Get-StreamSha256 -FilePath $item.dstAbsPath
    if ($curSha -ne $item.targetSha256) {
        $allAlreadyTarget = $false
        break
    }
}

if ($allAlreadyTarget) {
    Write-Host "[完成] 已安装本版本补丁（$patchVersion），无需重复操作。"
    Write-Host "       未做任何改动，既有原版备份保持不变。"
    exit 0
}

# Validate original files & target conflicts before ANY write
$mismatches = [System.Collections.Generic.List[string]]::new()
foreach ($item in $normalizedEntries) {
    $exists = Test-Path -LiteralPath $item.dstAbsPath -PathType Leaf
    if ($item.kind -eq 'diff') {
        if (-not $exists) {
            $mismatches.Add("[缺失原文件] $($item.targetRelPath)")
        }
        else {
            $curSha = Get-StreamSha256 -FilePath $item.dstAbsPath
            if ($curSha -ne $item.origSha256) {
                $mismatches.Add("[原版哈希不符] $($item.targetRelPath) (期望 $($item.origSha256.Substring(0,12))..., 实际 $($curSha.Substring(0,12))...)")
            }
        }
    }
    elseif ($item.kind -eq 'copy') {
        if (-not $exists) {
            if (-not $item.allowMissingOrig) {
                $mismatches.Add("[缺失原文件] $($item.targetRelPath)")
            }
        }
        elseif ((-not $item.allowMissingOrig) -and (-not [string]::IsNullOrWhiteSpace($item.origSha256))) {
            $curSha = Get-StreamSha256 -FilePath $item.dstAbsPath
            if ($curSha -ne $item.origSha256) {
                $mismatches.Add("[原版哈希不符] $($item.targetRelPath) (期望 $($item.origSha256.Substring(0,12))..., 实际 $($curSha.Substring(0,12))...)")
            }
        }
    }
    elseif ($item.kind -eq 'add') {
        if ($exists -and (-not $item.allowOverwriteExisting)) {
            $curSha = Get-StreamSha256 -FilePath $item.dstAbsPath
            if ($curSha -ne $item.targetSha256) {
                $mismatches.Add("[目标文件冲突] $($item.targetRelPath) 已存在不同文件，为防止覆盖用户/其他 Mod 文件已中止")
            }
        }
    }
}

if ($mismatches.Count -gt 0) {
    Write-Host "[错误] 安装前原版校验未通过，共 $($mismatches.Count) 项不符："
    $limit = [Math]::Min(12, $mismatches.Count)
    for ($i = 0; $i -lt $limit; $i++) {
        Write-Host "  - $($mismatches[$i])"
    }
    if ($mismatches.Count -gt 12) {
        Write-Host "  ... 其余 $($mismatches.Count - 12) 项未展开"
    }
    Write-Host ""
    Write-Host "本次未对游戏目录做任何改动。"
    Write-Host "建议：在 Steam 中右键游戏 -> 属性 -> 已安装文件 -> 点击「验证游戏文件的完整性」还原原版后重试。"
    Write-Host "如曾安装旧版补丁或其它 Mod，请先运行卸载脚本清理后再安装。"
    exit 2
}

# Step 6: Two-phase atomic apply (Phase A: build & verify all .zh_tmp; Phase B: backup + atomic move; Phase C: write state)
$backupRoot = Join-Path $resolvedGameDir $backupDirName
$createdDirs = [System.Collections.Generic.List[string]]::new()
$createdDirSet = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
$stagedOps = [System.Collections.Generic.List[object]]::new()
$backedUpFiles = [System.Collections.Generic.List[string]]::new()
$addedFiles = [System.Collections.Generic.List[string]]::new()
$committed = $false

try {
    # Phase A: Stage every entry to <dst>.zh_tmp and verify streaming SHA-256 == targetSha256 BEFORE replacing ANY game file
    Write-Host "[进度] 正在准备并校验 $($normalizedEntries.Count) 个补丁文件..."
    foreach ($item in $normalizedEntries) {
        $existedBefore = Test-Path -LiteralPath $item.dstAbsPath -PathType Leaf
        Ensure-ParentDirsTracked `
            -GameRoot $resolvedGameDir `
            -TargetRelPath $item.targetRelPath `
            -CreatedDirs $createdDirs `
            -CreatedDirSet $createdDirSet

        $tmpPath = "$($item.dstAbsPath).zh_tmp"
        if (Test-Path -LiteralPath $tmpPath) {
            Clear-ReadOnlyIfPresent -FilePath $tmpPath
            Remove-Item -LiteralPath $tmpPath -Force
        }

        $stagedOps.Add([pscustomobject]@{
            item          = $item
            tmpPath       = $tmpPath
            existedBefore = $existedBefore
        })

        if ($item.kind -eq 'diff') {
            $res = Invoke-DiffDecode -ToolPath $diffToolAbs -OrigPath $item.dstAbsPath -DeltaPath $item.payloadAbsPath -OutTmpPath $tmpPath
            if ($res.exitCode -ne 0 -or -not (Test-Path -LiteralPath $tmpPath -PathType Leaf)) {
                throw "差分还原失败 [$($item.targetRelPath)] (exitCode=$($res.exitCode)): $($res.output)"
            }
        }
        else {
            Copy-FileStream -SourcePath $item.payloadAbsPath -DestPath $tmpPath
        }

        $actualSha = Get-StreamSha256 -FilePath $tmpPath
        if ($actualSha -ne $item.targetSha256) {
            throw "生成文件哈希校验失败 [$($item.targetRelPath)]：期望 $($item.targetSha256)，实际 $actualSha。补丁包可能已损坏。"
        }
    }

    # Phase B: Backup pre-existing original files (never overwrite existing backup) and atomically replace targets
    foreach ($op in $stagedOps) {
        if ($op.existedBefore) {
            $backupFileAbs = Resolve-SafeChildPath -BaseDir $backupRoot -RelPath $op.item.targetRelPath
            $backupParent = Split-Path -Parent $backupFileAbs
            if (-not (Test-Path -LiteralPath $backupParent -PathType Container)) {
                [System.IO.Directory]::CreateDirectory($backupParent) | Out-Null
            }
            if (-not (Test-Path -LiteralPath $backupFileAbs -PathType Leaf)) {
                Copy-FileStream -SourcePath $op.item.dstAbsPath -DestPath $backupFileAbs
            }
            $backedUpFiles.Add($op.item.targetRelPath)
        }
        else {
            $addedFiles.Add($op.item.targetRelPath)
        }
    }

    foreach ($op in $stagedOps) {
        Clear-ReadOnlyIfPresent -FilePath $op.item.dstAbsPath
        Clear-ReadOnlyIfPresent -FilePath $op.tmpPath
        Move-Item -LiteralPath $op.tmpPath -Destination $op.item.dstAbsPath -Force
    }

    # Phase C: Write zh_patch_installed.json atomically
    $stateObj = [ordered]@{
        schemaVersion  = 1
        patchId        = $patchId
        gameSlug       = $gameSlug
        gameName       = $gameName
        gameNameZh     = $gameNameZh
        patchVersion   = $patchVersion
        mode           = $mode
        installedAtUtc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
        backupDirName  = $backupDirName
        backedUpFiles  = @($backedUpFiles.ToArray())
        addedFiles     = @($addedFiles.ToArray())
        createdDirs    = @($createdDirs.ToArray())
    }
    $stateJson = $stateObj | ConvertTo-Json -Depth 10
    $stateTmp = "$statePath.zh_tmp"
    [System.IO.File]::WriteAllText($stateTmp, $stateJson, [System.Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $stateTmp -Destination $statePath -Force

    $committed = $true
}
catch {
    Write-Host "[错误] 安装失败：$($_.Exception.Message)"
    Write-Host "       已自动清理临时文件；原版游戏文件未受损。"
    foreach ($op in $stagedOps) {
        if (Test-Path -LiteralPath $op.tmpPath) {
            try {
                Clear-ReadOnlyIfPresent -FilePath $op.tmpPath
                Remove-Item -LiteralPath $op.tmpPath -Force -ErrorAction SilentlyContinue
            }
            catch {}
        }
    }
    if (-not $committed) {
        # Remove empty directories created during Phase A (deepest to shallowest)
        $sortedCreated = @($createdDirs | Sort-Object @{ Expression = { (@($_ -split '/')).Count }; Descending = $true }, @{ Expression = { $_.Length }; Descending = $true })
        foreach ($relDir in $sortedCreated) {
            $dirAbs = Resolve-SafeChildPath -BaseDir $resolvedGameDir -RelPath $relDir
            if (Test-Path -LiteralPath $dirAbs -PathType Container) {
                $children = @(Get-ChildItem -LiteralPath $dirAbs -Force -ErrorAction SilentlyContinue)
                if ($children.Count -eq 0) {
                    try { Remove-Item -LiteralPath $dirAbs -Force -ErrorAction SilentlyContinue } catch {}
                }
            }
        }
    }
    exit 1
}
finally {
    foreach ($op in $stagedOps) {
        if (Test-Path -LiteralPath $op.tmpPath) {
            try {
                Clear-ReadOnlyIfPresent -FilePath $op.tmpPath
                Remove-Item -LiteralPath $op.tmpPath -Force -ErrorAction SilentlyContinue
            }
            catch {}
        }
    }
    $stateTmpCleanup = "$statePath.zh_tmp"
    if (Test-Path -LiteralPath $stateTmpCleanup) {
        try { Remove-Item -LiteralPath $stateTmpCleanup -Force -ErrorAction SilentlyContinue } catch {}
    }
}

$diffCount = @($normalizedEntries | Where-Object { $_.kind -eq 'diff' }).Count
$copyCount = @($normalizedEntries | Where-Object { $_.kind -eq 'copy' }).Count
$addCount = @($normalizedEntries | Where-Object { $_.kind -eq 'add' }).Count

Write-Host ""
Write-Host "============================================================"
Write-Host "  [成功] 汉化补丁安装完成！"
Write-Host "  游戏目录：$resolvedGameDir"
Write-Host "  补丁版本：$patchVersion ($mode)"
Write-Host "  处理统计：差分 $diffCount 项，替换 $copyCount 项，新增 $addCount 项"
if ($backedUpFiles.Count -gt 0) {
    Write-Host "  原版备份：$backupRoot"
}
Write-Host "  卸载方法：运行「$uninstallLauncherName」即可还原原版并清理新增文件。"
if ($runtimeNotes.Count -gt 0) {
    Write-Host ""
    Write-Host "  运行提示："
    foreach ($note in $runtimeNotes) {
        Write-Host "  - $note"
    }
}
Write-Host "============================================================"
exit 0
