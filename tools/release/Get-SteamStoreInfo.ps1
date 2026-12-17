param(
    [Parameter(Mandatory = $true)]
    [int] $AppId,

    [string] $Language = "schinese",

    [string] $OutDir,

    [string] $BaseUrl = "https://store.steampowered.com"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ([string]::IsNullOrWhiteSpace($OutDir)) {
    $OutDir = Join-Path (Get-Location) "steam_store_$AppId"
}

function Ensure-Directory {
    param([Parameter(Mandatory = $true)] [string] $Path)

    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Force -Path $Path | Out-Null
    }
}

function ConvertTo-PlainText {
    param([AllowNull()] [string] $Value)

    if ([string]::IsNullOrWhiteSpace($Value)) {
        return ""
    }

    $text = $Value -replace "<br\s*/?>", "`n"
    $text = $text -replace "<[^>]+>", ""
    $text = [System.Net.WebUtility]::HtmlDecode($text)
    $text = $text -replace "\r\n", "`n"
    $text = $text -replace "\n{3,}", "`n`n"
    return $text.Trim()
}

function Join-Values {
    param([AllowNull()] $Value)

    if ($null -eq $Value) {
        return ""
    }

    if ($Value -is [array]) {
        return ($Value | ForEach-Object { [string]$_ }) -join ", "
    }

    return [string]$Value
}

Ensure-Directory -Path $OutDir

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$storePage = "$($BaseUrl.TrimEnd('/'))/app/$AppId/"
$apiUrl = "$($BaseUrl.TrimEnd('/'))/api/appdetails?appids=$AppId&l=$Language"

Write-Host "Fetching Steam store metadata:"
Write-Host $apiUrl

$response = Invoke-RestMethod -Uri $apiUrl -Method Get
$appNode = $response.$AppId
if ($null -eq $appNode -or -not $appNode.success) {
    throw "Steam appdetails did not return a successful result for AppID $AppId."
}

$data = $appNode.data
$rawPath = Join-Path $OutDir "steam_app_$AppId`_$Language`_$stamp.json"
$summaryPath = Join-Path $OutDir "steam_app_$AppId`_$Language`_$stamp.txt"

$response | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $rawPath -Encoding UTF8

$genres = @()
if ($data.PSObject.Properties.Name -contains "genres") {
    $genres = @($data.genres | ForEach-Object { $_.description })
}

$categories = @()
if ($data.PSObject.Properties.Name -contains "categories") {
    $categories = @($data.categories | ForEach-Object { $_.description })
}

$releaseDate = ""
if ($data.PSObject.Properties.Name -contains "release_date" -and $null -ne $data.release_date) {
    $releaseDate = [string]$data.release_date.date
}

$supportedLanguages = ""
if ($data.PSObject.Properties.Name -contains "supported_languages") {
    $supportedLanguages = ConvertTo-PlainText $data.supported_languages
}

$shortDescription = ""
if ($data.PSObject.Properties.Name -contains "short_description") {
    $shortDescription = ConvertTo-PlainText $data.short_description
}

$summary = @"
Steam store metadata snapshot

Fetched at: $(Get-Date -Format "yyyy-MM-dd HH:mm:ss K")
Language: $Language
Store page: $storePage
API URL: $apiUrl

Title: $($data.name)
Steam AppID: $AppId
Type: $($data.type)
Developer: $(Join-Values $data.developers)
Publisher: $(Join-Values $data.publishers)
Release date: $releaseDate
Genres: $(Join-Values $genres)
Categories: $(Join-Values $categories)
Supported languages:
$supportedLanguages

Short description:
$shortDescription

Use in PATCH_INFO.txt:
- Prefer a short original summary written by the localization team.
- If this metadata is used, cite the Store page and the fetched date above.
- Do not paste long store copy into a patch package document.

Raw JSON:
$rawPath
"@

$summary | Set-Content -LiteralPath $summaryPath -Encoding UTF8

Write-Host "Raw JSON: $rawPath"
Write-Host "Summary: $summaryPath"
