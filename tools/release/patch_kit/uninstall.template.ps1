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
        throw "Absolute path is not allowed: $RelPath"
    }
    foreach ($seg in ($p -split '/')) {
        if ($seg -eq '..' -or $seg -eq '.') {
            throw "Unsafe path traversal segment: $RelPath"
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

function Restore-FileAtomically {
    param(
        [Parameter(Mandatory = $true)] [string] $BackupPath,
        [Parameter(Mandatory = $true)] [string] $TargetPath
    )

    $parentDir = Split-Path -Parent $TargetPath
    if (-not (Test-Path -LiteralPath $parentDir -PathType Container)) {
        [System.IO.Directory]::CreateDirectory($parentDir) | Out-Null
    }

    $expectedSha = Get-StreamSha256 -FilePath $BackupPath
    $tmpPath = "$TargetPath.zh_restore_tmp"
    try {
        Copy-FileStream -SourcePath $BackupPath -DestPath $tmpPath
        $actualSha = Get-StreamSha256 -FilePath $tmpPath
        if ($actualSha -ne $expectedSha) {
            throw "还原校验失败：$TargetPath"
        }
        Clear-ReadOnlyIfPresent -FilePath $TargetPath
        Clear-ReadOnlyIfPresent -FilePath $tmpPath
        Move-Item -LiteralPath $tmpPath -Destination $TargetPath -Force
    }
    finally {
        if (Test-Path -LiteralPath $tmpPath) {
            try {
                Clear-ReadOnlyIfPresent -FilePath $tmpPath
                Remove-Item -LiteralPath $tmpPath -Force -ErrorAction SilentlyContinue
            }
            catch {}
        }
    }
}

function Remove-EmptyDirsDeepFirst {
    param(
        [Parameter(Mandatory = $true)] [string] $GameRoot,
        [string[]] $RelDirs
    )

    $sorted = @($RelDirs | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } |
        ForEach-Object { Normalize-RelPath -RelPath $_ } |
        Sort-Object -Unique |
        Sort-Object @{ Expression = { (@($_ -split '/')).Count }; Descending = $true }, @{ Expression = { $_.Length }; Descending = $true })

    foreach ($relDir in $sorted) {
        $dirAbs = Resolve-SafeChildPath -BaseDir $GameRoot -RelPath $relDir
        if (Test-Path -LiteralPath $dirAbs -PathType Container) {
            $children = @(Get-ChildItem -LiteralPath $dirAbs -Force -ErrorAction SilentlyContinue)
            if ($children.Count -eq 0) {
                Remove-Item -LiteralPath $dirAbs -Force
            }
        }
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
$manifestBackupDirName = [string](Get-Prop $manifest 'backupDirName' ("_zh_patch_backup_" + $gameSlug))
$markerFiles = @(ConvertTo-StringArray (Get-Prop $manifest 'markerFiles' @()))
$steamFolderNames = @(ConvertTo-StringArray (Get-Prop $manifest 'steamFolderNames' @()))
$processNames = @(ConvertTo-StringArray (Get-Prop $manifest 'processNames' @()))
$launcherObj = Get-Prop $manifest 'launcherNames' $null
$uninstallLauncherName = [string](Get-Prop $launcherObj 'uninstall' '卸载汉化.bat')
$manifestEntries = @(Get-Prop $manifest 'entries' @())

$displayName = if (-not [string]::IsNullOrWhiteSpace($gameNameZh)) { "$gameNameZh ($gameName)" } else { $gameName }
Write-Host "============================================================"
Write-Host "  汉化补丁卸载程序 - $displayName"
Write-Host "  补丁包版本：$patchVersion"
Write-Host "============================================================"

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

# Step 2: Running process check
if (-not $SkipProcessCheck) {
    $runningProcs = @(Test-NoGameProcessRunning -ProcessNames $processNames)
    if ($runningProcs.Count -gt 0) {
        Write-Host "[错误] 检测到游戏正在运行：$($runningProcs -join ', ')"
        Write-Host "       请先完全关闭游戏，再重新运行卸载程序。"
        Write-Host "       本次未对游戏目录做任何改动。"
        exit 4
    }
}

# Step 3: Write permission probe
if (-not (Test-DirectoryWritable -DirPath $resolvedGameDir)) {
    Write-Host "[错误] 当前没有向游戏目录写入文件的权限：$resolvedGameDir"
    Write-Host "       如果游戏安装在 Program Files 等系统受保护目录，Windows UAC 会拦截普通权限写入。"
    Write-Host "       请右键点击「$uninstallLauncherName」-> 选择「以管理员身份运行」后重试。"
    Write-Host "       本次未对游戏目录做任何改动。"
    exit 5
}

$statePath = Join-Path $resolvedGameDir 'zh_patch_installed.json'
$fallbackBackupRoot = Join-Path $resolvedGameDir $manifestBackupDirName

if (Test-Path -LiteralPath $statePath -PathType Leaf) {
    try {
        $state = ([System.IO.File]::ReadAllText($statePath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json
    }
    catch {
        Write-Host "[错误] 无法解析安装记录 zh_patch_installed.json：$($_.Exception.Message)"
        exit 1
    }

    $backupDirName = [string](Get-Prop $state 'backupDirName' $manifestBackupDirName)
    if ([string]::IsNullOrWhiteSpace($backupDirName) -or $backupDirName -match '[\\/:\*\?"<>\|]') {
        Write-Host "[错误] 安装记录中的 backupDirName 非法：$backupDirName"
        exit 1
    }
    $backupRoot = Join-Path $resolvedGameDir $backupDirName
    $backedUpFiles = @(ConvertTo-StringArray (Get-Prop $state 'backedUpFiles' @()))
    $addedFiles = @(ConvertTo-StringArray (Get-Prop $state 'addedFiles' @()))
    $createdDirs = @(ConvertTo-StringArray (Get-Prop $state 'createdDirs' @()))

    # Pre-verify every backup file is present and readable BEFORE modifying anything
    $missingBackups = [System.Collections.Generic.List[string]]::new()
    $restorePairs = [System.Collections.Generic.List[object]]::new()
    foreach ($rel in $backedUpFiles) {
        $normRel = Normalize-RelPath -RelPath $rel
        $bakAbs = Resolve-SafeChildPath -BaseDir $backupRoot -RelPath $normRel
        $dstAbs = Resolve-SafeChildPath -BaseDir $resolvedGameDir -RelPath $normRel
        if (-not (Test-Path -LiteralPath $bakAbs -PathType Leaf)) {
            $missingBackups.Add($normRel)
        }
        else {
            # Verify readable stream
            try {
                $testFs = [System.IO.File]::Open($bakAbs, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
                $testFs.Dispose()
            }
            catch {
                $missingBackups.Add("$normRel (不可读)")
                continue
            }
            $restorePairs.Add([pscustomobject]@{ rel = $normRel; bak = $bakAbs; dst = $dstAbs })
        }
    }

    if ($missingBackups.Count -gt 0) {
        Write-Host "[错误] 备份目录缺少或无法读取以下原版备份文件，已中止卸载以防止半残状态："
        foreach ($mb in $missingBackups) {
            Write-Host "  - $mb"
        }
        Write-Host "建议：使用 Steam「验证游戏文件的完整性」还原原版文件。"
        exit 1
    }

    # Restore backed-up files atomically
    $restoredCount = 0
    foreach ($pair in $restorePairs) {
        Restore-FileAtomically -BackupPath $pair.bak -TargetPath $pair.dst
        $restoredCount++
    }

    # Remove added files recorded in manifest state
    $removedCount = 0
    foreach ($rel in $addedFiles) {
        $normRel = Normalize-RelPath -RelPath $rel
        $targetAbs = Resolve-SafeChildPath -BaseDir $resolvedGameDir -RelPath $normRel
        if (Test-Path -LiteralPath $targetAbs -PathType Leaf) {
            Clear-ReadOnlyIfPresent -FilePath $targetAbs
            Remove-Item -LiteralPath $targetAbs -Force
            $removedCount++
        }
    }

    # Remove newly created directories that are now empty (deepest to shallowest)
    if ($createdDirs.Count -gt 0) {
        Remove-EmptyDirsDeepFirst -GameRoot $resolvedGameDir -RelDirs $createdDirs
    }

    # Remove backup directory and installed state file
    if (Test-Path -LiteralPath $backupRoot -PathType Container) {
        Remove-Item -LiteralPath $backupRoot -Recurse -Force
    }
    Clear-ReadOnlyIfPresent -FilePath $statePath
    Remove-Item -LiteralPath $statePath -Force

    Write-Host ""
    Write-Host "============================================================"
    Write-Host "  [成功] 汉化补丁卸载完成，已还原游戏原版！"
    Write-Host "  游戏目录：$resolvedGameDir"
    Write-Host "  已还原原版文件：$restoredCount 项，已清理新增文件：$removedCount 项"
    Write-Host "============================================================"
    exit 0
}
elseif (Test-Path -LiteralPath $fallbackBackupRoot -PathType Container) {
    # Fallback recovery when zh_patch_installed.json is missing but backup folder exists
    Write-Host "[提示] 未找到 zh_patch_installed.json，但检测到原版备份目录：$fallbackBackupRoot"
    Write-Host "       将基于备份目录与 tools/patch_manifest.json 尝试恢复原版..."

    $backupFull = [System.IO.Path]::GetFullPath($fallbackBackupRoot).TrimEnd('\', '/')
    $backupFiles = @(Get-ChildItem -LiteralPath $fallbackBackupRoot -Recurse -File -Force)
    $restoredCount = 0
    foreach ($bf in $backupFiles) {
        $rel = $bf.FullName.Substring($backupFull.Length + 1) -replace '\\', '/'
        $dstAbs = Resolve-SafeChildPath -BaseDir $resolvedGameDir -RelPath $rel
        Restore-FileAtomically -BackupPath $bf.FullName -TargetPath $dstAbs
        $restoredCount++
    }

    $removedCount = 0
    $candidateEmptyDirs = [System.Collections.Generic.List[string]]::new()
    foreach ($entry in $manifestEntries) {
        $kind = [string](Get-Prop $entry 'kind' '')
        if ($kind -ne 'add') { continue }
        $targetRel = Normalize-RelPath -RelPath ([string](Get-Prop $entry 'targetRelPath' ''))
        $expectedTargetSha = ([string](Get-Prop $entry 'targetSha256' '')).Trim().ToLowerInvariant()
        $dstAbs = Resolve-SafeChildPath -BaseDir $resolvedGameDir -RelPath $targetRel
        if (Test-Path -LiteralPath $dstAbs -PathType Leaf) {
            $curSha = Get-StreamSha256 -FilePath $dstAbs
            if ($curSha -eq $expectedTargetSha) {
                Clear-ReadOnlyIfPresent -FilePath $dstAbs
                Remove-Item -LiteralPath $dstAbs -Force
                $removedCount++
                $parts = @($targetRel -split '/')
                $acc = ''
                for ($i = 0; $i -lt ($parts.Count - 1); $i++) {
                    $acc = if ($i -eq 0) { $parts[$i] } else { "$acc/$($parts[$i])" }
                    $candidateEmptyDirs.Add($acc)
                }
            }
        }
    }

    if ($candidateEmptyDirs.Count -gt 0) {
        Remove-EmptyDirsDeepFirst -GameRoot $resolvedGameDir -RelDirs @($candidateEmptyDirs.ToArray())
    }

    Remove-Item -LiteralPath $fallbackBackupRoot -Recurse -Force

    Write-Host ""
    Write-Host "============================================================"
    Write-Host "  [成功] 已通过回退模式完成原版恢复！"
    Write-Host "  已还原备份文件：$restoredCount 项，已清理匹配的新增文件：$removedCount 项"
    Write-Host "============================================================"
    exit 0
}
else {
    Write-Host "[提示] 未检测到已安装的汉化补丁（未找到安装记录与备份目录），无需卸载。"
    exit 0
}
