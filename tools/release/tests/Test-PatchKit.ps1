param(
    [string] $RealXdeltaPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$releaseDir = Split-Path -Parent $PSScriptRoot
$patchKitDir = Join-Path $releaseDir 'patch_kit'
$builder = Join-Path $releaseDir 'New-PatchKitPackage.ps1'
$validator = Join-Path $releaseDir 'Test-ReleasePackage.ps1'
$psExe = (Get-Process -Id $PID).Path
if ([string]::IsNullOrWhiteSpace($psExe)) { $psExe = 'powershell.exe' }

$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("localization_patchkit_tests_" + [guid]::NewGuid().ToString('N'))

function Assert-True {
    param([bool] $Condition, [string] $Message)
    if (-not $Condition) { throw "ASSERTION FAILED: $Message" }
}

function Ensure-Dir {
    param([string] $Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
        [System.IO.Directory]::CreateDirectory($Path) | Out-Null
    }
}

function Get-StreamSha256 {
    param([Parameter(Mandatory = $true)] [string] $FilePath)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $fs = [System.IO.File]::Open($FilePath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $bytes = $sha.ComputeHash($fs)
        return ([System.BitConverter]::ToString($bytes) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $fs.Dispose()
        $sha.Dispose()
    }
}

function Write-BinaryFile {
    param([string] $Path, [byte[]] $Bytes)
    Ensure-Dir -Path (Split-Path -Parent $Path)
    $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
    try {
        $fs.Write($Bytes, 0, $Bytes.Length)
    }
    finally {
        $fs.Dispose()
    }
}

function Write-Utf8NoBom {
    param([string] $Path, [string] $Text)
    Ensure-Dir -Path (Split-Path -Parent $Path)
    [System.IO.File]::WriteAllText($Path, $Text, [System.Text.UTF8Encoding]::new($false))
}

function Write-Utf8BomCrlf {
    param([string] $Path, [string] $Text)
    Ensure-Dir -Path (Split-Path -Parent $Path)
    $norm = ($Text -replace "`r`n", "`n" -replace "`r", "`n") -replace "`n", "`r`n"
    [System.IO.File]::WriteAllText($Path, $norm, [System.Text.UTF8Encoding]::new($true))
}

function Get-DirectorySnapshot {
    param([Parameter(Mandatory = $true)] [string] $RootDir)
    $rootFull = [System.IO.Path]::GetFullPath($RootDir).TrimEnd('\', '/')
    $files = @{}
    foreach ($f in @(Get-ChildItem -LiteralPath $rootFull -Recurse -File -Force | Sort-Object FullName)) {
        $rel = $f.FullName.Substring($rootFull.Length + 1) -replace '\\', '/'
        $files[$rel] = Get-StreamSha256 -FilePath $f.FullName
    }
    $dirs = @(Get-ChildItem -LiteralPath $rootFull -Recurse -Directory -Force | ForEach-Object {
        $_.FullName.Substring($rootFull.Length + 1) -replace '\\', '/'
    } | Sort-Object)
    return [pscustomobject]@{
        files = $files
        dirs  = $dirs
    }
}

function Assert-SnapshotsEqual {
    param(
        [Parameter(Mandatory = $true)] [object] $Expected,
        [Parameter(Mandatory = $true)] [object] $Actual,
        [string] $Context = ''
    )

    $expFiles = @($Expected.files.Keys | Sort-Object)
    $actFiles = @($Actual.files.Keys | Sort-Object)
    Assert-True (($expFiles -join '|') -eq ($actFiles -join '|')) "$Context file list mismatch.`nExpected: $($expFiles -join ', ')`nActual:   $($actFiles -join ', ')"
    foreach ($k in $expFiles) {
        Assert-True ($Expected.files[$k] -eq $Actual.files[$k]) "$Context file hash mismatch for '$k' (expected $($Expected.files[$k]), actual $($Actual.files[$k]))"
    }
    Assert-True (($Expected.dirs -join '|') -eq ($Actual.dirs -join '|')) "$Context directory list mismatch.`nExpected: $($Expected.dirs -join ', ')`nActual:   $($Actual.dirs -join ', ')"
}

function Assert-FileHasUtf8BomAndCrlf {
    param([string] $Path)
    $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $bom = New-Object byte[] 3
        $n = $fs.Read($bom, 0, 3)
        Assert-True ($n -eq 3 -and $bom[0] -eq 0xEF -and $bom[1] -eq 0xBB -and $bom[2] -eq 0xBF) "File missing UTF-8 BOM: $Path"
    }
    finally {
        $fs.Dispose()
    }
    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    Assert-True ($raw -notmatch '(?<!\r)\n') "File contains bare LF (must be CRLF): $Path"
}

function Assert-ZipPs1ScriptsHaveUtf8BomAndCrlf {
    param([string] $ZipPath)
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        $ps1Entries = @($zip.Entries | Where-Object { $_.FullName.EndsWith('.ps1', [System.StringComparison]::OrdinalIgnoreCase) })
        foreach ($e in $ps1Entries) {
            $s = $e.Open()
            try {
                $ms = [System.IO.MemoryStream]::new()
                try {
                    $s.CopyTo($ms)
                    $bytes = $ms.ToArray()
                    Assert-True ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) "Zip entry missing UTF-8 BOM: $($e.FullName)"
                    $text = [System.Text.Encoding]::UTF8.GetString($bytes, 3, $bytes.Length - 3)
                    Assert-True ($text -notmatch '(?<!\r)\n') "Zip entry contains bare LF (must be CRLF): $($e.FullName)"
                }
                finally { $ms.Dispose() }
            }
            finally { $s.Dispose() }
        }
    }
    finally {
        $zip.Dispose()
    }
}

function Expand-Utf8Zip {
    param([string] $ZipPath, [string] $DestDir)
    Ensure-Dir -Path $DestDir
    [System.IO.Compression.ZipFile]::ExtractToDirectory($ZipPath, $DestDir)
}

function Invoke-PsScript {
    param(
        [string] $ScriptPath,
        [string[]] $Arguments = @()
    )
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $cliArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ScriptPath) + $Arguments
        $output = @(& $psExe @cliArgs 2>&1)
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
    return [pscustomobject]@{ exitCode = $code; output = ($output -join "`n") }
}

