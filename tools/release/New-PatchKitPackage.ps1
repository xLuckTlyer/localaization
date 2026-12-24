param(
    [Parameter(Mandatory = $true)]
    [string] $SpecPath,

    [Parameter(Mandatory = $true)]
    [string] $OutFile,

    [switch] $Force,

    [switch] $SkipValidation
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$ScriptDir = $PSScriptRoot
$PatchKitDir = Join-Path $ScriptDir 'patch_kit'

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

function Ensure-Directory {
    param([Parameter(Mandatory = $true)] [string] $Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        [System.IO.Directory]::CreateDirectory($Path) | Out-Null
    }
}

function Normalize-RelPath {
    param([Parameter(Mandatory = $true)] [string] $RelPath)

    $p = ($RelPath -replace '\\', '/').Trim()
    while ($p.StartsWith('./')) { $p = $p.Substring(2) }
    $p = $p.TrimStart('/')
    if ([string]::IsNullOrWhiteSpace($p)) {
        throw "Empty relative path is not allowed."
    }
    if ([System.IO.Path]::IsPathRooted($p) -or $p -match '^[A-Za-z]:') {
        throw "Absolute path is not allowed for targetRelPath: $RelPath"
    }
    foreach ($seg in ($p -split '/')) {
        if ($seg -eq '..' -or $seg -eq '.' -or [string]::IsNullOrWhiteSpace($seg)) {
            throw "Invalid path segment in relative path: $RelPath"
        }
    }
    return $p
}

function Resolve-SpecRelativePath {
    param(
        [Parameter(Mandatory = $true)] [string] $SpecDir,
        [Parameter(Mandatory = $true)] [string] $Candidate
    )

    if ([System.IO.Path]::IsPathRooted($Candidate)) {
        return [System.IO.Path]::GetFullPath($Candidate)
    }
    return [System.IO.Path]::GetFullPath((Join-Path $SpecDir $Candidate))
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

    $parent = Split-Path -Parent $DestPath
    if (-not [string]::IsNullOrWhiteSpace($parent)) {
        Ensure-Directory -Path $parent
    }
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

function Write-Utf8BomCrlf {
    param(
        [Parameter(Mandatory = $true)] [string] $Path,
        [Parameter(Mandatory = $true)] [string] $Content
    )

    $parent = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($parent)) {
        Ensure-Directory -Path $parent
    }
    $normalized = ($Content -replace "`r`n", "`n" -replace "`r", "`n") -replace "`n", "`r`n"
    [System.IO.File]::WriteAllText($Path, $normalized, [System.Text.UTF8Encoding]::new($true))
}

function Write-AsciiCrlf {
    param(
        [Parameter(Mandatory = $true)] [string] $Path,
        [Parameter(Mandatory = $true)] [string] $Content
    )

    $parent = Split-Path -Parent $Path
    if (-not [string]::IsNullOrWhiteSpace($parent)) {
        Ensure-Directory -Path $parent
    }
    $normalized = ($Content -replace "`r`n", "`n" -replace "`r", "`n") -replace "`n", "`r`n"
    [System.IO.File]::WriteAllText($Path, $normalized, [System.Text.Encoding]::ASCII)
}

function Invoke-DiffEncode {
    param(
        [Parameter(Mandatory = $true)] [string] $ToolPath,
        [Parameter(Mandatory = $true)] [string] $OrigPath,
        [Parameter(Mandatory = $true)] [string] $TargetPath,
        [Parameter(Mandatory = $true)] [string] $DeltaOutPath
    )

    $parent = Split-Path -Parent $DeltaOutPath
    if (-not [string]::IsNullOrWhiteSpace($parent)) {
        Ensure-Directory -Path $parent
    }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($ToolPath.EndsWith('.ps1', [System.StringComparison]::OrdinalIgnoreCase)) {
            $psExe = (Get-Process -Id $PID).Path
            if ([string]::IsNullOrWhiteSpace($psExe)) { $psExe = 'powershell.exe' }
            $output = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $ToolPath -e -f -s $OrigPath $TargetPath $DeltaOutPath 2>&1)
        }
        else {
            $output = @(& $ToolPath -e -f -s $OrigPath $TargetPath $DeltaOutPath 2>&1)
        }
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }

    if ($code -ne 0 -or -not (Test-Path -LiteralPath $DeltaOutPath -PathType Leaf)) {
        throw "Diff encode failed for '$TargetPath' (exitCode=$code): $($output -join "`n")"
    }
}

function New-Utf8ZipFromDirectory {
    param(
        [Parameter(Mandatory = $true)] [string] $SourceDir,
        [Parameter(Mandatory = $true)] [string] $ZipPath
    )

    if (Test-Path -LiteralPath $ZipPath) {
        Remove-Item -LiteralPath $ZipPath -Force
    }

    $sourceFull = [System.IO.Path]::GetFullPath($SourceDir).TrimEnd('\', '/')
    $files = @(Get-ChildItem -LiteralPath $sourceFull -Recurse -File -Force | Sort-Object FullName)
    if ($files.Count -eq 0) {
        throw "Stage directory contains no files to archive: $sourceFull"
    }

    # Use 2-arg Open() so .NET sets ZIP UTF-8 flag (GPB bit 11 = 0x0800) for non-ASCII filenames in both PS 5.1 and PS 7+
    $zip = [System.IO.Compression.ZipFile]::Open($ZipPath, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($file in $files) {
            $relEntry = $file.FullName.Substring($sourceFull.Length + 1) -replace '\\', '/'
            $entry = $zip.CreateEntry($relEntry, [System.IO.Compression.CompressionLevel]::Optimal)
            $entryStream = $entry.Open()
            try {
                $fs = [System.IO.File]::Open($file.FullName, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
                try {
                    $fs.CopyTo($entryStream)
                }
                finally {
                    $fs.Dispose()
                }
            }
            finally {
                $entryStream.Dispose()
            }
        }
    }
    finally {
        $zip.Dispose()
    }
}

function New-GeneratedPatchInfo {
    param(
        [Parameter(Mandatory = $true)] [object] $Spec,
        [Parameter(Mandatory = $true)] [string] $Mode,
        [Parameter(Mandatory = $true)] [string] $InstallLauncher,
        [Parameter(Mandatory = $true)] [string] $UninstallLauncher,
        [Parameter(Mandatory = $true)] [string] $BackupDirName,
        [string] $DiffToolName = '',
        [string[]] $RuntimeNotes = @(),
        [object[]] $ManifestEntries = @()
    )

    $gameName = [string](Get-Prop $Spec 'gameName' '')
    $gameNameZh = [string](Get-Prop $Spec 'gameNameZh' '')
    $titleName = if (-not [string]::IsNullOrWhiteSpace($gameNameZh)) { $gameNameZh } else { $gameName }
    $patchVersion = [string](Get-Prop $Spec 'patchVersion' '')
    $targetGameVersion = [string](Get-Prop $Spec 'targetGameVersion' '未记录')
    $steamAppId = [string](Get-Prop $Spec 'steamAppId' '未记录')
    $pi = Get-Prop $Spec 'patchInfo' $null

    $storeUrl = [string](Get-Prop $pi 'storeUrl' '未记录')
    $developer = [string](Get-Prop $pi 'developer' '未记录')
    $publisher = [string](Get-Prop $pi 'publisher' '未记录')
    $officialLanguages = [string](Get-Prop $pi 'officialLanguages' '未记录')
    $summary = [string](Get-Prop $pi 'summary' "《$titleName》简体中文非官方汉化补丁。")
    $scope = [string](Get-Prop $pi 'scope' '界面 / 正文 / 字体适配（以实际测试结果为准）')
    $limitations = [string](Get-Prop $pi 'limitations' '仅适配对应已校验游戏版本；游戏更新后请等待补丁同步更新。')
    $knownIssues = [string](Get-Prop $pi 'knownIssues' '暂无记录')
    $credits = [string](Get-Prop $pi 'credits' '汉化组')
    $toolsAndPlatform = [string](Get-Prop $pi 'toolsAndPlatform' '共享 Patch Kit 发布套件')
    $defaultThirdParty = if ($Mode -eq 'DiffInstaller' -and -not [string]::IsNullOrWhiteSpace($DiffToolName)) {
        "$DiffToolName（请按随包实际版本注明许可证，如 xdelta3 3.0.x 为 GPL-2.0，3.1.0+ 为 Apache-2.0）；其余第三方资源见项目说明"
    } else {
        '未随包分发第三方资源（如含开源字体请在 patchInfo.thirdPartyNotices 注明名称与许可证）'
    }
    $thirdPartyNotices = [string](Get-Prop $pi 'thirdPartyNotices' $defaultThirdParty)
    $sourceAccessDate = [string](Get-Prop $pi 'sourceAccessDate' '未记录')
    $paratranzUrl = [string](Get-Prop $pi 'paratranzUrl' '未公开 / 未记录')
    $buildSource = [string](Get-Prop $pi 'buildSource' 'Patch Kit 自动构建')

    $modeLabel = switch ($Mode) {
        'Overlay'       { '覆盖式补丁（Overlay）。将压缩包内容直接解压到游戏安装目录并允许覆盖。' }
        'Sidecar'       { '外挂式补丁（Sidecar）。提供一键安装/卸载脚本，同时支持手动免脚本复制 payload/ 内容。' }
        'DiffInstaller' { '差分安装器（DiffInstaller）。校验原版哈希后应用二进制差分与替换/新增文件，自动备份并支持一键卸载还原。' }
    }

    $sb = [System.Text.StringBuilder]::new()
    [void]$sb.AppendLine("《$titleName》简体中文汉化补丁")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("补丁状态：")
    [void]$sb.AppendLine("- 构建标识：$patchVersion")
    [void]$sb.AppendLine("- 目标语言：简体中文")
    [void]$sb.AppendLine("- 适配游戏版本/构建号：$targetGameVersion")
    [void]$sb.AppendLine("- 补丁形式：$modeLabel")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("游戏信息：")
    [void]$sb.AppendLine("- 游戏名：$gameName")
    [void]$sb.AppendLine("- 来源/商店页：$storeUrl")
    [void]$sb.AppendLine("- Steam AppID：$steamAppId")
    [void]$sb.AppendLine("- 开发商：$developer")
    [void]$sb.AppendLine("- 发行商：$publisher")
    [void]$sb.AppendLine("- 官方支持语言：$officialLanguages")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("游戏简述：")
    [void]$sb.AppendLine($summary)
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("汉化范围：")
    [void]$sb.AppendLine("- 已处理内容：$scope")
    [void]$sb.AppendLine("- 当前限制：$limitations")
    [void]$sb.AppendLine("- 已知问题：$knownIssues")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("安装方式：")
    if ($Mode -eq 'Overlay') {
        [void]$sb.AppendLine("1. 找到游戏安装目录。")
        [void]$sb.AppendLine("2. 解压前若浏览器下载的压缩包被标记锁定，建议先右键压缩包 -> 属性 -> 勾选「解除锁定」-> 确定。")
        [void]$sb.AppendLine("3. 将本压缩包内容直接解压到游戏根目录，出现覆盖提示时选择覆盖。")
        [void]$sb.AppendLine("4. 启动游戏；如未自动切换语言，请在游戏内设置中选择简体中文。")
    }
    elseif ($Mode -eq 'Sidecar') {
        [void]$sb.AppendLine("1. 解压前重要提示（Windows MOTW）：若压缩包从浏览器下载，请先右键压缩包 -> 属性 -> 勾选「解除锁定」-> 确定，再完整解压到普通目录（不要在压缩包预览窗口内直接双击运行）。")
        [void]$sb.AppendLine("2. 一键安装：关闭游戏后双击运行「$InstallLauncher」。如游戏位于 Program Files 等受系统保护目录，请右键「$InstallLauncher」选择「以管理员身份运行」。")
        [void]$sb.AppendLine("3. 手动免脚本安装（退路）：如果不希望运行任何脚本，可直接将本包「payload/」目录内的全部文件复制到游戏根目录。")
        [void]$sb.AppendLine("4. 重复安装安全：再次运行安装器会自动识别已安装本版本并安全跳过，不会破坏既有备份。")
    }
    else {
        [void]$sb.AppendLine("1. 解压前重要提示（Windows MOTW）：若压缩包从浏览器下载，请先右键压缩包 -> 属性 -> 勾选「解除锁定」-> 确定，再完整解压到普通目录（不要在压缩包预览窗口内直接双击运行）。")
        [void]$sb.AppendLine("2. 一键安装：关闭游戏后双击运行「$InstallLauncher」。如游戏位于 Program Files 等受系统保护目录，请右键「$InstallLauncher」选择「以管理员身份运行」。")
        [void]$sb.AppendLine("3. 哈希校验与备份：安装器会在写入任何文件前校验原版 SHA-256，校验通过后自动备份原版到游戏目录下「$BackupDirName」，绝不触碰存档目录。")
        [void]$sb.AppendLine("4. 重复安装安全：再次运行安装器会自动识别已安装本版本并安全跳过，不会覆盖既有原版备份。")
    }

    if (@($RuntimeNotes).Count -gt 0) {
        [void]$sb.AppendLine("")
        [void]$sb.AppendLine("运行环境与额外提示：")
        foreach ($note in @($RuntimeNotes)) {
            [void]$sb.AppendLine("- $note")
        }
    }

    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("卸载 / 恢复：")
    if ($Mode -eq 'Overlay') {
        [void]$sb.AppendLine("- 可使用 Steam/GOG/itch 等平台的「验证/修复游戏文件完整性」功能恢复原版文件。")
        [void]$sb.AppendLine("- 本补丁为覆盖式补丁，平台验证通常不会自动删除补丁新增文件。")
    }
    else {
        [void]$sb.AppendLine("- 一键卸载：关闭游戏后双击运行「$UninstallLauncher」，自动从「$BackupDirName」还原原版文件并清理补丁新增文件与安装记录。")
        [void]$sb.AppendLine("- 平台恢复退路：也可在 Steam 中右键游戏 -> 属性 -> 已安装文件 -> 点击「验证游戏文件的完整性」恢复原版文件（注意平台验证不会自动删除外挂新增文件）。")
    }

    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("包内主要内容：")
    $previewLimit = [Math]::Min(20, @($ManifestEntries).Count)
    for ($i = 0; $i -lt $previewLimit; $i++) {
        $me = $ManifestEntries[$i]
        [void]$sb.AppendLine("- [$($me.kind)] $($me.targetRelPath)")
    }
    if (@($ManifestEntries).Count -gt $previewLimit) {
        [void]$sb.AppendLine("- ... 共 $(@($ManifestEntries).Count) 项文件")
    }

    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("制作与鸣谢：")
    [void]$sb.AppendLine("- 汉化组/成员：$credits")
    [void]$sb.AppendLine("- 协作平台/工具：$toolsAndPlatform")
    [void]$sb.AppendLine("- 字体/图片/第三方资源与许可：$thirdPartyNotices")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("来源与记录：")
    [void]$sb.AppendLine("- 商店/来源页面：$storeUrl")
    [void]$sb.AppendLine("- 来源访问日期：$sourceAccessDate")
    [void]$sb.AppendLine("- ParaTranz/翻译项目：$paratranzUrl")
    [void]$sb.AppendLine("- 本补丁构建来源：$buildSource")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("校验：")
    [void]$sb.AppendLine("- SHA256：以同目录 .sha256 文件为准")
    [void]$sb.AppendLine("")
    [void]$sb.AppendLine("声明：")
    [void]$sb.AppendLine("- 本补丁不包含完整游戏本体，使用者需要自行拥有合法游戏副本。")
    [void]$sb.AppendLine("- 除非另有说明，本补丁为非官方汉化补丁。")
    [void]$sb.AppendLine("- 未经确认请勿将修改版冒充原版本发布；若二次分发，请修改版本号、校验和与说明。")

    return $sb.ToString()
}

# --- Main ---

if (-not (Test-Path -LiteralPath $SpecPath -PathType Leaf)) {
    throw "Spec file not found: $SpecPath"
}

$resolvedSpecPath = (Resolve-Path -LiteralPath $SpecPath).Path
$specDir = Split-Path -Parent $resolvedSpecPath
$spec = ([System.IO.File]::ReadAllText($resolvedSpecPath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json

$schemaVersion = Get-Prop $spec 'schemaVersion' $null
if ($schemaVersion -ne 1) {
    throw "Unsupported spec schemaVersion '$schemaVersion'. Expected 1."
}

$mode = [string](Get-Prop $spec 'mode' '')
if ($mode -notin @('Overlay', 'Sidecar', 'DiffInstaller')) {
    throw "Invalid spec mode '$mode'. Must be one of: Overlay, Sidecar, DiffInstaller."
}

$patchId = [string](Get-Prop $spec 'patchId' '')
$gameName = [string](Get-Prop $spec 'gameName' '')
$patchVersion = [string](Get-Prop $spec 'patchVersion' '')
if ([string]::IsNullOrWhiteSpace($patchId) -or [string]::IsNullOrWhiteSpace($gameName) -or [string]::IsNullOrWhiteSpace($patchVersion)) {
    throw "Spec must provide non-empty patchId, gameName, and patchVersion."
}

$gameSlug = [string](Get-Prop $spec 'gameSlug' $patchId)
if ([string]::IsNullOrWhiteSpace($gameSlug)) { $gameSlug = $patchId }
$gameNameZh = [string](Get-Prop $spec 'gameNameZh' '')
$targetGameVersion = [string](Get-Prop $spec 'targetGameVersion' '未记录')
$steamAppId = [string](Get-Prop $spec 'steamAppId' '')
$steamFolderNames = @(ConvertTo-StringArray (Get-Prop $spec 'steamFolderNames' @()))
$markerFiles = @(ConvertTo-StringArray (Get-Prop $spec 'markerFiles' @()))
$processNames = @(ConvertTo-StringArray (Get-Prop $spec 'processNames' @()))
$runtimeNotes = @(ConvertTo-StringArray (Get-Prop $spec 'runtimeNotes' @()))
$backupDirName = [string](Get-Prop $spec 'backupDirName' ("_zh_patch_backup_" + $gameSlug))
if ([string]::IsNullOrWhiteSpace($backupDirName) -or $backupDirName -match '[\\/:\*\?"<>\|]') {
    throw "Invalid backupDirName: $backupDirName"
}

if ($mode -in @('Sidecar', 'DiffInstaller') -and $markerFiles.Count -eq 0) {
    throw "Spec mode '$mode' requires non-empty markerFiles."
}
foreach ($mf in $markerFiles) {
    [void](Normalize-RelPath -RelPath $mf)
}

$launcherObj = Get-Prop $spec 'launcherNames' $null
$installLauncherName = [string](Get-Prop $launcherObj 'install' '安装汉化.bat')
$uninstallLauncherName = [string](Get-Prop $launcherObj 'uninstall' '卸载汉化.bat')
foreach ($ln in @($installLauncherName, $uninstallLauncherName)) {
    if ([string]::IsNullOrWhiteSpace($ln) -or $ln -match '[\\/:\*\?"<>\|]' -or -not $ln.EndsWith('.bat', [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Invalid launcher filename (must be a root-level .bat file): $ln"
    }
}

# Resolve output paths & check overwrite / validation flags
$outParent = Split-Path -Parent $OutFile
if ([string]::IsNullOrWhiteSpace($outParent)) {
    $outParent = (Get-Location).Path
}
Ensure-Directory -Path $outParent
$resolvedOutParent = (Resolve-Path -LiteralPath $outParent).Path
$outLeaf = Split-Path -Leaf $OutFile
$finalOut = Join-Path $resolvedOutParent $outLeaf
$finalSha = "$finalOut.sha256"

if (((Test-Path -LiteralPath $finalOut) -or (Test-Path -LiteralPath $finalSha)) -and -not $Force) {
    throw "Output or checksum already exists: $finalOut. Re-run with -Force to overwrite."
}

if ($SkipValidation -and -not $Force) {
    throw "-SkipValidation is an unsafe release override and requires -Force."
}

# Resolve optional origDir & targetDir
$origDirSpec = [string](Get-Prop $spec 'origDir' '')
$targetDirSpec = [string](Get-Prop $spec 'targetDir' '')
$resolvedOrigDir = ''
$resolvedTargetDir = ''
if (-not [string]::IsNullOrWhiteSpace($origDirSpec)) {
    $resolvedOrigDir = Resolve-SpecRelativePath -SpecDir $specDir -Candidate $origDirSpec
    if (-not (Test-Path -LiteralPath $resolvedOrigDir -PathType Container)) {
        throw "origDir not found: $resolvedOrigDir"
    }
}
if (-not [string]::IsNullOrWhiteSpace($targetDirSpec)) {
    $resolvedTargetDir = Resolve-SpecRelativePath -SpecDir $specDir -Candidate $targetDirSpec
    if (-not (Test-Path -LiteralPath $resolvedTargetDir -PathType Container)) {
        throw "targetDir not found: $resolvedTargetDir"
    }
}

# Collect explicit entries
$rawDiffEntries = @(Get-Prop $spec 'diffEntries' @())
$rawCopyEntries = @(Get-Prop $spec 'copyEntries' @())
$rawAddEntries = @(Get-Prop $spec 'addEntries' @())

if ($mode -ne 'DiffInstaller' -and $rawDiffEntries.Count -gt 0) {
    throw "diffEntries are only supported in DiffInstaller mode (current mode: $mode)."
}

$planEntries = [System.Collections.Generic.List[object]]::new()
$seenTargets = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)

foreach ($de in $rawDiffEntries) {
    $rel = Normalize-RelPath -RelPath ([string](Get-Prop $de 'targetRelPath' ''))
    if (-not $seenTargets.Add($rel)) { throw "Duplicate targetRelPath in spec: $rel" }
    $origSpec = [string](Get-Prop $de 'origPath' '')
    $targetSpec = [string](Get-Prop $de 'targetPath' '')
    $deltaSpec = [string](Get-Prop $de 'deltaPath' '')
    $origAbs = if (-not [string]::IsNullOrWhiteSpace($origSpec)) {
        Resolve-SpecRelativePath -SpecDir $specDir -Candidate $origSpec
    } elseif (-not [string]::IsNullOrWhiteSpace($resolvedOrigDir)) {
        Join-Path $resolvedOrigDir ($rel -replace '/', '\')
    } else {
        throw "diffEntry '$rel' requires origPath or spec.origDir."
    }
    $targetAbs = if (-not [string]::IsNullOrWhiteSpace($targetSpec)) {
        Resolve-SpecRelativePath -SpecDir $specDir -Candidate $targetSpec
    } elseif (-not [string]::IsNullOrWhiteSpace($resolvedTargetDir)) {
        Join-Path $resolvedTargetDir ($rel -replace '/', '\')
    } else {
        throw "diffEntry '$rel' requires targetPath or spec.targetDir."
    }
    $deltaAbs = if (-not [string]::IsNullOrWhiteSpace($deltaSpec)) {
        Resolve-SpecRelativePath -SpecDir $specDir -Candidate $deltaSpec
    } else { '' }
    $planEntries.Add([pscustomobject]@{
        kind                   = 'diff'
        targetRelPath          = $rel
        origAbs                = $origAbs
        targetAbs              = $targetAbs
        deltaAbs               = $deltaAbs
        origShaExplicit        = ''
        allowMissingOrig       = $false
        allowOverwriteExisting = $false
    })
}

foreach ($ce in $rawCopyEntries) {
    $rel = Normalize-RelPath -RelPath ([string](Get-Prop $ce 'targetRelPath' ''))
    if (-not $seenTargets.Add($rel)) { throw "Duplicate targetRelPath in spec: $rel" }
    $srcSpec = [string](Get-Prop $ce 'sourcePath' '')
    $origSpec = [string](Get-Prop $ce 'origPath' '')
    $origShaExp = ([string](Get-Prop $ce 'origSha256' '')).Trim().ToLowerInvariant()
    $allowMissingOrig = [bool](Get-Prop $ce 'allowMissingOrig' $false)
    $srcAbs = if (-not [string]::IsNullOrWhiteSpace($srcSpec)) {
        Resolve-SpecRelativePath -SpecDir $specDir -Candidate $srcSpec
    } elseif (-not [string]::IsNullOrWhiteSpace($resolvedTargetDir)) {
        Join-Path $resolvedTargetDir ($rel -replace '/', '\')
    } else {
        throw "copyEntry '$rel' requires sourcePath or spec.targetDir."
    }
    $origAbs = ''
    if (-not [string]::IsNullOrWhiteSpace($origSpec)) {
        $origAbs = Resolve-SpecRelativePath -SpecDir $specDir -Candidate $origSpec
    } elseif (-not [string]::IsNullOrWhiteSpace($resolvedOrigDir)) {
        $candOrig = Join-Path $resolvedOrigDir ($rel -replace '/', '\')
        if (Test-Path -LiteralPath $candOrig -PathType Leaf) {
            $origAbs = $candOrig
        }
    }
    $planEntries.Add([pscustomobject]@{
        kind                   = 'copy'
        targetRelPath          = $rel
        origAbs                = $origAbs
        targetAbs              = $srcAbs
        deltaAbs               = ''
        origShaExplicit        = $origShaExp
        allowMissingOrig       = $allowMissingOrig
        allowOverwriteExisting = $false
    })
}

foreach ($ae in $rawAddEntries) {
    $rel = Normalize-RelPath -RelPath ([string](Get-Prop $ae 'targetRelPath' ''))
    if (-not $seenTargets.Add($rel)) { throw "Duplicate targetRelPath in spec: $rel" }
    $srcSpec = [string](Get-Prop $ae 'sourcePath' '')
    $allowOverwrite = [bool](Get-Prop $ae 'allowOverwriteExisting' $false)
    $srcAbs = if (-not [string]::IsNullOrWhiteSpace($srcSpec)) {
        Resolve-SpecRelativePath -SpecDir $specDir -Candidate $srcSpec
    } elseif (-not [string]::IsNullOrWhiteSpace($resolvedTargetDir)) {
        Join-Path $resolvedTargetDir ($rel -replace '/', '\')
    } else {
        throw "addEntry '$rel' requires sourcePath or spec.targetDir."
    }
    $planEntries.Add([pscustomobject]@{
        kind                   = 'add'
        targetRelPath          = $rel
        origAbs                = ''
        targetAbs              = $srcAbs
        deltaAbs               = ''
        origShaExplicit        = ''
        allowMissingOrig       = $true
        allowOverwriteExisting = $allowOverwrite
    })
}

# Auto-discovery from targetDir (and origDir if set)
$autoDiffFlag = [bool](Get-Prop $spec 'autoDiff' $false)
$noExplicit = ($rawDiffEntries.Count -eq 0 -and $rawCopyEntries.Count -eq 0 -and $rawAddEntries.Count -eq 0)
$autoCopyPatterns = @(ConvertTo-StringArray (Get-Prop $spec 'autoCopyPatterns' @()))

if (-not [string]::IsNullOrWhiteSpace($resolvedTargetDir) -and ($autoDiffFlag -or $noExplicit)) {
    $targetFullTrim = $resolvedTargetDir.TrimEnd('\', '/')
    $targetFiles = @(Get-ChildItem -LiteralPath $resolvedTargetDir -Recurse -File -Force | Sort-Object FullName)
    foreach ($tf in $targetFiles) {
        $rel = Normalize-RelPath -RelPath ($tf.FullName.Substring($targetFullTrim.Length + 1))
        if ($seenTargets.Contains($rel)) { continue }

        if (-not [string]::IsNullOrWhiteSpace($resolvedOrigDir)) {
            $candOrig = Join-Path $resolvedOrigDir ($rel -replace '/', '\')
            if (Test-Path -LiteralPath $candOrig -PathType Leaf) {
                $oSha = Get-StreamSha256 -FilePath $candOrig
                $tSha = Get-StreamSha256 -FilePath $tf.FullName
                if ($oSha -eq $tSha) {
                    continue
                }
                $forceCopy = $false
                foreach ($pat in $autoCopyPatterns) {
                    if ($rel -match $pat) { $forceCopy = $true; break }
                }
                $kind = if ($mode -eq 'DiffInstaller' -and -not $forceCopy) { 'diff' } else { 'copy' }
                $seenTargets.Add($rel) | Out-Null
                $planEntries.Add([pscustomobject]@{
                    kind                   = $kind
                    targetRelPath          = $rel
                    origAbs                = $candOrig
                    targetAbs              = $tf.FullName
                    deltaAbs               = ''
                    origShaExplicit        = ''
                    allowMissingOrig       = $false
                    allowOverwriteExisting = $false
                })
                continue
            }
        }

        $seenTargets.Add($rel) | Out-Null
        $planEntries.Add([pscustomobject]@{
            kind                   = 'add'
            targetRelPath          = $rel
            origAbs                = ''
            targetAbs              = $tf.FullName
            deltaAbs               = ''
            origShaExplicit        = ''
            allowMissingOrig       = $true
            allowOverwriteExisting = $false
        })
    }
}

if ($planEntries.Count -eq 0) {
    throw "No patch entries resolved from spec. Provide diffEntries/copyEntries/addEntries or targetDir."
}

# Locate diffTool if any diff entries exist (4-level priority aligned with build_env/check_build_env.py)
# 1. spec.diffToolPath
# 2. $env:LOCALIZATION_XDELTA3_PATH
# 3. $env:LOCALIZATION_LOCAL_TOOLS_ROOT\xdelta3\xdelta3.exe (when set and exists)
# 4. <repo_root>\tools\local_tools\xdelta3\xdelta3.exe (when exists)
$hasDiff = [bool]($planEntries | Where-Object { $_.kind -eq 'diff' } | Select-Object -First 1)
$resolvedDiffTool = ''
$diffToolName = ''
if ($hasDiff) {
    $diffToolSpec = [string](Get-Prop $spec 'diffToolPath' '')
    $envXdeltaPath = [System.Environment]::GetEnvironmentVariable('LOCALIZATION_XDELTA3_PATH')
    $envLocalToolsRoot = [System.Environment]::GetEnvironmentVariable('LOCALIZATION_LOCAL_TOOLS_ROOT')
    $sharedLocalToolsXdelta = Join-Path (Split-Path -Parent $ScriptDir) 'local_tools\xdelta3\xdelta3.exe'

    if (-not [string]::IsNullOrWhiteSpace($diffToolSpec)) {
        $resolvedDiffTool = Resolve-SpecRelativePath -SpecDir $specDir -Candidate $diffToolSpec
    }
    elseif (-not [string]::IsNullOrWhiteSpace($envXdeltaPath)) {
        $resolvedDiffTool = [System.IO.Path]::GetFullPath($envXdeltaPath)
    }
    elseif (-not [string]::IsNullOrWhiteSpace($envLocalToolsRoot) -and (Test-Path -LiteralPath (Join-Path $envLocalToolsRoot 'xdelta3\xdelta3.exe') -PathType Leaf)) {
        $resolvedDiffTool = [System.IO.Path]::GetFullPath((Join-Path $envLocalToolsRoot 'xdelta3\xdelta3.exe'))
    }
    elseif (Test-Path -LiteralPath $sharedLocalToolsXdelta -PathType Leaf) {
        $resolvedDiffTool = [System.IO.Path]::GetFullPath($sharedLocalToolsXdelta)
    }
    else {
        throw "DiffInstaller has diff entries, but no diff tool was found via spec.diffToolPath, LOCALIZATION_XDELTA3_PATH, LOCALIZATION_LOCAL_TOOLS_ROOT\xdelta3\xdelta3.exe, or tools\local_tools\xdelta3\xdelta3.exe."
    }

    if (-not (Test-Path -LiteralPath $resolvedDiffTool -PathType Leaf)) {
        throw "Diff tool not found: $resolvedDiffTool"
    }

    $diffToolName = [string](Get-Prop $spec 'diffToolName' (Split-Path -Leaf $resolvedDiffTool))
    if ([string]::IsNullOrWhiteSpace($diffToolName) -or $diffToolName -match '[\\/:\*\?"<>\|]') {
        throw "Invalid diffToolName: $diffToolName"
    }
}

$tempId = [guid]::NewGuid().ToString('N')
$stageDir = Join-Path ([System.IO.Path]::GetTempPath()) ("patch_kit_stage_" + $tempId)
$tempOut = Join-Path $resolvedOutParent ".$outLeaf.$tempId.partial.zip"
$tempSha = "$tempOut.sha256"

try {
    Ensure-Directory -Path $stageDir
    $manifestEntries = [System.Collections.Generic.List[object]]::new()

    if ($mode -eq 'Overlay') {
        foreach ($pe in $planEntries) {
            if (-not (Test-Path -LiteralPath $pe.targetAbs -PathType Leaf)) {
                throw "Source file not found for '$($pe.targetRelPath)': $($pe.targetAbs)"
            }
            $dstStage = Join-Path $stageDir ($pe.targetRelPath -replace '/', '\')
            Copy-FileStream -SourcePath $pe.targetAbs -DestPath $dstStage
            $tSha = Get-StreamSha256 -FilePath $dstStage
            $tSize = (Get-Item -LiteralPath $dstStage).Length
            $manifestEntries.Add([ordered]@{
                kind          = $pe.kind
                targetRelPath = $pe.targetRelPath
                targetSha256  = $tSha
                targetSize    = $tSize
            })
        }
    }
    else {
        $toolsStageDir = Join-Path $stageDir 'tools'
        $payloadStageDir = Join-Path $stageDir 'payload'
        Ensure-Directory -Path $toolsStageDir
        Ensure-Directory -Path $payloadStageDir

        if ($hasDiff) {
            $stagedDiffTool = Join-Path $toolsStageDir $diffToolName
            if ($diffToolName.EndsWith('.ps1', [System.StringComparison]::OrdinalIgnoreCase)) {
                $toolContent = [System.IO.File]::ReadAllText($resolvedDiffTool, [System.Text.Encoding]::UTF8)
                Write-Utf8BomCrlf -Path $stagedDiffTool -Content $toolContent
            }
            else {
                Copy-FileStream -SourcePath $resolvedDiffTool -DestPath $stagedDiffTool
            }
        }

        foreach ($pe in $planEntries) {
            if (-not (Test-Path -LiteralPath $pe.targetAbs -PathType Leaf)) {
                throw "Target/source file not found for '$($pe.targetRelPath)': $($pe.targetAbs)"
            }
            $targetSha = Get-StreamSha256 -FilePath $pe.targetAbs
            $targetSize = (Get-Item -LiteralPath $pe.targetAbs).Length

            if ($pe.kind -eq 'diff') {
                if (-not (Test-Path -LiteralPath $pe.origAbs -PathType Leaf)) {
                    throw "Original file not found for diff entry '$($pe.targetRelPath)': $($pe.origAbs)"
                }
                $origSha = Get-StreamSha256 -FilePath $pe.origAbs
                $origSize = (Get-Item -LiteralPath $pe.origAbs).Length
                $payloadRel = "payload/diff/$($pe.targetRelPath).xdelta"
                $payloadStageAbs = Join-Path $stageDir ($payloadRel -replace '/', '\')

                if (-not [string]::IsNullOrWhiteSpace($pe.deltaAbs)) {
                    if (-not (Test-Path -LiteralPath $pe.deltaAbs -PathType Leaf)) {
                        throw "Prebuilt deltaPath not found for '$($pe.targetRelPath)': $($pe.deltaAbs)"
                    }
                    Copy-FileStream -SourcePath $pe.deltaAbs -DestPath $payloadStageAbs
                }
                else {
                    Invoke-DiffEncode -ToolPath $resolvedDiffTool -OrigPath $pe.origAbs -TargetPath $pe.targetAbs -DeltaOutPath $payloadStageAbs
                }

                $payloadSha = Get-StreamSha256 -FilePath $payloadStageAbs
                $payloadSize = (Get-Item -LiteralPath $payloadStageAbs).Length

                $manifestEntries.Add([ordered]@{
                    kind                   = 'diff'
                    targetRelPath          = $pe.targetRelPath
                    payloadPath            = $payloadRel
                    origSha256             = $origSha
                    targetSha256           = $targetSha
                    payloadSha256          = $payloadSha
                    origSize               = $origSize
                    targetSize             = $targetSize
                    payloadSize            = $payloadSize
                    allowMissingOrig       = $false
                    allowOverwriteExisting = $false
                })
            }
            elseif ($pe.kind -eq 'copy') {
                $origSha = $null
                $origSize = $null
                if (-not [string]::IsNullOrWhiteSpace($pe.origAbs)) {
                    if (-not (Test-Path -LiteralPath $pe.origAbs -PathType Leaf)) {
                        throw "Original file not found for copy entry '$($pe.targetRelPath)': $($pe.origAbs)"
                    }
                    $origSha = Get-StreamSha256 -FilePath $pe.origAbs
                    $origSize = (Get-Item -LiteralPath $pe.origAbs).Length
                }
                elseif (-not [string]::IsNullOrWhiteSpace($pe.origShaExplicit)) {
                    $origSha = $pe.origShaExplicit
                }
                elseif (-not $pe.allowMissingOrig) {
                    throw "Copy entry '$($pe.targetRelPath)' in $mode mode requires origPath/origDir/origSha256, or set allowMissingOrig=true."
                }

                $payloadRel = if ($mode -eq 'Sidecar') { "payload/$($pe.targetRelPath)" } else { "payload/files/$($pe.targetRelPath)" }
                $payloadStageAbs = Join-Path $stageDir ($payloadRel -replace '/', '\')
                Copy-FileStream -SourcePath $pe.targetAbs -DestPath $payloadStageAbs

                $manifestEntries.Add([ordered]@{
                    kind                   = 'copy'
                    targetRelPath          = $pe.targetRelPath
                    payloadPath            = $payloadRel
                    origSha256             = $origSha
                    targetSha256           = $targetSha
                    payloadSha256          = $targetSha
                    origSize               = $origSize
                    targetSize             = $targetSize
                    payloadSize            = $targetSize
                    allowMissingOrig       = [bool]$pe.allowMissingOrig
                    allowOverwriteExisting = $false
                })
            }
            else {
                # add
                $payloadRel = if ($mode -eq 'Sidecar') { "payload/$($pe.targetRelPath)" } else { "payload/files/$($pe.targetRelPath)" }
                $payloadStageAbs = Join-Path $stageDir ($payloadRel -replace '/', '\')
                Copy-FileStream -SourcePath $pe.targetAbs -DestPath $payloadStageAbs

                $manifestEntries.Add([ordered]@{
                    kind                   = 'add'
                    targetRelPath          = $pe.targetRelPath
                    payloadPath            = $payloadRel
                    origSha256             = $null
                    targetSha256           = $targetSha
                    payloadSha256          = $targetSha
                    origSize               = $null
                    targetSize             = $targetSize
                    payloadSize            = $targetSize
                    allowMissingOrig       = $true
                    allowOverwriteExisting = [bool]$pe.allowOverwriteExisting
                })
            }
        }

        # Write tools/patch_manifest.json (UTF-8 without BOM)
        $manifestObj = [ordered]@{
            schemaVersion     = 1
            mode              = $mode
            patchId           = $patchId
            gameSlug          = $gameSlug
            gameName          = $gameName
            gameNameZh        = $gameNameZh
            patchVersion      = $patchVersion
            targetGameVersion = $targetGameVersion
            steamAppId        = $steamAppId
            steamFolderNames  = @($steamFolderNames)
            markerFiles       = @($markerFiles)
            processNames      = @($processNames)
            backupDirName     = $backupDirName
            diffTool          = if ($hasDiff) { $diffToolName } else { $null }
            launcherNames     = [ordered]@{
                install   = $installLauncherName
                uninstall = $uninstallLauncherName
            }
            runtimeNotes      = @($runtimeNotes)
            entries           = @($manifestEntries.ToArray())
        }
        $manifestJson = $manifestObj | ConvertTo-Json -Depth 10
        [System.IO.File]::WriteAllText((Join-Path $toolsStageDir 'patch_manifest.json'), $manifestJson, [System.Text.UTF8Encoding]::new($false))

        # Copy static data-driven installer & uninstaller as UTF-8 with BOM + CRLF
        $installTemplate = Join-Path $PatchKitDir 'install.template.ps1'
        $uninstallTemplate = Join-Path $PatchKitDir 'uninstall.template.ps1'
        $installBatTemplate = Join-Path $PatchKitDir 'install_launcher.bat'
        $uninstallBatTemplate = Join-Path $PatchKitDir 'uninstall_launcher.bat'

        foreach ($tpl in @($installTemplate, $uninstallTemplate, $installBatTemplate, $uninstallBatTemplate)) {
            if (-not (Test-Path -LiteralPath $tpl -PathType Leaf)) {
                throw "Patch kit template missing: $tpl"
            }
        }

        Write-Utf8BomCrlf -Path (Join-Path $toolsStageDir 'install.ps1') -Content ([System.IO.File]::ReadAllText($installTemplate, [System.Text.Encoding]::UTF8))
        Write-Utf8BomCrlf -Path (Join-Path $toolsStageDir 'uninstall.ps1') -Content ([System.IO.File]::ReadAllText($uninstallTemplate, [System.Text.Encoding]::UTF8))

        # Copy pure ASCII root .bat launchers
        Write-AsciiCrlf -Path (Join-Path $stageDir $installLauncherName) -Content ([System.IO.File]::ReadAllText($installBatTemplate, [System.Text.Encoding]::ASCII))
        Write-AsciiCrlf -Path (Join-Path $stageDir $uninstallLauncherName) -Content ([System.IO.File]::ReadAllText($uninstallBatTemplate, [System.Text.Encoding]::ASCII))
    }

    # Write PATCH_INFO.txt (from patchInfoPath or auto-generated)
    $patchInfoSpecPath = [string](Get-Prop $spec 'patchInfoPath' '')
    $patchInfoStage = Join-Path $stageDir 'PATCH_INFO.txt'
    if (-not [string]::IsNullOrWhiteSpace($patchInfoSpecPath)) {
        $resolvedInfo = Resolve-SpecRelativePath -SpecDir $specDir -Candidate $patchInfoSpecPath
        if (-not (Test-Path -LiteralPath $resolvedInfo -PathType Leaf)) {
            throw "patchInfoPath not found: $resolvedInfo"
        }
        Write-Utf8BomCrlf -Path $patchInfoStage -Content ([System.IO.File]::ReadAllText($resolvedInfo, [System.Text.Encoding]::UTF8))
    }
    else {
        $generatedInfo = New-GeneratedPatchInfo `
            -Spec $spec `
            -Mode $mode `
            -InstallLauncher $installLauncherName `
            -UninstallLauncher $uninstallLauncherName `
            -BackupDirName $backupDirName `
            -DiffToolName $diffToolName `
            -RuntimeNotes $runtimeNotes `
            -ManifestEntries @($manifestEntries.ToArray())
        Write-Utf8BomCrlf -Path $patchInfoStage -Content $generatedInfo
    }

    # Build temporary zip with UTF-8 filenames and streaming copy
    New-Utf8ZipFromDirectory -SourceDir $stageDir -ZipPath $tempOut

    # Validate via Test-ReleasePackage.ps1
    if (-not $SkipValidation) {
        $validator = Join-Path $ScriptDir 'Test-ReleasePackage.ps1'
        $validatorParams = @{
            PackagePath = $tempOut
            PackageMode = $mode
        }
        $specAllowedRoots = @(ConvertTo-StringArray (Get-Prop $spec 'allowedRoots' @()))
        if ($mode -eq 'Overlay') {
            if ($specAllowedRoots.Count -gt 0) {
                $validatorParams['AllowedRoots'] = $specAllowedRoots
            }
            else {
                $inferredRoots = @($planEntries | ForEach-Object {
                    (@($_.targetRelPath -split '/'))[0]
                } | Where-Object { -not [string]::IsNullOrWhiteSpace($_) } | Sort-Object -Unique)
                if ($inferredRoots.Count -gt 0) {
                    $validatorParams['AllowedRoots'] = $inferredRoots
                }
            }
        }
        elseif ($mode -eq 'Sidecar' -and $specAllowedRoots.Count -gt 0) {
            $validatorParams['AllowedRoots'] = $specAllowedRoots
        }

        $global:LASTEXITCODE = 0
        & $validator @validatorParams
        if ($LASTEXITCODE -ne 0) {
            throw "Release package validation failed (mode=$mode); no final package was published: $finalOut"
        }
    }

    # Compute streaming SHA-256 and publish atomically
    $zipSha = Get-StreamSha256 -FilePath $tempOut
    Write-AsciiCrlf -Path $tempSha -Content "$zipSha  $outLeaf`r`n"

    if (Test-Path -LiteralPath $finalOut) { Remove-Item -LiteralPath $finalOut -Force }
    if (Test-Path -LiteralPath $finalSha) { Remove-Item -LiteralPath $finalSha -Force }

    Move-Item -LiteralPath $tempOut -Destination $finalOut
    Move-Item -LiteralPath $tempSha -Destination $finalSha
}
finally {
    if (Test-Path -LiteralPath $stageDir) { Remove-Item -LiteralPath $stageDir -Recurse -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $tempOut) { Remove-Item -LiteralPath $tempOut -Force -ErrorAction SilentlyContinue }
    if (Test-Path -LiteralPath $tempSha) { Remove-Item -LiteralPath $tempSha -Force -ErrorAction SilentlyContinue }
}

Write-Host "Patch Kit package written: $finalOut"
Write-Host "SHA256 written: $finalSha"
