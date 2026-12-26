param(
    [Parameter(Mandatory = $true)]
    [string] $StageDir,

    [Parameter(Mandatory = $true)]
    [string] $OutFile,

    [string[]] $AllowedRoots = @("game"),

    [switch] $Force,

    [switch] $SkipValidation
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$ScriptDir = $PSScriptRoot

function Ensure-Directory {
    param([Parameter(Mandatory = $true)] [string] $Path)

    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Force -Path $Path | Out-Null
    }
}

if (-not (Test-Path -LiteralPath $StageDir -PathType Container)) {
    throw "Stage directory not found: $StageDir"
}

$stageRoot = (Resolve-Path -LiteralPath $StageDir).Path
$outParent = Split-Path -Parent $OutFile
if (-not $outParent) {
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

$items = @(Get-ChildItem -LiteralPath $stageRoot -Force)
if ($items.Count -eq 0) {
    throw "Stage directory is empty: $stageRoot"
}

$docPath = Join-Path $stageRoot "PATCH_INFO.txt"
if (-not (Test-Path -LiteralPath $docPath -PathType Leaf)) {
    throw "Stage directory must contain root-level PATCH_INFO.txt"
}

$tempId = [guid]::NewGuid().ToString("N")
$tempOut = Join-Path $resolvedOutParent ".$outLeaf.$tempId.partial.zip"
$tempSha = "$tempOut.sha256"

try {
    Compress-Archive -LiteralPath $items.FullName -DestinationPath $tempOut -Force

    if (-not $SkipValidation) {
        $validator = Join-Path $ScriptDir "Test-ReleasePackage.ps1"
        $validatorParams = @{
            PackagePath  = $tempOut
            PackageMode  = "Overlay"
            AllowedRoots = $AllowedRoots
        }
        $global:LASTEXITCODE = 0
        & $validator @validatorParams
        if ($LASTEXITCODE -ne 0) {
            throw "Release package validation failed; no final package was published: $finalOut"
        }
    }

    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [System.IO.File]::OpenRead($tempOut)
        try { $hash = [BitConverter]::ToString($sha256.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
        finally { $stream.Dispose() }
    }
    finally { $sha256.Dispose() }
    [System.IO.File]::WriteAllText($tempSha, "$hash  $outLeaf`n")

    if (Test-Path -LiteralPath $finalOut) { Remove-Item -LiteralPath $finalOut -Force }
    if (Test-Path -LiteralPath $finalSha) { Remove-Item -LiteralPath $finalSha -Force }

    Move-Item -LiteralPath $tempOut -Destination $finalOut
    Move-Item -LiteralPath $tempSha -Destination $finalSha
}
finally {
    if (Test-Path -LiteralPath $tempOut) { Remove-Item -LiteralPath $tempOut -Force }
    if (Test-Path -LiteralPath $tempSha) { Remove-Item -LiteralPath $tempSha -Force }
}

Write-Host "Release package written: $finalOut"
Write-Host "SHA256 written: $finalSha"
