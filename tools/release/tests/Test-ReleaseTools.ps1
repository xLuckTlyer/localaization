Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Add-Type -AssemblyName System.IO.Compression
Add-Type -AssemblyName System.IO.Compression.FileSystem

$releaseDir = Split-Path -Parent $PSScriptRoot
$validator = Join-Path $releaseDir 'Test-ReleasePackage.ps1'
$builder = Join-Path $releaseDir 'New-ReleasePackage.ps1'
$testRoot = Join-Path $PSScriptRoot ("localization_release_tests_" + [guid]::NewGuid().ToString('N'))

$script:passed = 0
function Assert-True {
    param([bool] $Condition, [string] $Message)
    if (-not $Condition) { throw $Message }
    $script:passed++
}

function New-TestZip {
    param([string] $Path, [object[]] $Entries)

    $zip = [System.IO.Compression.ZipFile]::Open($Path, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($item in $Entries) {
            $entry = $zip.CreateEntry($item.path)
            $writer = [System.IO.StreamWriter]::new($entry.Open())
            try { $writer.Write([string] $item.content) } finally { $writer.Dispose() }
        }
    }
    finally {
        $zip.Dispose()
    }
}

function Invoke-Validator {
    param([string] $Path)
    $output = @(& powershell -NoProfile -ExecutionPolicy Bypass -File $validator -PackagePath $Path -AllowedRoots game 2>&1)
    return [pscustomobject]@{ exitCode = $LASTEXITCODE; output = ($output -join "`n") }
}

New-Item -ItemType Directory -Force -Path $testRoot | Out-Null

try {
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

    $rootedZip = Join-Path $testRoot 'absolute.zip'
    New-TestZip -Path $rootedZip -Entries @(
        [pscustomobject]@{ path = 'PATCH_INFO.txt'; content = 'test' },
        [pscustomobject]@{ path = '/game/test.txt'; content = 'invalid' }
    )
    $rooted = Invoke-Validator -Path $rootedZip
    Assert-True ($rooted.exitCode -eq 1) 'A rooted entry must fail even if its first folder is allowed.'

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
    $builderOutput = @(& powershell -NoProfile -ExecutionPolicy Bypass -File $builder -StageDir $invalidStage -OutFile $failedOut -AllowedRoots game 2>&1)
    $builderExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousErrorAction
    Assert-True ($builderExitCode -ne 0) 'Builder should fail when validation fails.'
    Assert-True (-not (Test-Path -LiteralPath $failedOut)) 'Failed builder must not publish a final zip.'
    Assert-True (-not (Test-Path -LiteralPath "$failedOut.sha256")) 'Failed builder must not publish a checksum.'

    $validOut = Join-Path $testRoot '中文补丁.zip'
    & $builder -StageDir $invalidStage -OutFile $validOut -AllowedRoots @('game', 'extras')
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try { $expected = -join ($sha.ComputeHash([IO.File]::ReadAllBytes($validOut)) | ForEach-Object { $_.ToString('x2') }) }
    finally { $sha.Dispose() }
    $checksum = Get-Content -LiteralPath "$validOut.sha256" -Encoding UTF8
    Assert-True ($checksum -ceq "$expected  中文补丁.zip") 'Checksum must match the published zip and preserve its file name.'
    $archive = [System.IO.Compression.ZipFile]::OpenRead($validOut)
    try {
        $paths = @($archive.Entries | ForEach-Object { $_.FullName.Replace('\', '/') })
        Assert-True ($paths -contains 'game/test.txt' -and $paths -contains 'extras/unrelated.txt') 'Both declared roots must be packaged without an outer folder.'
    }
    finally { $archive.Dispose() }

    Write-Host 'Release tool tests passed.'
    Write-Host "Assertions passed: $script:passed"
}
finally {
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