function Invoke-BatLauncher {
    param(
        [string] $BatPath,
        [string[]] $Arguments = @()
    )
    $quotedArgs = foreach ($a in @($Arguments)) {
        if ($a -match '[\s"&|<>()\^!]') {
            '"' + $a + '"'
        }
        else {
            $a
        }
    }
    $innerCmd = if (@($quotedArgs).Count -gt 0) {
        '"{0}" {1}' -f $BatPath, ($quotedArgs -join ' ')
    }
    else {
        '"{0}"' -f $BatPath
    }
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = 'cmd.exe'
    $psi.Arguments = '/d /c "' + $innerCmd + '"'
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true
    $proc = [System.Diagnostics.Process]::new()
    $proc.StartInfo = $psi
    try {
        [void]$proc.Start()
        $stderrTask = $proc.StandardError.ReadToEndAsync()
        $stdout = $proc.StandardOutput.ReadToEnd()
        $proc.WaitForExit()
        $stderr = $stderrTask.GetAwaiter().GetResult()
        $code = $proc.ExitCode
    }
    finally {
        $proc.Dispose()
    }
    $combined = @(
        if (-not [string]::IsNullOrEmpty($stdout)) { $stdout }
        if (-not [string]::IsNullOrEmpty($stderr)) { $stderr }
    ) -join "`n"
    return [pscustomobject]@{ exitCode = $code; output = $combined }
}

