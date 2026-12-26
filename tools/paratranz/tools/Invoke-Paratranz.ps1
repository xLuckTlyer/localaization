<#
.SYNOPSIS
Shared ParaTranz API read/write client for the localization workspace.

#>
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet(
        'Project',
        'Files',
        'Announcements',
        'StringsPage',
        'StringsAll',
        'Artifacts',
        'DownloadArtifact',
        'UploadFile',
        'UpdateFileTranslation',
        'DeleteFile',
        'UpdateString',
        'CreateProject',
        'UpdateProject',
        'UploadImage',
        'Terms',
        'CreateTerm',
        'ImportTerms',
        'DeleteTerm'
    )]
    [string] $Action,

    [int] $ProjectId,
    [int] $Page = 1,
    [int] $PageSize = 1000,
    [string] $OutDir,
    [string] $OutFile,
    [string] $FilePath,
    [string] $PayloadFile,
    [string] $RemotePath,
    [int] $FileId,
    [string] $ExpectedRemotePath,
    [int] $StringId,
    [AllowEmptyString()]
    [string] $Translation,
    [int] $TermId,
    [string] $Text,
    [string] $OrderBy,
    [ValidateSet(0, 1, 2, 3, 5)]
    [Nullable[int]] $Stage,
    [string] $Status,
    [switch] $DryRun,
    [switch] $Force,
    [switch] $ForceOverwrite,
    [string] $ConfirmHash,
    [string] $BaseUrl = 'https://paratranz.cn/api'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Read-ParaTranzEnvironmentToken {
    $token = [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Process')
    if (-not $token) { $token = [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'User') }
    if (-not $token) { $token = [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Machine') }
    return $token
}

function Get-ParaTranzToken {
    $token = Read-ParaTranzEnvironmentToken
    if (-not $token) {
        throw 'PARATRANZ_TOKEN is not set. Set it in the local environment; do not write it into repo files.'
    }
    return $token
}

function Get-AuthHeaders {
    param([string] $Token = (Get-ParaTranzToken))
    return @{ Authorization = "Bearer $Token" }
}

function Join-ApiUrl {
    param(
        [Parameter(Mandatory = $true)]
        [string] $Path
    )
    return "$($BaseUrl.TrimEnd('/'))/$($Path.TrimStart('/'))"
}

function Ensure-Directory {
    param(
        [Parameter(Mandatory = $true)]
        [string] $Path
    )
    if (-not (Test-Path -LiteralPath $Path)) {
        New-Item -ItemType Directory -Force -Path $Path | Out-Null
    }
}

function Write-JsonFile {
    param(
        [Parameter(Mandatory = $true)]
        [AllowEmptyCollection()]
        [object] $Value,
        [Parameter(Mandatory = $true)]
        [string] $Path,
        [switch] $Atomic
    )
    $parent = Split-Path -Parent $Path
    if ($parent) { Ensure-Directory -Path $parent }
    $json = if ($Value -is [array] -and $Value.Count -eq 0) {
        '[]'
    }
    else {
        ConvertTo-Json -InputObject $Value -Depth 100
    }
    if ($Atomic) {
        $resolvedPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Path)
        $tmpPath = "$resolvedPath.tmp"
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($tmpPath, $json, $utf8NoBom)
        Move-Item -LiteralPath $tmpPath -Destination $resolvedPath -Force
    }
    else {
        Set-Content -LiteralPath $Path -Value $json -Encoding UTF8
    }
}

function Get-StringsItems {
    param(
        [Parameter(Mandatory = $true)]
        [object] $Response
    )
    if ($null -eq $Response) { return @() }
    if ($Response.PSObject.Properties.Name -contains 'results') { return @($Response.results) }
    return @($Response)
}

function Get-OptionalIntegerProperty {
    param(
        [Parameter(Mandatory = $true)]
        [object] $Response,
        [Parameter(Mandatory = $true)]
        [string[]] $Names
    )
    foreach ($name in $Names) {
        if ($Response.PSObject.Properties.Name -contains $name -and $null -ne $Response.$name) {
            if ($Response.$name -is [bool]) { continue }
            $value = 0
            if ([int]::TryParse([string] $Response.$name, [System.Globalization.NumberStyles]::Integer, [System.Globalization.CultureInfo]::InvariantCulture, [ref] $value) -and $value -ge 0) {
                return $value
            }
        }
    }
    return $null
}

function Invoke-JsonGet {
    param(
        [Parameter(Mandatory = $true)]
        [string] $Path,
        [switch] $Auth,
        [switch] $OptionalAuth
    )
    $params = @{ Uri = (Join-ApiUrl -Path $Path); Method = 'GET' }
    if ($Auth) { $params.Headers = Get-AuthHeaders }
    elseif ($OptionalAuth) {
        $token = Read-ParaTranzEnvironmentToken
        if ($token) { $params.Headers = Get-AuthHeaders -Token $token }
    }
    return Invoke-RestMethod @params
}

function Get-WriteConfirmHash {
    param(
        [Parameter(Mandatory = $true)] [string] $ActionName,
        [Parameter(Mandatory = $true)] [int] $TargetProjectId,
        [string] $TargetKey = '',
        [string] $TargetFilePath = ''
    )
    $fileSha = ''
    if ($TargetFilePath) {
        $sha = [System.Security.Cryptography.SHA256]::Create()
        try {
            $stream = [System.IO.File]::OpenRead($TargetFilePath)
            try { $fileSha = -join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') }) }
            finally { $stream.Dispose() }
        }
        finally { $sha.Dispose() }
    }
    $sha2 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes("v1|$ActionName|$TargetProjectId|$TargetKey|$fileSha")
        return (-join ($sha2.ComputeHash($bytes) | ForEach-Object { $_.ToString('x2') })).Substring(0, 12)
    }
    finally { $sha2.Dispose() }
}

function Assert-WriteConfirmGuard {
    param(
        [Parameter(Mandatory = $true)] [string] $ActionName,
        [Parameter(Mandatory = $true)] [int] $TargetProjectId,
        [Parameter(Mandatory = $true)] [string] $ExpectedHash
    )
    $provided = if ($ConfirmHash) { $ConfirmHash.Trim().ToLowerInvariant() } else { '' }
    if ($provided) {
        if ($provided -cne $ExpectedHash) {
            throw "$ActionName -ConfirmHash mismatch (target or file changed since -DryRun). Re-run with -DryRun -Force and use the updated confirmHash."
        }
        return
    }
    $projectMeta = Invoke-JsonGet -Auth -Path "projects/$TargetProjectId"
    $memberCount = Get-OptionalIntegerProperty -Response $projectMeta -Names @('members')
    if ($null -eq $memberCount -or $memberCount -gt 1) {
        $desc = if ($null -eq $memberCount) { 'unknown member count' } else { "$memberCount members" }
        throw "$ActionName on collaborative project $TargetProjectId ($desc) requires -ConfirmHash from a matching -DryRun -Force run. Solo projects (members <= 1) may omit -ConfirmHash."
    }
}

if ($Action -notin @('CreateProject', 'UploadImage') -and $ProjectId -le 0) {
    throw "-ProjectId must be a positive project ID for action '$Action'."
}

switch ($Action) {
    'CreateProject' {
        if (-not $PayloadFile) { throw 'CreateProject requires -PayloadFile pointing to a JSON project payload.' }
        if (-not (Test-Path -LiteralPath $PayloadFile -PathType Leaf)) { throw "Payload file not found: $PayloadFile" }
        if (-not $Force) { throw 'CreateProject creates an online project. Re-run with -Force after confirming the payload.' }

        $rawBody = Get-Content -LiteralPath $PayloadFile -Raw -Encoding UTF8
        $uri = Join-ApiUrl -Path 'projects'

        if ($DryRun) {
            [pscustomobject]@{
                action = 'CreateProject'
                method = 'POST'
                uri = $uri
                payloadFile = (Resolve-Path -LiteralPath $PayloadFile).Path
                body = ($rawBody | ConvertFrom-Json)
                note = 'Dry run only; no request sent.'
            }
            break
        }

        Invoke-RestMethod -Method 'POST' -Headers (Get-AuthHeaders) -ContentType 'application/json; charset=utf-8' -Uri $uri -Body $rawBody
    }

    'Project' {
        $response = Invoke-JsonGet -OptionalAuth -Path "projects/$ProjectId"
        if ($OutFile) { Write-JsonFile -Value $response -Path $OutFile } else { $response }
    }

    'Files' {
        $response = Invoke-JsonGet -OptionalAuth -Path "projects/$ProjectId/files"
        if ($OutFile) { Write-JsonFile -Value $response -Path $OutFile } else { $response }
    }

    'Announcements' {
        $response = Invoke-JsonGet -OptionalAuth -Path "projects/$ProjectId/announcements?page=$Page&pageSize=$PageSize"
        if ($OutDir -and -not $OutFile) { $OutFile = Join-Path $OutDir 'announcements.json' }
        if ($OutFile) { Write-JsonFile -Value $response -Path $OutFile } else { $response }
    }

    'StringsPage' {
        $path = "projects/$ProjectId/strings?page=$Page&pageSize=$PageSize"
        if ($FileId -gt 0) { $path += "&file=$FileId" }
        $response = Invoke-JsonGet -Auth -Path $path
        if ($OutFile) { Write-JsonFile -Value $response -Path $OutFile } else { $response }
    }

    'StringsAll' {
        if (-not $OutDir) {
            throw 'StringsAll requires an explicit -OutDir so read-side exports do not write into the current directory.'
        }
        Ensure-Directory -Path $OutDir

        $allItems = New-Object System.Collections.Generic.List[object]
        $pageNumber = 1
        $expectedTotal = $null
        $expectedPages = $null

        while ($true) {
            $response = Invoke-JsonGet -Auth -Path "projects/$ProjectId/strings?page=$pageNumber&pageSize=$PageSize"
            $pageFile = Join-Path $OutDir ('strings_response_page_{0:D4}.json' -f $pageNumber)
            Write-JsonFile -Value $response -Path $pageFile

            $items = @(Get-StringsItems -Response $response)
            foreach ($item in $items) { $allItems.Add($item) }

            if ($null -eq $expectedTotal) {
                $expectedTotal = Get-OptionalIntegerProperty -Response $response -Names @('rowCount')
            }
            if ($null -eq $expectedPages) {
                $expectedPages = Get-OptionalIntegerProperty -Response $response -Names @('pageCount')
            }
            $responsePageSize = Get-OptionalIntegerProperty -Response $response -Names @('pageSize')
            $effectivePageSize = if ($null -ne $responsePageSize -and $responsePageSize -gt 0) { $responsePageSize } else { $PageSize }

            $flatPageFile = Join-Path $OutDir ('strings_page_{0:D4}.json' -f $pageNumber)
            Write-JsonFile -Value $items -Path $flatPageFile

            Write-Host "Fetched page $pageNumber; page items: $($items.Count); accumulated: $($allItems.Count); expected items: $expectedTotal; expected pages: $expectedPages"

            if ($null -ne $expectedPages -and $pageNumber -ge $expectedPages) { break }
            if ($null -ne $expectedTotal -and $allItems.Count -ge $expectedTotal) { break }
            if ($items.Count -eq 0) { break }
            if ($null -eq $expectedPages -and $null -eq $expectedTotal -and $items.Count -lt $effectivePageSize) { break }
            $pageNumber += 1
        }

        if ($null -ne $expectedTotal -and $allItems.Count -lt $expectedTotal) {
            throw "StringsAll stopped after $($allItems.Count) items, but the API reported $expectedTotal total items. Output is incomplete."
        }
        if ($null -ne $expectedPages -and $pageNumber -lt $expectedPages) {
            throw "StringsAll stopped after page $pageNumber, but the API reported $expectedPages pages. Output is incomplete."
        }

        $allPath = Join-Path $OutDir 'strings_all.json'
        $allItemsArray = [object[]] $allItems
        Write-JsonFile -Value $allItemsArray -Path $allPath

        [pscustomobject]@{
            projectId = $ProjectId
            pageSize = $PageSize
            pages = $pageNumber
            strings = $allItems.Count
            expectedPages = $expectedPages
            expectedStrings = $expectedTotal
            outDir = (Resolve-Path -LiteralPath $OutDir).Path
            allFile = (Resolve-Path -LiteralPath $allPath).Path
        }
    }

    'Artifacts' {
        $response = Invoke-JsonGet -Auth -Path "projects/$ProjectId/artifacts"
        if ($OutFile) { Write-JsonFile -Value $response -Path $OutFile } else { $response }
    }

    'DownloadArtifact' {
        if (-not $OutFile) {
            $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
            $OutFile = Join-Path (Get-Location) "paratranz_artifact_$ProjectId`_$stamp.zip"
        }
        $parent = Split-Path -Parent $OutFile
        if ($parent) { Ensure-Directory -Path $parent }
        Invoke-WebRequest -Headers (Get-AuthHeaders) -Uri (Join-ApiUrl -Path "projects/$ProjectId/artifacts/download") -OutFile $OutFile
        [pscustomobject]@{
            projectId = $ProjectId
            outFile = (Resolve-Path -LiteralPath $OutFile).Path
        }
    }

    'UploadFile' {
        if (-not $FilePath) { throw 'UploadFile requires -FilePath.' }
        if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { throw "File not found: $FilePath" }
        if (-not $Force) { throw 'UploadFile is write-side API behavior. Re-run with -Force after confirming project/file target.' }

        $uri = Join-ApiUrl -Path "projects/$ProjectId/files"
        $file = Get-Item -LiteralPath $FilePath
        $remoteDirectory = if ($RemotePath) { $RemotePath.Replace('\', '/').Trim('/') } else { '' }
        if ($remoteDirectory) {
            $remoteLeaf = ($remoteDirectory -split '/')[-1]
            if ($remoteLeaf -eq $file.Name) {
                $lastSeparator = $remoteDirectory.LastIndexOf('/')
                $suggestedDirectory = if ($lastSeparator -ge 0) { $remoteDirectory.Substring(0, $lastSeparator) } else { '<omit -RemotePath for project root>' }
                throw "RemotePath is a directory, not a full file path. Use '$suggestedDirectory' for local file '$($file.Name)'."
            }
        }
        $effectiveRemotePath = if ($remoteDirectory) { "$remoteDirectory/$($file.Name)" } else { $file.Name }

        $form = @{ file = $file }
        if ($remoteDirectory) { $form.path = $remoteDirectory }
        $expectedConfirmHash = Get-WriteConfirmHash -ActionName 'UploadFile' -TargetProjectId $ProjectId -TargetKey $effectiveRemotePath -TargetFilePath $file.FullName

        if ($DryRun) {
            [pscustomobject]@{
                action = 'UploadFile'
                method = 'POST'
                uri = $uri
                filePath = (Resolve-Path -LiteralPath $FilePath).Path
                remotePath = $remoteDirectory
                remoteDirectory = $remoteDirectory
                effectiveRemotePath = $effectiveRemotePath
                confirmHash = $expectedConfirmHash
                confirmPolicy = 'Required on collaborative projects (members > 1); optional on solo projects (members <= 1).'
                existingPathBehavior = 'Verified 2026-07-13: POST to an existing final path returns File exists; it does not append, merge, or overwrite.'
                runtimeRequirement = 'Real UploadFile execution requires PowerShell 7+ (pwsh).'
                note = 'Dry run only; no request sent.'
            }
            break
        }

        if ($PSVersionTable.PSVersion.Major -lt 6) {
            throw 'Real UploadFile execution requires PowerShell 7+ because Invoke-RestMethod -Form is unavailable in Windows PowerShell 5.1. Re-run the reviewed command with pwsh.'
        }
        Assert-WriteConfirmGuard -ActionName 'UploadFile' -TargetProjectId $ProjectId -ExpectedHash $expectedConfirmHash

        Invoke-RestMethod -Method 'POST' -Headers (Get-AuthHeaders) -Uri $uri -Form $form
    }

    'UpdateFileTranslation' {
        if (-not $FileId) { throw 'UpdateFileTranslation requires -FileId.' }
        if (-not $ExpectedRemotePath) { throw 'UpdateFileTranslation requires -ExpectedRemotePath as a safety precondition.' }
        if (-not $FilePath) { throw 'UpdateFileTranslation requires -FilePath pointing to a ParaTranz translation JSON file.' }
        if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { throw "File not found: $FilePath" }
        if (-not $Force) { throw 'UpdateFileTranslation modifies online translations for an existing file. Re-run with -Force after confirming project, file ID, remote path, and payload.' }

        $file = Get-Item -LiteralPath $FilePath
        if ($file.Extension.ToLowerInvariant() -ne '.json') {
            throw "UpdateFileTranslation expects a .json file; got '$($file.Name)'."
        }

        $expectedPath = $ExpectedRemotePath.Replace('\', '/').Trim('/')
        $uri = Join-ApiUrl -Path "projects/$ProjectId/files/$FileId/translation"
        $forceValue = if ($ForceOverwrite) { 'true' } else { 'false' }
        $expectedConfirmHash = Get-WriteConfirmHash -ActionName 'UpdateFileTranslation' -TargetProjectId $ProjectId -TargetKey "$FileId|$expectedPath|$forceValue" -TargetFilePath $file.FullName

        if ($DryRun) {
            [pscustomobject]@{
                action = 'UpdateFileTranslation'
                method = 'POST'
                uri = $uri
                projectId = $ProjectId
                fileId = $FileId
                expectedRemotePath = $expectedPath
                filePath = (Resolve-Path -LiteralPath $FilePath).Path
                size = $file.Length
                forceOverwrite = [bool] $ForceOverwrite
                formForce = $forceValue
                confirmHash = $expectedConfirmHash
                confirmPolicy = 'Required on collaborative projects (members > 1); optional on solo projects (members <= 1).'
                preflight = 'Real execution reads the current file list and requires exactly one matching file ID whose name equals ExpectedRemotePath.'
                runtimeRequirement = 'Real UpdateFileTranslation execution requires PowerShell 7+ (pwsh).'
                note = 'Dry run only; no request sent.'
            }
            break
        }

        if ($PSVersionTable.PSVersion.Major -lt 6) {
            throw 'Real UpdateFileTranslation execution requires PowerShell 7+ because Invoke-RestMethod -Form is unavailable in Windows PowerShell 5.1. Re-run the reviewed command with pwsh.'
        }
        Assert-WriteConfirmGuard -ActionName 'UpdateFileTranslation' -TargetProjectId $ProjectId -ExpectedHash $expectedConfirmHash

        $filesResponse = Invoke-JsonGet -Auth -Path "projects/$ProjectId/files"
        $files = @(Get-StringsItems -Response $filesResponse)
        $matches = @($files | Where-Object {
            $_.PSObject.Properties.Name -contains 'id' -and [int64] $_.id -eq $FileId
        })
        if ($matches.Count -ne 1) {
            throw "UpdateFileTranslation preflight expected exactly one file with ID $FileId in project $ProjectId, but found $($matches.Count). No translation update request was sent."
        }

        $actualPath = if ($matches[0].PSObject.Properties.Name -contains 'name') { [string] $matches[0].name } else { '' }
        $actualPath = $actualPath.Replace('\', '/').Trim('/')
        if ($actualPath -cne $expectedPath) {
            throw "UpdateFileTranslation preflight path mismatch for file ID $FileId. Expected '$expectedPath', found '$actualPath'. No translation update request was sent."
        }

        $form = @{
            file = $file
            force = $forceValue
        }
        Invoke-RestMethod -Method 'POST' -Headers (Get-AuthHeaders) -Uri $uri -Form $form
    }

    'DeleteFile' {
        if (-not $FileId) { throw 'DeleteFile requires -FileId.' }
        if (-not $ExpectedRemotePath) { throw 'DeleteFile requires -ExpectedRemotePath as a safety precondition.' }
        if (-not $Force) { throw 'DeleteFile removes an online file and its strings. Re-run with -Force after confirming project, file ID, and remote path.' }

        $expectedPath = $ExpectedRemotePath.Replace('\', '/').Trim('/')
        $uri = Join-ApiUrl -Path "projects/$ProjectId/files/$FileId"
        $expectedConfirmHash = Get-WriteConfirmHash -ActionName 'DeleteFile' -TargetProjectId $ProjectId -TargetKey "$FileId|$expectedPath"

        if ($DryRun) {
            [pscustomobject]@{
                action = 'DeleteFile'
                method = 'DELETE'
                uri = $uri
                projectId = $ProjectId
                fileId = $FileId
                expectedRemotePath = $expectedPath
                confirmHash = $expectedConfirmHash
                confirmPolicy = 'Required on collaborative projects (members > 1); optional on solo projects (members <= 1).'
                preflight = 'Real execution reads the current file list and requires exactly one matching file ID whose name equals ExpectedRemotePath.'
                note = 'Dry run only; no request sent.'
            }
            break
        }
        Assert-WriteConfirmGuard -ActionName 'DeleteFile' -TargetProjectId $ProjectId -ExpectedHash $expectedConfirmHash

        $filesResponse = Invoke-JsonGet -Auth -Path "projects/$ProjectId/files"
        $files = @(Get-StringsItems -Response $filesResponse)
        $matches = @($files | Where-Object {
            $_.PSObject.Properties.Name -contains 'id' -and [int64] $_.id -eq $FileId
        })
        if ($matches.Count -ne 1) {
            throw "DeleteFile preflight expected exactly one file with ID $FileId in project $ProjectId, but found $($matches.Count). No delete request was sent."
        }

        $actualPath = if ($matches[0].PSObject.Properties.Name -contains 'name') { [string] $matches[0].name } else { '' }
        $actualPath = $actualPath.Replace('\', '/').Trim('/')
        if ($actualPath -cne $expectedPath) {
            throw "DeleteFile preflight path mismatch for file ID $FileId. Expected '$expectedPath', found '$actualPath'. No delete request was sent."
        }

        Invoke-RestMethod -Method 'DELETE' -Headers (Get-AuthHeaders) -Uri $uri
    }

    'UpdateString' {
        if (-not $StringId) { throw 'UpdateString requires -StringId.' }
        if ($PSBoundParameters.ContainsKey('Status')) {
            throw 'UpdateString -Status is retired because ParaTranz OpenAPI uses the stage field. Use -Stage with an explicit numeric stage.'
        }
        # PowerShell binds omitted [string] parameters to "" rather than $null; check
        # $PSBoundParameters so stage-only updates never inject "translation": "" and wipe online text.
        $hasTranslation = $PSBoundParameters.ContainsKey('Translation')
        $hasStage = $PSBoundParameters.ContainsKey('Stage') -and $null -ne $Stage
        if (-not $hasTranslation -and -not $hasStage) { throw 'UpdateString requires -Translation and/or -Stage.' }
        if (-not $Force) { throw 'UpdateString modifies online translation data. Re-run with -Force after confirming target string.' }

        $body = @{}
        if ($hasTranslation) { $body.translation = $Translation }
        if ($hasStage) { $body.stage = [int] $Stage }

        $uri = Join-ApiUrl -Path "projects/$ProjectId/strings/$StringId"

        if ($DryRun) {
            [pscustomobject]@{
                action = 'UpdateString'
                method = 'PUT'
                uri = $uri
                body = $body
                note = 'Dry run only; no request sent.'
            }
            break
        }

        Invoke-RestMethod -Method 'PUT' -Headers (Get-AuthHeaders) -ContentType 'application/json; charset=utf-8' -Uri $uri -Body ($body | ConvertTo-Json -Depth 20)
    }

    'UpdateProject' {
        if (-not $PayloadFile) { throw 'UpdateProject requires -PayloadFile pointing to a JSON patch of the project fields to change.' }
        if (-not (Test-Path -LiteralPath $PayloadFile -PathType Leaf)) { throw "Payload file not found: $PayloadFile" }
        if (-not $Force) { throw 'UpdateProject changes online project settings. Re-run with -Force after confirming the payload.' }

        $rawBody = Get-Content -LiteralPath $PayloadFile -Raw -Encoding UTF8
        $uri = Join-ApiUrl -Path "projects/$ProjectId"

        if ($DryRun) {
            [pscustomobject]@{
                action = 'UpdateProject'
                method = 'PUT'
                uri = $uri
                projectId = $ProjectId
                payloadFile = (Resolve-Path -LiteralPath $PayloadFile).Path
                body = ($rawBody | ConvertFrom-Json)
                note = 'Dry run only; no request sent.'
            }
            break
        }

        Invoke-RestMethod -Method 'PUT' -Headers (Get-AuthHeaders) -ContentType 'application/json; charset=utf-8' -Uri $uri -Body $rawBody
    }

    'UploadImage' {
        if (-not $FilePath) { throw 'UploadImage requires -FilePath.' }
        if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { throw "File not found: $FilePath" }
        if (-not $Force) { throw 'UploadImage sends a file to the ParaTranz image host. Re-run with -Force after confirming the file.' }

        $uri = Join-ApiUrl -Path 'images'
        $file = Get-Item -LiteralPath $FilePath

        if ($DryRun) {
            [pscustomobject]@{
                action = 'UploadImage'
                method = 'POST'
                uri = $uri
                filePath = (Resolve-Path -LiteralPath $FilePath).Path
                size = $file.Length
                runtimeRequirement = 'Real UploadImage execution requires PowerShell 7+ (pwsh).'
                note = 'Dry run only; no request sent.'
            }
            break
        }

        # Verified 2026-10-13: POST /projects/{id}/files accepts a generic multipart part, but
        # POST /images rejects 'application/octet-stream' with 'Only supports image upload'.
        # The part must carry a real image content type, so the multipart body is built explicitly.
        # The extension guard runs before the runtime check so PS 5.1 rejects non-images identically.
        $mediaTypes = @{
            '.jpg'  = 'image/jpeg'
            '.jpeg' = 'image/jpeg'
            '.png'  = 'image/png'
            '.gif'  = 'image/gif'
            '.webp' = 'image/webp'
            '.bmp'  = 'image/bmp'
        }
        $extension = $file.Extension.ToLowerInvariant()
        if (-not $mediaTypes.ContainsKey($extension)) {
            throw "UploadImage only supports image extensions $($mediaTypes.Keys -join ', '); got '$($file.Name)'. The ParaTranz image host answers 'Only supports image upload' for everything else."
        }

        if ($PSVersionTable.PSVersion.Major -lt 6) {
            throw 'Real UploadImage execution requires PowerShell 7+ (pwsh).'
        }

        $client = [System.Net.Http.HttpClient]::new()
        try {
            $client.DefaultRequestHeaders.Authorization =
                [System.Net.Http.Headers.AuthenticationHeaderValue]::new('Bearer', (Get-ParaTranzToken))
            $multipart = [System.Net.Http.MultipartFormDataContent]::new()
            $bytes = [System.IO.File]::ReadAllBytes($file.FullName)
            $part = [System.Net.Http.ByteArrayContent]::new($bytes)
            $part.Headers.ContentType = [System.Net.Http.Headers.MediaTypeHeaderValue]::Parse($mediaTypes[$extension])
            $multipart.Add($part, 'file', $file.Name)

            $response = $client.PostAsync($uri, $multipart).GetAwaiter().GetResult()
            $body = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
            if (-not $response.IsSuccessStatusCode) {
                throw "UploadImage failed with HTTP $([int] $response.StatusCode): $body"
            }
            $body | ConvertFrom-Json
        }
        finally {
            if ($multipart) { $multipart.Dispose() }
            $client.Dispose()
        }
    }

    'Terms' {
        $path = "projects/$ProjectId/terms?page=$Page&pageSize=$PageSize"
        if ($Text) { $path += "&text=$([uri]::EscapeDataString($Text))" }
        if ($OrderBy) { $path += "&orderBy=$([uri]::EscapeDataString($OrderBy))" }
        $response = Invoke-JsonGet -Auth -Path $path
        if ($OutFile) { Write-JsonFile -Value $response -Path $OutFile } else { $response }
    }

    'CreateTerm' {
        if (-not $PayloadFile) { throw 'CreateTerm requires -PayloadFile pointing to a JSON term payload.' }
        if (-not (Test-Path -LiteralPath $PayloadFile -PathType Leaf)) { throw "Payload file not found: $PayloadFile" }
        if (-not $Force) { throw 'CreateTerm creates an online term. Re-run with -Force after confirming the payload.' }

        $rawBody = Get-Content -LiteralPath $PayloadFile -Raw -Encoding UTF8
        $uri = Join-ApiUrl -Path "projects/$ProjectId/terms"

        if ($DryRun) {
            [pscustomobject]@{
                action = 'CreateTerm'
                method = 'POST'
                uri = $uri
                projectId = $ProjectId
                payloadFile = (Resolve-Path -LiteralPath $PayloadFile).Path
                body = ($rawBody | ConvertFrom-Json)
                note = 'Dry run only; no request sent.'
            }
            break
        }

        Invoke-RestMethod -Method 'POST' -Headers (Get-AuthHeaders) -ContentType 'application/json; charset=utf-8' -Uri $uri -Body $rawBody
    }

    'ImportTerms' {
        if (-not $FilePath) { throw 'ImportTerms requires -FilePath pointing to a JSON or CSV term file.' }
        if (-not (Test-Path -LiteralPath $FilePath -PathType Leaf)) { throw "File not found: $FilePath" }
        if (-not $Force) { throw 'ImportTerms writes online terms. Re-run with -Force after confirming the file and target project.' }

        $uri = Join-ApiUrl -Path "projects/$ProjectId/terms"
        $file = Get-Item -LiteralPath $FilePath
        $extension = $file.Extension.ToLowerInvariant()
        if ($extension -notin @('.json', '.csv')) {
            throw "ImportTerms expects a .json or .csv term file; got '$($file.Name)'. Verification note: the ParaTranz web UI also posts other extensions as text/csv."
        }
        $expectedConfirmHash = Get-WriteConfirmHash -ActionName 'ImportTerms' -TargetProjectId $ProjectId -TargetKey "terms|$extension" -TargetFilePath $file.FullName

        if ($DryRun) {
            [pscustomobject]@{
                action = 'ImportTerms'
                method = 'PUT'
                uri = $uri
                projectId = $ProjectId
                filePath = (Resolve-Path -LiteralPath $FilePath).Path
                size = $file.Length
                confirmHash = $expectedConfirmHash
                confirmPolicy = 'Required on collaborative projects (members > 1); optional on solo projects (members <= 1).'
                note = 'Dry run only; no request sent. The API returns the number of inserted terms.'
            }
            break
        }

        if ($PSVersionTable.PSVersion.Major -lt 6) {
            throw 'Real ImportTerms execution requires PowerShell 7+ because Invoke-RestMethod -Form is unavailable in Windows PowerShell 5.1. Re-run the reviewed command with pwsh.'
        }
        Assert-WriteConfirmGuard -ActionName 'ImportTerms' -TargetProjectId $ProjectId -ExpectedHash $expectedConfirmHash

        Invoke-RestMethod -Method 'PUT' -Headers (Get-AuthHeaders) -Uri $uri -Form @{ file = $file }
    }

    'DeleteTerm' {
        if (-not $TermId) { throw 'DeleteTerm requires -TermId.' }
        if (-not $Force) { throw 'DeleteTerm removes an online term. Re-run with -Force after confirming project and term ID.' }

        $uri = Join-ApiUrl -Path "projects/$ProjectId/terms/$TermId"
        $expectedConfirmHash = Get-WriteConfirmHash -ActionName 'DeleteTerm' -TargetProjectId $ProjectId -TargetKey "term|$TermId"

        if ($DryRun) {
            [pscustomobject]@{
                action = 'DeleteTerm'
                method = 'DELETE'
                uri = $uri
                projectId = $ProjectId
                termId = $TermId
                confirmHash = $expectedConfirmHash
                confirmPolicy = 'Required on collaborative projects (members > 1); optional on solo projects (members <= 1).'
                note = 'Dry run only; no request sent.'
            }
            break
        }
        Assert-WriteConfirmGuard -ActionName 'DeleteTerm' -TargetProjectId $ProjectId -ExpectedHash $expectedConfirmHash

        Invoke-RestMethod -Method 'DELETE' -Headers (Get-AuthHeaders) -Uri $uri
    }
}
