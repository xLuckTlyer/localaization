Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$releaseDir = Split-Path -Parent $PSScriptRoot
$validator = Join-Path $releaseDir 'Test-ReleasePackage.ps1'
$builder = Join-Path $releaseDir 'New-ReleasePackage.ps1'
$psExe = (Get-Process -Id $PID).Path
if ([string]::IsNullOrWhiteSpace($psExe)) { $psExe = 'powershell.exe' }
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("localization_release_tests_" + [guid]::NewGuid().ToString('N'))

function Assert-True {
    param([bool] $Condition, [string] $Message)
    if (-not $Condition) { throw $Message }
}

function New-TestZip {
    param(
        [string] $Path,
        [object[]] $Entries
    )

    if (Test-Path -LiteralPath $Path) { Remove-Item -LiteralPath $Path -Force }
    $zip = [System.IO.Compression.ZipFile]::Open($Path, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($item in $Entries) {
            $entry = $zip.CreateEntry($item.path)
            $hasBomProp = $item.PSObject.Properties['utf8Bom']
            $useBom = ($null -ne $hasBomProp) -and ([bool]$hasBomProp.Value)
            $encoding = if ($useBom) { [System.Text.UTF8Encoding]::new($true) } else { [System.Text.UTF8Encoding]::new($false) }
            $writer = [System.IO.StreamWriter]::new($entry.Open(), $encoding)
            try { $writer.Write([string] $item.content) } finally { $writer.Dispose() }
        }
    }
    finally {
        $zip.Dispose()
    }
}

function Invoke-Validator {
    param(
        [string] $Path,
        [string] $PackageMode = '',
        [string[]] $AllowedRoots = @('game')
    )

    $validatorParams = @{
        PackagePath = $Path
    }
    if (-not [string]::IsNullOrWhiteSpace($PackageMode)) {
        $validatorParams['PackageMode'] = $PackageMode
    }
    if ($PackageMode -eq '' -or $PackageMode -eq 'Overlay') {
        $validatorParams['AllowedRoots'] = $AllowedRoots
    }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $global:LASTEXITCODE = 0
        $output = @(& $validator @validatorParams *>&1 | Out-String -Width 4096)
        $code = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
    return [pscustomobject]@{ exitCode = $code; output = ($output -join "`n") }
}

New-Item -ItemType Directory -Force -Path $testRoot | Out-Null