function New-MockXdeltaDriver {
    param([string] $OutPath)
    $code = @'
param(
    [switch] $e,
    [switch] $d,
    [switch] $f,
    [Parameter(Mandatory = $true)]
    [string] $s,
    [Parameter(Mandatory = $true, Position = 0)]
    [string] $InputPath,
    [Parameter(Mandatory = $true, Position = 1)]
    [string] $OutputPath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-MockSha256 {
    param([string] $Path)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    $fs = [System.IO.File]::Open($Path, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $b = $sha.ComputeHash($fs)
        return ([System.BitConverter]::ToString($b) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $fs.Dispose()
        $sha.Dispose()
    }
}

$magicBytes = [System.Text.Encoding]::ASCII.GetBytes('MXDELTA1')

if ($e) {
    $origSha = Get-MockSha256 -Path $s
    $shaBytes = [System.Text.Encoding]::ASCII.GetBytes($origSha)
    $outFs = [System.IO.File]::Open($OutputPath, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
    try {
        $outFs.Write($magicBytes, 0, $magicBytes.Length)
        $outFs.Write($shaBytes, 0, $shaBytes.Length)
        $inFs = [System.IO.File]::Open($InputPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        try {
            $inFs.CopyTo($outFs)
        }
        finally { $inFs.Dispose() }
    }
    finally { $outFs.Dispose() }
    exit 0
}
elseif ($d) {
    $actualOrigSha = Get-MockSha256 -Path $s
    $inFs = [System.IO.File]::Open($InputPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
    try {
        $hdrMagic = New-Object byte[] 8
        $hdrSha = New-Object byte[] 64
        $r1 = $inFs.Read($hdrMagic, 0, 8)
        $r2 = $inFs.Read($hdrSha, 0, 64)
        if ($r1 -ne 8 -or $r2 -ne 64 -or ([System.Text.Encoding]::ASCII.GetString($hdrMagic) -ne 'MXDELTA1')) {
            Write-Error "Invalid mock delta header."
            exit 1
        }
        $expectedOrigSha = [System.Text.Encoding]::ASCII.GetString($hdrSha)
        if ($actualOrigSha -ne $expectedOrigSha) {
            Write-Error "Source file checksum mismatch in mock xdelta decode."
            exit 1
        }
        $outFs = [System.IO.File]::Open($OutputPath, [System.IO.FileMode]::Create, [System.IO.FileAccess]::Write, [System.IO.FileShare]::None)
        try {
            $inFs.CopyTo($outFs)
        }
        finally { $outFs.Dispose() }
    }
    finally { $inFs.Dispose() }
    exit 0
}
else {
    Write-Error "Must pass either -e or -d."
    exit 1
}
'@
    Write-Utf8BomCrlf -Path $OutPath -Text $code
}

Ensure-Dir -Path $testRoot

try {
    Write-Host "[Test 0] Checking repository template encodings (UTF-8 BOM + CRLF for .ps1, pure ASCII + CRLF for .bat)..."
    Assert-FileHasUtf8BomAndCrlf -Path (Join-Path $patchKitDir 'install.template.ps1')
    Assert-FileHasUtf8BomAndCrlf -Path (Join-Path $patchKitDir 'uninstall.template.ps1')
    foreach ($batName in @('install_launcher.bat', 'uninstall_launcher.bat')) {
        $batPath = Join-Path $patchKitDir $batName
        $fsBat = [System.IO.File]::Open($batPath, [System.IO.FileMode]::Open, [System.IO.FileAccess]::Read, [System.IO.FileShare]::ReadWrite)
        try {
            $msBat = [System.IO.MemoryStream]::new()
            try {
                $fsBat.CopyTo($msBat)
                $batBytes = $msBat.ToArray()
            }
            finally { $msBat.Dispose() }
        }
        finally { $fsBat.Dispose() }
        Assert-True (-not ($batBytes.Length -ge 3 -and $batBytes[0] -eq 0xEF -and $batBytes[1] -eq 0xBB -and $batBytes[2] -eq 0xBF)) "$batName must NOT have UTF-8 BOM."
        foreach ($b in $batBytes) {
            Assert-True ($b -lt 128) "$batName must be pure ASCII (found byte $b)."
        }
    }

    # --- Test 1: Overlay mode packaging + validation ---
    Write-Host "[Test 1] Overlay mode package + validation..."
    $overlayWork = Join-Path $testRoot 'overlay_work'
    $overlayTarget = Join-Path $overlayWork 'target'
    Write-Utf8NoBom -Path (Join-Path $overlayTarget 'game/tl/chinese/strings.rpy') -Text "translate chinese start:`n    `"你好世界`"`n"
    $overlaySpecPath = Join-Path $overlayWork 'spec.json'
    Write-Utf8NoBom -Path $overlaySpecPath -Text (([ordered]@{
        schemaVersion = 1
        mode          = 'Overlay'
        patchId       = 'mock-overlay-zh'
        gameName      = 'Mock Overlay Game'
        gameNameZh    = '模拟覆盖游戏'
        patchVersion  = '1.0.0'
        targetDir     = './target'
        allowedRoots  = @('game')
    }) | ConvertTo-Json -Depth 10)
    $overlayZip = Join-Path $testRoot 'mock_overlay.zip'
    $rOverlay = Invoke-PsScript -ScriptPath $builder -Arguments @('-SpecPath', $overlaySpecPath, '-OutFile', $overlayZip)
    Assert-True ($rOverlay.exitCode -eq 0) "Overlay build failed: $($rOverlay.output)"
    Assert-True (Test-Path -LiteralPath $overlayZip -PathType Leaf) 'Overlay zip was not created.'
    Assert-True (Test-Path -LiteralPath "$overlayZip.sha256" -PathType Leaf) 'Overlay .sha256 was not created.'

    $rOverlayVal = Invoke-PsScript -ScriptPath $validator -Arguments @('-PackagePath', $overlayZip, '-PackageMode', 'Overlay', '-AllowedRoots', 'game')
    Assert-True ($rOverlayVal.exitCode -eq 0) "Overlay validation failed: $($rOverlayVal.output)"

    # Verify Overlay zip has no tools/ or .bat
    $zOv = [System.IO.Compression.ZipFile]::OpenRead($overlayZip)
    try {
        $ovNames = @($zOv.Entries | ForEach-Object { $_.FullName })
        Assert-True (@($ovNames | Where-Object { $_ -like 'tools/*' -or $_ -like '*.bat' }).Count -eq 0) 'Overlay zip should not contain installer scripts or .bat launchers.'
    }
    finally { $zOv.Dispose() }

    # --- Test 2: Sidecar mode end-to-end (Steam VDF detection, idempotency, .bat launcher, uninstall) ---
    Write-Host "[Test 2] Sidecar mode end-to-end (Steam VDF detection + idempotency + uninstall)..."
    $sidecarWork = Join-Path $testRoot 'sidecar_work'
    $mockSteamLib = Join-Path $testRoot 'mock_steam_lib'
    $sidecarGameDir = Join-Path $mockSteamLib 'steamapps\common\Mock Sidecar Game'
    $sidecarSaveDir = Join-Path $sidecarGameDir 'saves'

    # Populate original game files + saves
    Write-Utf8NoBom -Path (Join-Path $sidecarGameDir 'MockSidecar.exe') -Text 'MZ-MOCK-EXE'
    Write-Utf8NoBom -Path (Join-Path $sidecarGameDir 'data/lang.cfg') -Text "lang=en`n"
    Write-Utf8NoBom -Path (Join-Path $sidecarSaveDir 'slot1.sav') -Text 'PLAYER_SAVE_DATA_DO_NOT_TOUCH'
    $sidecarOrigSnap = Get-DirectorySnapshot -RootDir $sidecarGameDir
    $sidecarSaveSnapBefore = Get-DirectorySnapshot -RootDir $sidecarSaveDir

    # Prepare new-format libraryfolders.vdf
    $vdfNewPath = Join-Path $sidecarWork 'libraryfolders_new.vdf'
    $escapedLib = $mockSteamLib -replace '\\', '\\'
    Write-Utf8NoBom -Path $vdfNewPath -Text @"
"libraryfolders"
{
	"0"
	{
		"path"		"$escapedLib"
		"label"		""
	}
}
"@

    # Prepare Sidecar build inputs (1 copy + 2 add)
    $sidecarOrigDir = Join-Path $sidecarWork 'orig'
    $sidecarTargetDir = Join-Path $sidecarWork 'target'
    Write-Utf8NoBom -Path (Join-Path $sidecarOrigDir 'data/lang.cfg') -Text "lang=en`n"
    Write-Utf8NoBom -Path (Join-Path $sidecarTargetDir 'data/lang.cfg') -Text "lang=zh-CN`n"
    Write-Utf8NoBom -Path (Join-Path $sidecarTargetDir 'BepInEx/plugins/MockZhPlugin.dll') -Text 'MOCK-DLL-PAYLOAD-V1'
    Write-Utf8NoBom -Path (Join-Path $sidecarTargetDir 'BepInEx/plugins/zh_dict.json') -Text '{"hello":"你好"}'
    $expectedLangSha = Get-StreamSha256 -FilePath (Join-Path $sidecarTargetDir 'data/lang.cfg')
    $expectedDllSha = Get-StreamSha256 -FilePath (Join-Path $sidecarTargetDir 'BepInEx/plugins/MockZhPlugin.dll')
    $expectedDictSha = Get-StreamSha256 -FilePath (Join-Path $sidecarTargetDir 'BepInEx/plugins/zh_dict.json')

    $sidecarSpecPath = Join-Path $sidecarWork 'spec.json'
    Write-Utf8NoBom -Path $sidecarSpecPath -Text (([ordered]@{
        schemaVersion    = 1
        mode             = 'Sidecar'
        patchId          = 'mock-sidecar-zh'
        gameSlug         = 'mock-sidecar'
        gameName         = 'Mock Sidecar Game'
        gameNameZh       = '模拟外挂游戏'
        patchVersion     = '1.0.0'
        steamFolderNames = @('Mock Sidecar Game')
        markerFiles      = @('MockSidecar.exe', 'data/lang.cfg')
        processNames     = @('MockSidecarNonExistentProcess')
        origDir          = './orig'
        targetDir        = './target'
        autoDiff         = $true
        runtimeNotes     = @(
            'Steam Deck / Linux 如使用 BepInEx，请设置启动选项：WINEDLLOVERRIDES="winhttp=n,b" %command%'
        )
    }) | ConvertTo-Json -Depth 10)

    $sidecarZip = Join-Path $testRoot 'mock_sidecar.zip'
    $rSidecarBuild = Invoke-PsScript -ScriptPath $builder -Arguments @('-SpecPath', $sidecarSpecPath, '-OutFile', $sidecarZip)
    Assert-True ($rSidecarBuild.exitCode -eq 0) "Sidecar build failed: $($rSidecarBuild.output)"
    Assert-True (Test-Path -LiteralPath $sidecarZip -PathType Leaf) 'Sidecar zip missing.'
    Assert-True (Test-Path -LiteralPath "$sidecarZip.sha256" -PathType Leaf) 'Sidecar .sha256 missing.'
    Assert-ZipPs1ScriptsHaveUtf8BomAndCrlf -ZipPath $sidecarZip

    $sidecarExtract = Join-Path $testRoot 'sidecar_extracted'
    Expand-Utf8Zip -ZipPath $sidecarZip -DestDir $sidecarExtract

    # Verify PATCH_INFO.txt mentions manual fallback for Sidecar
    $sidecarInfoText = [System.IO.File]::ReadAllText((Join-Path $sidecarExtract 'PATCH_INFO.txt'), [System.Text.Encoding]::UTF8)
    Assert-True ($sidecarInfoText -match 'payload/') 'Sidecar PATCH_INFO.txt should describe manual payload/ copy fallback.'
    Assert-True ($sidecarInfoText -match 'WINEDLLOVERRIDES') 'Sidecar PATCH_INFO.txt should include runtimeNotes.'

    # 1st install via Steam VDF detection (no -GameDir!)
    $rSidecarInst1 = Invoke-PsScript -ScriptPath (Join-Path $sidecarExtract 'tools\install.ps1') -Arguments @(
        '-NonInteractive', '-SkipProcessCheck', '-SteamLibraryVdfOverride', $vdfNewPath
    )
    Assert-True ($rSidecarInst1.exitCode -eq 0) "Sidecar install #1 failed: $($rSidecarInst1.output)"
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $sidecarGameDir 'data/lang.cfg')) -eq $expectedLangSha) 'Sidecar copy file hash mismatch.'
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $sidecarGameDir 'BepInEx/plugins/MockZhPlugin.dll')) -eq $expectedDllSha) 'Sidecar add dll hash mismatch.'
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $sidecarGameDir 'BepInEx/plugins/zh_dict.json')) -eq $expectedDictSha) 'Sidecar add json hash mismatch.'

    $statePath = Join-Path $sidecarGameDir 'zh_patch_installed.json'
    Assert-True (Test-Path -LiteralPath $statePath -PathType Leaf) 'zh_patch_installed.json was not written.'
    $state1 = ([System.IO.File]::ReadAllText($statePath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json
    Assert-True ($state1.patchVersion -eq '1.0.0') 'State patchVersion mismatch.'
    Assert-True ($state1.mode -eq 'Sidecar') 'State mode mismatch.'

    $backupCfgPath = Join-Path $sidecarGameDir '_zh_patch_backup_mock-sidecar\data\lang.cfg'
    Assert-True (Test-Path -LiteralPath $backupCfgPath -PathType Leaf) 'Original backup of lang.cfg missing.'
    $backupShaBefore = Get-StreamSha256 -FilePath $backupCfgPath
    $backupTimeBefore = (Get-Item -LiteralPath $backupCfgPath).LastWriteTimeUtc
    $installedAtBefore = $state1.installedAtUtc
    Start-Sleep -Milliseconds 50

    # 2nd install (idempotent) via top-level Chinese .bat launcher!
    $rSidecarInst2 = Invoke-BatLauncher -BatPath (Join-Path $sidecarExtract '安装汉化.bat') -Arguments @(
        '-NonInteractive', '-SkipProcessCheck', '-SteamLibraryVdfOverride', $vdfNewPath
    )
    Assert-True ($rSidecarInst2.exitCode -eq 0) "Sidecar idempotent install #2 failed: $($rSidecarInst2.output)"
    Assert-True ((Get-StreamSha256 -FilePath $backupCfgPath) -eq $backupShaBefore) 'Idempotent install must not alter backup hash.'
    Assert-True ((Get-Item -LiteralPath $backupCfgPath).LastWriteTimeUtc -eq $backupTimeBefore) 'Idempotent install must not rewrite backup file.'
    $state2 = ([System.IO.File]::ReadAllText($statePath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json
    Assert-True ($state2.installedAtUtc -eq $installedAtBefore) 'Idempotent install must not overwrite zh_patch_installed.json.'

    # Uninstall via top-level Chinese .bat launcher (and old-format Steam VDF!)
    $vdfOldPath = Join-Path $sidecarWork 'libraryfolders_old.vdf'
    Write-Utf8NoBom -Path $vdfOldPath -Text @"
"LibraryFolders"
{
	"TimeNextStatsReport"		"123456789"
	"1"		"$escapedLib"
}
"@
    $rSidecarUninst = Invoke-BatLauncher -BatPath (Join-Path $sidecarExtract '卸载汉化.bat') -Arguments @(
        '-NonInteractive', '-SkipProcessCheck', '-SteamLibraryVdfOverride', $vdfOldPath
    )
    Assert-True ($rSidecarUninst.exitCode -eq 0) "Sidecar uninstall failed: $($rSidecarUninst.output)"
    $sidecarAfterUninstSnap = Get-DirectorySnapshot -RootDir $sidecarGameDir
    Assert-SnapshotsEqual -Expected $sidecarOrigSnap -Actual $sidecarAfterUninstSnap -Context 'Sidecar post-uninstall'
    Assert-SnapshotsEqual -Expected $sidecarSaveSnapBefore -Actual (Get-DirectorySnapshot -RootDir $sidecarSaveDir) -Context 'Sidecar saves'

    # 2nd uninstall when not installed -> friendly exit 0
    $rSidecarUninst2 = Invoke-PsScript -ScriptPath (Join-Path $sidecarExtract 'tools\uninstall.ps1') -Arguments @(
        '-GameDir', $sidecarGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rSidecarUninst2.exitCode -eq 0) "Uninstalling clean game dir should exit 0: $($rSidecarUninst2.output)"

    # Verify Level 2 in-place parent-directory detection
    $inPlaceSubDir = Join-Path $sidecarGameDir '_patch_drop'
    Expand-Utf8Zip -ZipPath $sidecarZip -DestDir $inPlaceSubDir
    $rInPlace = Invoke-PsScript -ScriptPath (Join-Path $inPlaceSubDir 'tools\install.ps1') -Arguments @(
        '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rInPlace.exitCode -eq 0) "In-place parent detection install failed: $($rInPlace.output)"
    $rInPlaceUninst = Invoke-PsScript -ScriptPath (Join-Path $inPlaceSubDir 'tools\uninstall.ps1') -Arguments @(
        '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rInPlaceUninst.exitCode -eq 0) "In-place parent detection uninstall failed: $($rInPlaceUninst.output)"
    Remove-Item -LiteralPath $inPlaceSubDir -Recurse -Force
    Assert-SnapshotsEqual -Expected $sidecarOrigSnap -Actual (Get-DirectorySnapshot -RootDir $sidecarGameDir) -Context 'Sidecar after in-place roundtrip'

    # --- Test 3: DiffInstaller mode end-to-end (diff + copy + add) ---
    Write-Host "[Test 3] DiffInstaller mode end-to-end (diff + copy + add + idempotency + uninstall)..."
    $diffWork = Join-Path $testRoot 'diff_work'
    $diffOrigDir = Join-Path $diffWork 'orig'
    $diffTargetDir = Join-Path $diffWork 'target'
    $diffGameDir = Join-Path $testRoot 'mock_diff_game'
    $diffSaveDir = Join-Path $diffGameDir 'saves'

    # Construct realistic binary assets (> 64KB with null bytes and varied byte values)
    $origAssetBytes = New-Object byte[] 70000
    $targetAssetBytes = New-Object byte[] 70512
    for ($i = 0; $i -lt $origAssetBytes.Length; $i++) {
        $origAssetBytes[$i] = [byte](($i * 31 + 7) % 256)
    }
    [Array]::Copy($origAssetBytes, 0, $targetAssetBytes, 0, $origAssetBytes.Length)
    # Modify a region in the middle + append Chinese UTF-8 bytes
    $patchMarker = [System.Text.Encoding]::UTF8.GetBytes("ZH_HANS_PATCHED_BLOCK_中文内容测试_0123456789")
    [Array]::Copy($patchMarker, 0, $targetAssetBytes, 1024, $patchMarker.Length)
    for ($i = $origAssetBytes.Length; $i -lt $targetAssetBytes.Length; $i++) {
        $targetAssetBytes[$i] = [byte](($i * 17 + 3) % 256)
    }

    # Populate origDir, targetDir, and live mock gameDir
    Write-BinaryFile -Path (Join-Path $diffOrigDir 'Game_Data/resources.assets') -Bytes $origAssetBytes
    Write-BinaryFile -Path (Join-Path $diffTargetDir 'Game_Data/resources.assets') -Bytes $targetAssetBytes
    Write-Utf8NoBom -Path (Join-Path $diffOrigDir 'Game_Data/config.json') -Text '{"lang":"en","ver":1}'
    Write-Utf8NoBom -Path (Join-Path $diffTargetDir 'Game_Data/config.json') -Text '{"lang":"zh-CN","ver":1}'
    Write-Utf8NoBom -Path (Join-Path $diffTargetDir 'Game_Data/zh_fonts/NotoSansSC.meta') -Text 'FONT_META_V1'

    Write-Utf8NoBom -Path (Join-Path $diffGameDir 'MockDiffGame.exe') -Text 'MZ-DIFF-EXE'
    Write-BinaryFile -Path (Join-Path $diffGameDir 'Game_Data/resources.assets') -Bytes $origAssetBytes
    Write-Utf8NoBom -Path (Join-Path $diffGameDir 'Game_Data/config.json') -Text '{"lang":"en","ver":1}'
    Write-Utf8NoBom -Path (Join-Path $diffSaveDir 'profile.sav') -Text 'DIFF_GAME_SAVE_DATA'

    $diffOrigSnap = Get-DirectorySnapshot -RootDir $diffGameDir
    $diffSaveSnapBefore = Get-DirectorySnapshot -RootDir $diffSaveDir

    $expectedAssetSha = Get-StreamSha256 -FilePath (Join-Path $diffTargetDir 'Game_Data/resources.assets')
    $expectedConfigSha = Get-StreamSha256 -FilePath (Join-Path $diffTargetDir 'Game_Data/config.json')
    $expectedFontSha = Get-StreamSha256 -FilePath (Join-Path $diffTargetDir 'Game_Data/zh_fonts/NotoSansSC.meta')

    $diffToolToUse = ''
    if (-not [string]::IsNullOrWhiteSpace($RealXdeltaPath) -and (Test-Path -LiteralPath $RealXdeltaPath -PathType Leaf)) {
        $diffToolToUse = (Resolve-Path -LiteralPath $RealXdeltaPath).Path
        Write-Host "         Using real xdelta3 tool: $diffToolToUse"
    }
    else {
        $diffToolToUse = Join-Path $diffWork 'mock_xdelta.ps1'
        New-MockXdeltaDriver -OutPath $diffToolToUse
    }

    $diffSpecPath = Join-Path $diffWork 'spec.json'
    Write-Utf8NoBom -Path $diffSpecPath -Text (([ordered]@{
        schemaVersion    = 1
        mode             = 'DiffInstaller'
        patchId          = 'mock-diff-zh'
        gameSlug         = 'mock-diff'
        gameName         = 'Mock Diff Game'
        gameNameZh       = '模拟差分游戏'
        patchVersion     = '2.0.0'
        steamFolderNames = @('Mock Diff Game')
        markerFiles      = @('MockDiffGame.exe', 'Game_Data/resources.assets')
        processNames     = @('MockDiffNonExistentProcess')
        origDir          = './orig'
        targetDir        = './target'
        diffToolPath     = $diffToolToUse
        diffEntries      = @(
            [ordered]@{ targetRelPath = 'Game_Data/resources.assets' }
        )
        copyEntries      = @(
            [ordered]@{ targetRelPath = 'Game_Data/config.json'; allowMissingOrig = $false }
        )
        addEntries       = @(
            [ordered]@{ targetRelPath = 'Game_Data/zh_fonts/NotoSansSC.meta'; allowOverwriteExisting = $false }
        )
    }) | ConvertTo-Json -Depth 10)

    $diffZip = Join-Path $testRoot 'mock_diff.zip'
    $rDiffBuild = Invoke-PsScript -ScriptPath $builder -Arguments @('-SpecPath', $diffSpecPath, '-OutFile', $diffZip)
    Assert-True ($rDiffBuild.exitCode -eq 0) "DiffInstaller build failed: $($rDiffBuild.output)"
    Assert-True (Test-Path -LiteralPath $diffZip -PathType Leaf) 'DiffInstaller zip missing.'
    Assert-True (Test-Path -LiteralPath "$diffZip.sha256" -PathType Leaf) 'DiffInstaller .sha256 missing.'
    Assert-ZipPs1ScriptsHaveUtf8BomAndCrlf -ZipPath $diffZip

    $diffExtract = Join-Path $testRoot 'diff_extracted'
    Expand-Utf8Zip -ZipPath $diffZip -DestDir $diffExtract

    # Install DiffInstaller
    $rDiffInst1 = Invoke-PsScript -ScriptPath (Join-Path $diffExtract 'tools\install.ps1') -Arguments @(
        '-GameDir', $diffGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rDiffInst1.exitCode -eq 0) "DiffInstaller install #1 failed: $($rDiffInst1.output)"
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $diffGameDir 'Game_Data/resources.assets')) -eq $expectedAssetSha) 'Diff target asset SHA mismatch.'
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $diffGameDir 'Game_Data/config.json')) -eq $expectedConfigSha) 'Diff copy config SHA mismatch.'
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $diffGameDir 'Game_Data/zh_fonts/NotoSansSC.meta')) -eq $expectedFontSha) 'Diff add font SHA mismatch.'
    Assert-True (@(Get-ChildItem -LiteralPath $diffGameDir -Recurse -Filter '*.zh_tmp' -Force).Count -eq 0) 'No .zh_tmp files should remain after install.'

    # Idempotent 2nd install
    $diffBakAsset = Join-Path $diffGameDir '_zh_patch_backup_mock-diff\Game_Data\resources.assets'
    $diffBakTime = (Get-Item -LiteralPath $diffBakAsset).LastWriteTimeUtc
    Start-Sleep -Milliseconds 50
    $rDiffInst2 = Invoke-PsScript -ScriptPath (Join-Path $diffExtract 'tools\install.ps1') -Arguments @(
        '-GameDir', $diffGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rDiffInst2.exitCode -eq 0) "DiffInstaller idempotent install #2 failed: $($rDiffInst2.output)"
    Assert-True ((Get-Item -LiteralPath $diffBakAsset).LastWriteTimeUtc -eq $diffBakTime) 'DiffInstaller idempotent install must not touch backup.'

    # Uninstall -> 100% byte-exact restoration
    $rDiffUninst = Invoke-PsScript -ScriptPath (Join-Path $diffExtract 'tools\uninstall.ps1') -Arguments @(
        '-GameDir', $diffGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rDiffUninst.exitCode -eq 0) "DiffInstaller uninstall failed: $($rDiffUninst.output)"
    Assert-SnapshotsEqual -Expected $diffOrigSnap -Actual (Get-DirectorySnapshot -RootDir $diffGameDir) -Context 'DiffInstaller post-uninstall'
    Assert-SnapshotsEqual -Expected $diffSaveSnapBefore -Actual (Get-DirectorySnapshot -RootDir $diffSaveDir) -Context 'DiffInstaller saves'

    # --- Test 4: Negative Safety Case N1 - Tampered original file (exit 2, zero modifications) ---
    Write-Host "[Test 4] Negative N1: Tampered original file -> exit 2, zero modifications..."
    $tamperedGameDir = Join-Path $testRoot 'neg_tampered_game'
    Copy-Item -LiteralPath $diffGameDir -Destination $tamperedGameDir -Recurse -Force
    $tamperedBytes = New-Object byte[] $origAssetBytes.Length
    [Array]::Copy($origAssetBytes, 0, $tamperedBytes, 0, $origAssetBytes.Length)
    $tamperedBytes[0] = [byte]($tamperedBytes[0] -bxor 0xFF)
    Write-BinaryFile -Path (Join-Path $tamperedGameDir 'Game_Data/resources.assets') -Bytes $tamperedBytes
    $tamperedSnapBefore = Get-DirectorySnapshot -RootDir $tamperedGameDir

    $rTampered = Invoke-PsScript -ScriptPath (Join-Path $diffExtract 'tools\install.ps1') -Arguments @(
        '-GameDir', $tamperedGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rTampered.exitCode -eq 2) "Tampered original file must exit 2 (got $($rTampered.exitCode)): $($rTampered.output)"
    Assert-SnapshotsEqual -Expected $tamperedSnapBefore -Actual (Get-DirectorySnapshot -RootDir $tamperedGameDir) -Context 'Tampered original zero-modification'

    # --- Test 5: Negative Safety Case N2 - Old patch version installed (exit 3, zero modifications) ---
    Write-Host "[Test 5] Negative N2: Old version zh_patch_installed.json -> exit 3, zero modifications..."
    $oldVerGameDir = Join-Path $testRoot 'neg_oldver_game'
    Copy-Item -LiteralPath $diffGameDir -Destination $oldVerGameDir -Recurse -Force
    Write-Utf8NoBom -Path (Join-Path $oldVerGameDir 'zh_patch_installed.json') -Text (([ordered]@{
        schemaVersion = 1
        patchId       = 'mock-diff-zh'
        patchVersion  = '0.9.0-old'
        mode          = 'DiffInstaller'
        backupDirName = '_zh_patch_backup_mock-diff'
        backedUpFiles = @()
        addedFiles    = @()
        createdDirs   = @()
    }) | ConvertTo-Json -Depth 10)
    $oldVerSnapBefore = Get-DirectorySnapshot -RootDir $oldVerGameDir

    $rOldVer = Invoke-PsScript -ScriptPath (Join-Path $diffExtract 'tools\install.ps1') -Arguments @(
        '-GameDir', $oldVerGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rOldVer.exitCode -eq 3) "Old installed version must exit 3 (got $($rOldVer.exitCode)): $($rOldVer.output)"
    Assert-SnapshotsEqual -Expected $oldVerSnapBefore -Actual (Get-DirectorySnapshot -RootDir $oldVerGameDir) -Context 'Old version zero-modification'

    # --- Test 6: Negative Safety Case N3 - Corrupted payload / post-write hash mismatch (atomic abort, original intact, no .zh_tmp) ---
    Write-Host "[Test 6] Negative N3: Corrupted payload -> atomic abort, original intact, no .zh_tmp..."
    $corruptPkgDir = Join-Path $testRoot 'neg_corrupt_pkg'
    Copy-Item -LiteralPath $diffExtract -Destination $corruptPkgDir -Recurse -Force
    # Corrupt the copy payload so its output SHA-256 will mismatch targetSha256 AFTER diff entry already staged to .zh_tmp!
    Write-Utf8NoBom -Path (Join-Path $corruptPkgDir 'payload\files\Game_Data\config.json') -Text '{"lang":"CORRUPTED"}'

    $corruptGameDir = Join-Path $testRoot 'neg_corrupt_game'
    Copy-Item -LiteralPath $diffGameDir -Destination $corruptGameDir -Recurse -Force
    $corruptSnapBefore = Get-DirectorySnapshot -RootDir $corruptGameDir

    $rCorrupt = Invoke-PsScript -ScriptPath (Join-Path $corruptPkgDir 'tools\install.ps1') -Arguments @(
        '-GameDir', $corruptGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rCorrupt.exitCode -ne 0) "Corrupted payload must fail with non-zero exit code: $($rCorrupt.output)"
    Assert-True (@(Get-ChildItem -LiteralPath $corruptGameDir -Recurse -Filter '*.zh_tmp' -Force).Count -eq 0) 'No .zh_tmp files may remain after corrupted payload abort.'
    Assert-SnapshotsEqual -Expected $corruptSnapBefore -Actual (Get-DirectorySnapshot -RootDir $corruptGameDir) -Context 'Corrupted payload atomic rollback'

    # --- Test 7: Negative Safety Case N4 - Running game process check (zero modifications) ---
    Write-Host "[Test 7] Negative N4: Running process detected -> exit 4, zero modifications..."
    $procPkgDir = Join-Path $testRoot 'neg_proc_pkg'
    Copy-Item -LiteralPath $diffExtract -Destination $procPkgDir -Recurse -Force
    $currentProcName = (Get-Process -Id $PID).ProcessName
    $procManifestPath = Join-Path $procPkgDir 'tools\patch_manifest.json'
    $procManifest = ([System.IO.File]::ReadAllText($procManifestPath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json
    $procManifest.processNames = @($currentProcName)
    Write-Utf8NoBom -Path $procManifestPath -Text ($procManifest | ConvertTo-Json -Depth 10)

    $procGameDir = Join-Path $testRoot 'neg_proc_game'
    Copy-Item -LiteralPath $diffGameDir -Destination $procGameDir -Recurse -Force
    $procSnapBefore = Get-DirectorySnapshot -RootDir $procGameDir

    $rProcInst = Invoke-PsScript -ScriptPath (Join-Path $procPkgDir 'tools\install.ps1') -Arguments @(
        '-GameDir', $procGameDir, '-NonInteractive'
    )
    Assert-True ($rProcInst.exitCode -eq 4) "Running process must block install with exit 4 (got $($rProcInst.exitCode)): $($rProcInst.output)"
    Assert-SnapshotsEqual -Expected $procSnapBefore -Actual (Get-DirectorySnapshot -RootDir $procGameDir) -Context 'Running process install zero-modification'

    $rProcUninst = Invoke-PsScript -ScriptPath (Join-Path $procPkgDir 'tools\uninstall.ps1') -Arguments @(
        '-GameDir', $procGameDir, '-NonInteractive'
    )
    Assert-True ($rProcUninst.exitCode -eq 4) "Running process must block uninstall with exit 4 (got $($rProcUninst.exitCode)): $($rProcUninst.output)"
    Assert-SnapshotsEqual -Expected $procSnapBefore -Actual (Get-DirectorySnapshot -RootDir $procGameDir) -Context 'Running process uninstall zero-modification'

    # --- Test 8: diffTool 4-level fallback (LOCALIZATION_XDELTA3_PATH & LOCALIZATION_LOCAL_TOOLS_ROOT) ---
    Write-Host "[Test 8] DiffTool env fallback resolution (LOCALIZATION_XDELTA3_PATH & LOCALIZATION_LOCAL_TOOLS_ROOT)..."
    $fallbackWork = Join-Path $testRoot 'difftool_fallback_work'
    Ensure-Dir -Path $fallbackWork
    $prevEnvXdelta = [System.Environment]::GetEnvironmentVariable('LOCALIZATION_XDELTA3_PATH')
    $prevEnvToolsRoot = [System.Environment]::GetEnvironmentVariable('LOCALIZATION_LOCAL_TOOLS_ROOT')
    try {
        # Level 2: LOCALIZATION_XDELTA3_PATH
        $fallbackSpecL2 = Join-Path $fallbackWork 'spec_l2.json'
        Write-Utf8NoBom -Path $fallbackSpecL2 -Text (([ordered]@{
            schemaVersion = 1
            mode          = 'DiffInstaller'
            patchId       = 'mock-diff-env-l2'
            gameName      = 'Mock Diff Env L2'
            patchVersion  = '1.0.0'
            markerFiles   = @('MockDiffGame.exe')
            origDir       = $diffOrigDir
            targetDir     = $diffTargetDir
            diffEntries   = @([ordered]@{ targetRelPath = 'Game_Data/resources.assets' })
        }) | ConvertTo-Json -Depth 10)
        $env:LOCALIZATION_XDELTA3_PATH = $diffToolToUse
        $env:LOCALIZATION_LOCAL_TOOLS_ROOT = ''
        $l2Zip = Join-Path $testRoot 'mock_diff_l2.zip'
        $rL2 = Invoke-PsScript -ScriptPath $builder -Arguments @('-SpecPath', $fallbackSpecL2, '-OutFile', $l2Zip)
        Assert-True ($rL2.exitCode -eq 0) "LOCALIZATION_XDELTA3_PATH fallback failed: $($rL2.output)"

        # Level 3: LOCALIZATION_LOCAL_TOOLS_ROOT\xdelta3\xdelta3.exe (using prebuilt delta from diffExtract)
        $fakeToolsRoot = Join-Path $fallbackWork 'fake_local_tools'
        Write-Utf8NoBom -Path (Join-Path $fakeToolsRoot 'xdelta3\xdelta3.exe') -Text 'MZ-STUB-XDELTA3'
        $prebuiltDelta = Join-Path $diffExtract 'payload\diff\Game_Data\resources.assets.xdelta'
        $fallbackSpecL3 = Join-Path $fallbackWork 'spec_l3.json'
        Write-Utf8NoBom -Path $fallbackSpecL3 -Text (([ordered]@{
            schemaVersion = 1
            mode          = 'DiffInstaller'
            patchId       = 'mock-diff-env-l3'
            gameName      = 'Mock Diff Env L3'
            patchVersion  = '1.0.0'
            markerFiles   = @('MockDiffGame.exe')
            origDir       = $diffOrigDir
            targetDir     = $diffTargetDir
            diffEntries   = @([ordered]@{
                targetRelPath = 'Game_Data/resources.assets'
                deltaPath     = $prebuiltDelta
            })
        }) | ConvertTo-Json -Depth 10)
        $env:LOCALIZATION_XDELTA3_PATH = ''
        $env:LOCALIZATION_LOCAL_TOOLS_ROOT = $fakeToolsRoot
        $l3Zip = Join-Path $testRoot 'mock_diff_l3.zip'
        $rL3 = Invoke-PsScript -ScriptPath $builder -Arguments @('-SpecPath', $fallbackSpecL3, '-OutFile', $l3Zip)
        Assert-True ($rL3.exitCode -eq 0) "LOCALIZATION_LOCAL_TOOLS_ROOT fallback failed: $($rL3.output)"
        $zL3 = [System.IO.Compression.ZipFile]::OpenRead($l3Zip)
        try {
            $hasBundledXdelta = [bool]($zL3.Entries | Where-Object { $_.FullName -eq 'tools/xdelta3.exe' } | Select-Object -First 1)
            Assert-True $hasBundledXdelta 'Level-3 LOCALIZATION_LOCAL_TOOLS_ROOT fallback should bundle tools/xdelta3.exe.'
        }
        finally { $zL3.Dispose() }
    }
    finally {
        $env:LOCALIZATION_XDELTA3_PATH = $prevEnvXdelta
        $env:LOCALIZATION_LOCAL_TOOLS_ROOT = $prevEnvToolsRoot
    }

    # --- Test 9: Tricky Windows extracted directory path (Chinese + spaces + () + & + !) via cmd.exe /c ---
    Write-Host "[Test 9] Tricky Windows path ([测试] Patch (v1) & 测!试) via cmd.exe /c install -> idempotent -> uninstall + missing tools\install.ps1..."
    $trickyExtract = Join-Path $testRoot '[测试] Patch (v1) & 测!试'
    Expand-Utf8Zip -ZipPath $sidecarZip -DestDir $trickyExtract

    $trickyGameDir = Join-Path $testRoot 'tricky_target_game'
    Copy-Item -LiteralPath $sidecarGameDir -Destination $trickyGameDir -Recurse -Force
    $trickyOrigSnap = Get-DirectorySnapshot -RootDir $trickyGameDir

    $trickyInstallBat = Join-Path $trickyExtract '安装汉化.bat'
    $trickyUninstallBat = Join-Path $trickyExtract '卸载汉化.bat'

    # 1st install via cmd.exe /c from tricky directory
    $rTrickyInst1 = Invoke-BatLauncher -BatPath $trickyInstallBat -Arguments @(
        '-GameDir', $trickyGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rTrickyInst1.exitCode -eq 0) "Tricky-path .bat install #1 failed (exit $($rTrickyInst1.exitCode)): $($rTrickyInst1.output)"
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $trickyGameDir 'data/lang.cfg')) -eq $expectedLangSha) 'Tricky-path copy file hash mismatch.'
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $trickyGameDir 'BepInEx/plugins/MockZhPlugin.dll')) -eq $expectedDllSha) 'Tricky-path add dll hash mismatch.'
    Assert-True ((Get-StreamSha256 -FilePath (Join-Path $trickyGameDir 'BepInEx/plugins/zh_dict.json')) -eq $expectedDictSha) 'Tricky-path add json hash mismatch.'

    $trickyStatePath = Join-Path $trickyGameDir 'zh_patch_installed.json'
    $trickyBakCfg = Join-Path $trickyGameDir '_zh_patch_backup_mock-sidecar\data\lang.cfg'
    Assert-True (Test-Path -LiteralPath $trickyStatePath -PathType Leaf) 'Tricky-path zh_patch_installed.json missing.'
    Assert-True (Test-Path -LiteralPath $trickyBakCfg -PathType Leaf) 'Tricky-path backup file missing.'
    $trickyBakTimeBefore = (Get-Item -LiteralPath $trickyBakCfg).LastWriteTimeUtc
    $trickyStateBefore = ([System.IO.File]::ReadAllText($trickyStatePath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json
    Start-Sleep -Milliseconds 50

    # 2nd install (idempotent) via cmd.exe /c
    $rTrickyInst2 = Invoke-BatLauncher -BatPath $trickyInstallBat -Arguments @(
        '-GameDir', $trickyGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rTrickyInst2.exitCode -eq 0) "Tricky-path .bat idempotent install #2 failed (exit $($rTrickyInst2.exitCode)): $($rTrickyInst2.output)"
    Assert-True ((Get-Item -LiteralPath $trickyBakCfg).LastWriteTimeUtc -eq $trickyBakTimeBefore) 'Tricky-path idempotent install must not touch backup.'
    $trickyStateAfter = ([System.IO.File]::ReadAllText($trickyStatePath, [System.Text.Encoding]::UTF8)) | ConvertFrom-Json
    Assert-True ($trickyStateAfter.installedAtUtc -eq $trickyStateBefore.installedAtUtc) 'Tricky-path idempotent install must not overwrite state.'

    # Uninstall via cmd.exe /c -> byte-exact restoration
    $rTrickyUninst = Invoke-BatLauncher -BatPath $trickyUninstallBat -Arguments @(
        '-GameDir', $trickyGameDir, '-NonInteractive', '-SkipProcessCheck'
    )
    Assert-True ($rTrickyUninst.exitCode -eq 0) "Tricky-path .bat uninstall failed (exit $($rTrickyUninst.exitCode)): $($rTrickyUninst.output)"
    Assert-SnapshotsEqual -Expected $trickyOrigSnap -Actual (Get-DirectorySnapshot -RootDir $trickyGameDir) -Context 'Tricky-path post-uninstall'

    # Missing tools\install.ps1 in tricky path -> non-zero exit code without hanging
    Remove-Item -LiteralPath (Join-Path $trickyExtract 'tools\install.ps1') -Force
    $rTrickyMissing = Invoke-BatLauncher -BatPath $trickyInstallBat -Arguments @('-NonInteractive')
    Assert-True ($rTrickyMissing.exitCode -ne 0) "Tricky-path launcher missing tools\install.ps1 must return non-zero exit code (got $($rTrickyMissing.exitCode)): $($rTrickyMissing.output)"

    Write-Host ""
    Write-Host "All Patch Kit end-to-end tests passed."
}
finally {
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