try {
    # --- Original 4 tests (backward compatibility for default Overlay mode) ---
    $validZip = Join-Path $testRoot 'valid.zip'
    New-TestZip -Path $validZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'test' },
        [pscustomobject]@{ path = 'game/tl/chinese/test.rpy'; content = 'translate chinese test:' }
    )
    $valid = Invoke-Validator -Path $validZip
    Assert-True ($valid.exitCode -eq 0) "Valid package should pass. Output: $($valid.output)"

    $outsideZip = Join-Path $testRoot 'outside-root.zip'
    New-TestZip -Path $outsideZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'test' },
        [pscustomobject]@{ path = 'game/tl/chinese/test.rpy'; content = 'ok' },
        [pscustomobject]@{ path = 'extras/unrelated.txt'; content = 'not allowed' }
    )
    $outside = Invoke-Validator -Path $outsideZip
    Assert-True ($outside.exitCode -eq 1) 'Package with an extra top-level root must fail.'
    Assert-True ($outside.output -match 'outside the allowed') 'Outside-root failure should explain the allowed-root violation.'

    $duplicateZip = Join-Path $testRoot 'duplicate.zip'
    New-TestZip -Path $duplicateZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'test' },
        [pscustomobject]@{ path = 'game/test.txt'; content = 'first' },
        [pscustomobject]@{ path = 'game/test.txt'; content = 'second' }
    )
    $duplicate = Invoke-Validator -Path $duplicateZip
    Assert-True ($duplicate.exitCode -eq 1) 'Package with duplicate zip paths must fail.'

    $invalidStage = Join-Path $testRoot 'invalid-stage'
    New-Item -ItemType Directory -Force -Path (Join-Path $invalidStage 'game') | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $invalidStage 'extras') | Out-Null
    Set-Content -LiteralPath (Join-Path $invalidStage 'PATCH_INFO.txt') -Value 'test' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $invalidStage 'game/test.txt') -Value 'ok' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $invalidStage 'extras/unrelated.txt') -Value 'not allowed' -Encoding UTF8
    $failedOut = Join-Path $testRoot 'should-not-exist.zip'
    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $builderOutput = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $builder -StageDir $invalidStage -OutFile $failedOut -AllowedRoots game 2>&1)
    $builderExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousErrorAction
    Assert-True ($builderExitCode -ne 0) 'Builder should fail when validation fails.'
    Assert-True (-not (Test-Path -LiteralPath $failedOut)) 'Failed builder must not publish a final zip.'
    Assert-True (-not (Test-Path -LiteralPath "$failedOut.sha256")) 'Failed builder must not publish a checksum.'

    # 4b. Regression: New-ReleasePackage.ps1 with multiple -AllowedRoots @('game', 'mods') must succeed
    $multiRootStage = Join-Path $testRoot 'multi-root-stage'
    New-Item -ItemType Directory -Force -Path (Join-Path $multiRootStage 'game/tl/chinese') | Out-Null
    New-Item -ItemType Directory -Force -Path (Join-Path $multiRootStage 'mods/zh_mod') | Out-Null
    Set-Content -LiteralPath (Join-Path $multiRootStage 'PATCH_INFO.txt') -Value 'multi-root test' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $multiRootStage 'game/tl/chinese/test.rpy') -Value 'translate chinese test:' -Encoding UTF8
    Set-Content -LiteralPath (Join-Path $multiRootStage 'mods/zh_mod/readme.txt') -Value 'mod ok' -Encoding UTF8
    $multiRootOut = Join-Path $testRoot 'multi-root-ok.zip'
    $global:LASTEXITCODE = 0
    & $builder -StageDir $multiRootStage -OutFile $multiRootOut -AllowedRoots @('game', 'mods') | Out-Null
    Assert-True ($LASTEXITCODE -eq 0) "Builder with multiple -AllowedRoots @('game', 'mods') should exit 0; got $LASTEXITCODE."
    Assert-True (Test-Path -LiteralPath $multiRootOut -PathType Leaf) 'Builder with multiple -AllowedRoots should create the final zip.'
    Assert-True (Test-Path -LiteralPath "$multiRootOut.sha256" -PathType Leaf) 'Builder with multiple -AllowedRoots should create the checksum file.'
    $multiRootCheck = Invoke-Validator -Path $multiRootOut -AllowedRoots @('game', 'mods')
    Assert-True ($multiRootCheck.exitCode -eq 0) "Multi-root package should pass validator. Output: $($multiRootCheck.output)"

    # --- New tests for upgraded Test-ReleasePackage.ps1 (Sidecar, DiffInstaller, BOM, hardcoded paths, manifest checks) ---
    $sampleShaA = 'a' * 64
    $sampleShaB = 'b' * 64
    $cleanPs1 = "Write-Host 'ok'`r`n"
    $cleanBat = "@echo off`r`necho ok`r`n"

    # 5. Valid Sidecar package (with declared .dll and .pck components in payload/)
    $sidecarManifest = [ordered]@{
        schemaVersion = 1
        mode = 'Sidecar'
        patchId = 'demo-sidecar'
        gameName = 'Demo Sidecar'
        patchVersion = '1.0.0'
        markerFiles = @('Demo.exe')
        entries = @(
            [ordered]@{
                kind = 'add'
                targetRelPath = 'BepInEx/plugins/ZhPatch.dll'
                payloadPath = 'payload/BepInEx/plugins/ZhPatch.dll'
                targetSha256 = $sampleShaA
            },
            [ordered]@{
                kind = 'add'
                targetRelPath = 'zh_overlay.pck'
                payloadPath = 'payload/zh_overlay.pck'
                targetSha256 = $sampleShaB
            }
        )
    } | ConvertTo-Json -Depth 10

    $validSidecarZip = Join-Path $testRoot 'valid-sidecar.zip'
    New-TestZip -Path $validSidecarZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Sidecar info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = '卸载汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $sidecarManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/BepInEx/plugins/ZhPatch.dll'; content = 'dummy-dll' },
        [pscustomobject]@{ path = 'payload/zh_overlay.pck'; content = 'dummy-pck' }
    )
    $sidecarRes = Invoke-Validator -Path $validSidecarZip -PackageMode 'Sidecar'
    Assert-True ($sidecarRes.exitCode -eq 0) "Valid Sidecar package should pass. Output: $($sidecarRes.output)"
    Assert-True ($sidecarRes.output -match 'Declared bundled components') 'Valid Sidecar output should audit declared dll/pck components.'
    Assert-True ($sidecarRes.output -notmatch 'Executable/runtime file found') 'Declared Sidecar .dll should not emit undeclared executable warning.'

    # 6. Valid DiffInstaller package (with declared tools/xdelta3.exe)
    $diffManifest = [ordered]@{
        schemaVersion = 1
        mode = 'DiffInstaller'
        patchId = 'demo-diff'
        gameName = 'Demo Diff'
        patchVersion = '1.0.0'
        markerFiles = @('Demo.exe')
        diffTool = 'xdelta3.exe'
        entries = @(
            [ordered]@{
                kind = 'diff'
                targetRelPath = 'data/resources.assets'
                payloadPath = 'payload/diff/data/resources.assets.xdelta'
                origSha256 = $sampleShaA
                targetSha256 = $sampleShaB
            }
        )
    } | ConvertTo-Json -Depth 10

    $validDiffZip = Join-Path $testRoot 'valid-diff.zip'
    New-TestZip -Path $validDiffZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Diff info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = '卸载汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $diffManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/xdelta3.exe'; content = 'MZ-stub' },
        [pscustomobject]@{ path = 'payload/diff/data/resources.assets.xdelta'; content = 'delta-bytes' }
    )
    $diffRes = Invoke-Validator -Path $validDiffZip -PackageMode 'DiffInstaller'
    Assert-True ($diffRes.exitCode -eq 0) "Valid DiffInstaller package should pass. Output: $($diffRes.output)"
    Assert-True ($diffRes.output -match 'tools/xdelta3\.exe') 'Valid DiffInstaller output should audit declared xdelta3.exe.'

    # 7. .ps1 missing UTF-8 BOM must fail (error)
    $noBomZip = Join-Path $testRoot 'no-bom-ps1.zip'
    New-TestZip -Path $noBomZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Sidecar info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $sidecarManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $false },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/BepInEx/plugins/ZhPatch.dll'; content = 'dummy-dll' },
        [pscustomobject]@{ path = 'payload/zh_overlay.pck'; content = 'dummy-pck' }
    )
    $noBomRes = Invoke-Validator -Path $noBomZip -PackageMode 'Sidecar'
    Assert-True ($noBomRes.exitCode -eq 1) "Package with .ps1 missing UTF-8 BOM must fail. Output: $($noBomRes.output)"
    Assert-True ($noBomRes.output -match 'UTF-8 BOM') 'Missing BOM error should explain UTF-8 BOM requirement.'

    # 8. Script containing hardcoded local absolute path must fail (error)
    $leakedPathSample = 'D:' + '\' + 'Workspace' + '\' + 'sample_proj'
    $hardcodedZip = Join-Path $testRoot 'hardcoded-path.zip'
    New-TestZip -Path $hardcodedZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Sidecar info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $sidecarManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = "`$x = '$leakedPathSample'`r`n"; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/BepInEx/plugins/ZhPatch.dll'; content = 'dummy-dll' },
        [pscustomobject]@{ path = 'payload/zh_overlay.pck'; content = 'dummy-pck' }
    )
    $hardcodedRes = Invoke-Validator -Path $hardcodedZip -PackageMode 'Sidecar'
    Assert-True ($hardcodedRes.exitCode -eq 1) "Package with hardcoded local path in .ps1 must fail. Output: $($hardcodedRes.output)"
    Assert-True ($hardcodedRes.output -match 'Hardcoded local') 'Hardcoded path failure should report the leak.'

    # 9a. Payload mismatch: manifest declares payloadPath missing from zip -> fail
    $missingPayloadZip = Join-Path $testRoot 'missing-payload.zip'
    New-TestZip -Path $missingPayloadZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Sidecar info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $sidecarManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/BepInEx/plugins/ZhPatch.dll'; content = 'dummy-dll' }
    )
    $missingPayloadRes = Invoke-Validator -Path $missingPayloadZip -PackageMode 'Sidecar'
    Assert-True ($missingPayloadRes.exitCode -eq 1) "Missing manifest payloadPath must fail. Output: $($missingPayloadRes.output)"
    Assert-True ($missingPayloadRes.output -match 'missing from the zip') 'Missing payload error should mention missing payloadPath.'

    # 9b. Payload mismatch: undeclared orphan file under payload/ -> fail
    $orphanPayloadZip = Join-Path $testRoot 'orphan-payload.zip'
    New-TestZip -Path $orphanPayloadZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Sidecar info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $sidecarManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/BepInEx/plugins/ZhPatch.dll'; content = 'dummy-dll' },
        [pscustomobject]@{ path = 'payload/zh_overlay.pck'; content = 'dummy-pck' },
        [pscustomobject]@{ path = 'payload/sneaky_orphan.txt'; content = 'undeclared' }
    )
    $orphanRes = Invoke-Validator -Path $orphanPayloadZip -PackageMode 'Sidecar'
    Assert-True ($orphanRes.exitCode -eq 1) "Undeclared orphan file in payload/ must fail. Output: $($orphanRes.output)"
    Assert-True ($orphanRes.output -match 'orphan file') 'Orphan payload error should report unregistered orphan file.'

    # 10. Missing xdelta3 diff tool when diff entries exist -> fail
    $missingXdeltaZip = Join-Path $testRoot 'missing-xdelta.zip'
    New-TestZip -Path $missingXdeltaZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Diff info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $diffManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/diff/data/resources.assets.xdelta'; content = 'delta-bytes' }
    )
    $missingXdeltaRes = Invoke-Validator -Path $missingXdeltaZip -PackageMode 'DiffInstaller'
    Assert-True ($missingXdeltaRes.exitCode -eq 1) "DiffInstaller missing xdelta3 must fail. Output: $($missingXdeltaRes.output)"
    Assert-True ($missingXdeltaRes.output -match 'diff tool') 'Missing diff tool error should report missing diff tool.'

    # 11. Tampered payload content causing payloadSha256 mismatch -> fail
    $tamperedPayloadManifest = [ordered]@{
        schemaVersion = 1
        mode = 'Sidecar'
        patchId = 'demo-tampered-payload'
        gameName = 'Demo Tampered Payload'
        patchVersion = '1.0.0'
        markerFiles = @('Demo.exe')
        entries = @(
            [ordered]@{
                kind = 'add'
                targetRelPath = 'BepInEx/plugins/ZhPatch.dll'
                payloadPath = 'payload/BepInEx/plugins/ZhPatch.dll'
                targetSha256 = $sampleShaA
                payloadSha256 = $sampleShaA
            }
        )
    } | ConvertTo-Json -Depth 10

    $tamperedPayloadZip = Join-Path $testRoot 'tampered-payload-sha.zip'
    New-TestZip -Path $tamperedPayloadZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Sidecar info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $tamperedPayloadManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/BepInEx/plugins/ZhPatch.dll'; content = 'tampered-bytes-not-matching-sha' }
    )
    $tamperedPayloadRes = Invoke-Validator -Path $tamperedPayloadZip -PackageMode 'Sidecar'
    Assert-True ($tamperedPayloadRes.exitCode -eq 1) "Package with payloadSha256 mismatch must fail. Output: $($tamperedPayloadRes.output)"
    Assert-True ($tamperedPayloadRes.output -match 'Payload SHA-256 mismatch') 'Tampered payload failure should report Payload SHA-256 mismatch.'

    # 12. Duplicate targetRelPath (case-insensitive) in patch_manifest.json -> fail
    $dupTargetManifest = [ordered]@{
        schemaVersion = 1
        mode = 'Sidecar'
        patchId = 'demo-dup-target'
        gameName = 'Demo Dup Target'
        patchVersion = '1.0.0'
        markerFiles = @('Demo.exe')
        entries = @(
            [ordered]@{
                kind = 'add'
                targetRelPath = 'data/Lang.json'
                payloadPath = 'payload/a.json'
                targetSha256 = $sampleShaA
            },
            [ordered]@{
                kind = 'add'
                targetRelPath = 'data/lang.json'
                payloadPath = 'payload/b.json'
                targetSha256 = $sampleShaB
            }
        )
    } | ConvertTo-Json -Depth 10

    $dupTargetZip = Join-Path $testRoot 'dup-manifest-target.zip'
    New-TestZip -Path $dupTargetZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'Sidecar info' },
        [pscustomobject]@{ path = '安装汉化.bat'; content = $cleanBat },
        [pscustomobject]@{ path = 'tools/patch_manifest.json'; content = $dupTargetManifest },
        [pscustomobject]@{ path = 'tools/install.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'tools/uninstall.ps1'; content = $cleanPs1; utf8Bom = $true },
        [pscustomobject]@{ path = 'payload/a.json'; content = '{}' },
        [pscustomobject]@{ path = 'payload/b.json'; content = '{}' }
    )
    $dupTargetRes = Invoke-Validator -Path $dupTargetZip -PackageMode 'Sidecar'
    Assert-True ($dupTargetRes.exitCode -eq 1) "Package with duplicate manifest targetRelPath must fail. Output: $($dupTargetRes.output)"
    Assert-True ($dupTargetRes.output -match 'Duplicate targetRelPath') 'Duplicate targetRelPath failure should explain the conflict.'

    $global:LASTEXITCODE = 0
    Write-Host 'Release tool tests passed.'
}
finally {
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
