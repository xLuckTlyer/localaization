Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$tool = Join-Path (Split-Path -Parent $PSScriptRoot) 'tools/Invoke-Paratranz.ps1'
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("localization_paratranz_tests_" + [guid]::NewGuid().ToString('N'))
$inputFile = Join-Path $testRoot 'sample.json'
$stringsOutRoot = Join-Path $testRoot 'strings'
$global:ParaTranzTestDeleteRequestCount = 0

function Assert-True {
    param([bool] $Condition, [string] $Message)
    if (-not $Condition) { throw $Message }
}

function Invoke-RestMethod {
    param([string] $Uri, [string] $Method, [hashtable] $Headers, [hashtable] $Form)

    if ($Uri -match '/projects/920001/files$') {
        return @(
            [pscustomobject] @{ id = 777; name = 'probe/delete-me.json' },
            [pscustomobject] @{ id = 778; name = 'keep.json' }
        )
    }
    if ($Uri -match '/projects/920001/files/777$' -and $Method -eq 'DELETE') {
        $global:ParaTranzTestDeleteRequestCount += 1
        return [pscustomobject] @{ message = 'File deleted' }
    }
    if ($Uri -match '/projects/920001/files/778/translation$' -and $Method -eq 'POST') {
        return [pscustomobject] @{ message = 'Translation updated'; force = $Form.force }
    }

    if ($Uri -match '/projects/930001/terms\?') {
        return [pscustomobject] @{
            results  = @(
                [pscustomobject] @{ id = 501; term = 'Archives'; translation = '档案室'; pos = 'noun'; variants = @(); note = '§1'; caseSensitive = $true },
                [pscustomobject] @{ id = 502; term = 'SampleUnity2019'; translation = '示例庄园'; pos = 'noun'; variants = @('Sample Manor'); note = '§1.2'; caseSensitive = $true }
            )
            page     = 1
            pageSize = 10
            rowCount = 2
            pageCount = 1
        }
    }

    if ($Uri -notmatch '/projects/(\d+)/strings') {
        throw "Unexpected offline test request: $Uri"
    }
    $projectId = [int] $Matches[1]
    $page = if ($Uri -match '[?&]page=(\d+)') { [int] $Matches[1] } else { 1 }

    if ($projectId -eq 910006) {
        if ($page -eq 1) { return @([pscustomobject] @{ id = 1 }, [pscustomobject] @{ id = 2 }) }
        if ($page -eq 2) { return @([pscustomobject] @{ id = 3 }) }
        return @()
    }

    $results = switch ($projectId) {
        910001 {
            switch ($page) {
                1 { @([pscustomobject] @{ id = 1 }, [pscustomobject] @{ id = 2 }) }
                2 { @([pscustomobject] @{ id = 3 }, [pscustomobject] @{ id = 4 }) }
                3 { @([pscustomobject] @{ id = 5 }) }
                default { @() }
            }
        }
        910002 {
            if ($page -eq 1) { @([pscustomobject] @{ id = 1 }, [pscustomobject] @{ id = 2 }) }
            elseif ($page -eq 2) { @([pscustomobject] @{ id = 3 }) }
            else { @() }
        }
        910003 {
            if ($page -eq 1) { @([pscustomobject] @{ id = 1 }, [pscustomobject] @{ id = 2 }) }
            elseif ($page -eq 2) { @([pscustomobject] @{ id = 3 }) }
            else { @() }
        }
        910004 { @() }
        910005 {
            if ($page -eq 1) { @([pscustomobject] @{ id = 1 }, [pscustomobject] @{ id = 2 }) } else { @() }
        }
        default { throw "Unexpected offline fixture project: $projectId" }
    }

    $response = [ordered] @{ results = @($results); page = $page; pageSize = 2 }
    if ($projectId -eq 910001) { $response.rowCount = 5; $response.pageCount = 3 }
    if ($projectId -eq 910002) { $response.pageCount = 2 }
    if ($projectId -eq 910004) { $response.rowCount = 0; $response.pageCount = 0 }
    if ($projectId -eq 910005) { $response.rowCount = 4 }
    return [pscustomobject] $response
}

function Invoke-StringsFixture {
    param([int] $ProjectId, [int] $PageSize = 2)

    $outDir = Join-Path $stringsOutRoot ([string] $ProjectId)
    return & $tool -Action StringsAll -ProjectId $ProjectId -PageSize $PageSize -OutDir $outDir -BaseUrl 'https://example.invalid/api'
}

New-Item -ItemType Directory -Force -Path $testRoot | Out-Null
Set-Content -LiteralPath $inputFile -Value '{"key":"value"}' -Encoding UTF8

$previousToken = [Environment]::GetEnvironmentVariable('PARATRANZ_TOKEN', 'Process')
try {
    [Environment]::SetEnvironmentVariable('PARATRANZ_TOKEN', 'offline-test-token', 'Process')

    $rowCountResult = Invoke-StringsFixture -ProjectId 910001 -PageSize 1000
    Assert-True ($rowCountResult.pages -eq 3) 'StringsAll should honor pageCount when the server page size is lower than requested.'
    Assert-True ($rowCountResult.strings -eq 5) 'StringsAll should honor rowCount and aggregate every item.'
    Assert-True ($rowCountResult.expectedStrings -eq 5) 'StringsAll should report the API rowCount.'
    $savedStrings = Get-Content -LiteralPath $rowCountResult.allFile -Raw -Encoding UTF8 | ConvertFrom-Json
    Assert-True ($savedStrings.Count -eq 5) "StringsAll should serialize a generic list as a JSON array; got $($savedStrings.Count) items."

    $pageCountResult = Invoke-StringsFixture -ProjectId 910002
    Assert-True ($pageCountResult.pages -eq 2) 'StringsAll should continue when pageCount exists without a total item count.'
    Assert-True ($pageCountResult.strings -eq 3) 'pageCount-only pagination should aggregate every item.'

    $metadataFreeResult = Invoke-StringsFixture -ProjectId 910003
    Assert-True ($metadataFreeResult.pages -eq 2) 'StringsAll should use response pageSize when total metadata is absent.'
    Assert-True ($metadataFreeResult.strings -eq 3) 'Metadata-free pagination should continue until a short page.'

    $arrayResult = Invoke-StringsFixture -ProjectId 910006
    Assert-True ($arrayResult.pages -eq 2) 'A raw array response Count property must not be mistaken for API total metadata.'
    Assert-True ($arrayResult.strings -eq 3) 'Raw array pagination should continue until a short page.'

    $emptyResult = Invoke-StringsFixture -ProjectId 910004
    Assert-True ($emptyResult.strings -eq 0) 'StringsAll should support an empty project.'
    Assert-True ((Get-Content -LiteralPath $emptyResult.allFile -Raw -Encoding UTF8).Trim() -eq '[]') 'An empty StringsAll result must serialize as an empty JSON array.'

    $incompleteGuardTriggered = $false
    try {
        Invoke-StringsFixture -ProjectId 910005 | Out-Null
    }
    catch {
        $incompleteGuardTriggered = $_.Exception.Message -match 'incomplete'
    }
    Assert-True $incompleteGuardTriggered 'StringsAll must reject output that stops before the reported rowCount.'

    $explicitOutDirGuardTriggered = $false
    try {
        & $tool -Action StringsAll -ProjectId 999999 -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $explicitOutDirGuardTriggered = $_.Exception.Message -match 'explicit -OutDir'
    }
    Assert-True $explicitOutDirGuardTriggered 'StringsAll must require an explicit output directory.'

    $uploadDryRun = & $tool -Action UploadFile -ProjectId 999999 -FilePath $inputFile -RemotePath 'tests' -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($uploadDryRun.action -eq 'UploadFile') 'UploadFile dry-run should return its action.'
    Assert-True ($uploadDryRun.method -eq 'POST') 'UploadFile dry-run should report POST.'
    Assert-True ($uploadDryRun.remoteDirectory -eq 'tests') 'UploadFile should treat RemotePath as a directory.'
    Assert-True ($uploadDryRun.effectiveRemotePath -eq 'tests/sample.json') 'UploadFile should report the effective remote path including the local basename.'
    Assert-True ($uploadDryRun.existingPathBehavior -match 'does not append') 'UploadFile dry-run should report verified existing-path behavior.'
    Assert-True ($uploadDryRun.note -match 'no request sent') 'UploadFile dry-run must state that no request was sent.'
    Assert-True ($uploadDryRun.runtimeRequirement -match 'PowerShell 7') 'UploadFile dry-run should report the real runtime requirement.'

    $fullRemotePathGuardTriggered = $false
    try {
        & $tool -Action UploadFile -ProjectId 999999 -FilePath $inputFile -RemotePath 'tests/sample.json' -DryRun -Force -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $fullRemotePathGuardTriggered = $_.Exception.Message -match 'directory, not a full file path'
    }
    Assert-True $fullRemotePathGuardTriggered 'UploadFile must reject a RemotePath that repeats the local basename.'

    $deleteDryRun = & $tool -Action DeleteFile -ProjectId 920001 -FileId 777 -ExpectedRemotePath 'probe/delete-me.json' -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($deleteDryRun.action -eq 'DeleteFile') 'DeleteFile dry-run should return its action.'
    Assert-True ($deleteDryRun.method -eq 'DELETE') 'DeleteFile dry-run should report DELETE.'
    Assert-True ($deleteDryRun.fileId -eq 777) 'DeleteFile dry-run should preserve the file ID.'
    Assert-True ($deleteDryRun.expectedRemotePath -eq 'probe/delete-me.json') 'DeleteFile dry-run should preserve the expected path.'
    Assert-True ($global:ParaTranzTestDeleteRequestCount -eq 0) 'DeleteFile dry-run must not send a delete request.'

    $deletePathGuardTriggered = $false
    try {
        & $tool -Action DeleteFile -ProjectId 920001 -FileId 777 -ExpectedRemotePath 'probe/wrong.json' -Force -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $deletePathGuardTriggered = $_.Exception.Message -match 'path mismatch'
    }
    Assert-True $deletePathGuardTriggered 'DeleteFile must stop when the current path differs from ExpectedRemotePath.'
    Assert-True ($global:ParaTranzTestDeleteRequestCount -eq 0) 'DeleteFile path mismatch must stop before DELETE.'

    $deleteResult = & $tool -Action DeleteFile -ProjectId 920001 -FileId 777 -ExpectedRemotePath 'probe/delete-me.json' -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($deleteResult.message -eq 'File deleted') 'DeleteFile should return the API response.'
    Assert-True ($global:ParaTranzTestDeleteRequestCount -eq 1) 'DeleteFile should send exactly one DELETE after preflight succeeds.'

    $updateTransDryRun = & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($updateTransDryRun.action -eq 'UpdateFileTranslation') 'UpdateFileTranslation dry-run should return its action.'
    Assert-True ($updateTransDryRun.method -eq 'POST') 'UpdateFileTranslation dry-run should report POST.'
    Assert-True ($updateTransDryRun.uri -match '/projects/920001/files/778/translation$') 'UpdateFileTranslation dry-run should target the file translation endpoint.'
    Assert-True ($updateTransDryRun.forceOverwrite -eq $false -and $updateTransDryRun.formForce -eq 'false') 'UpdateFileTranslation should default forceOverwrite to false.'
    Assert-True ($updateTransDryRun.note -match 'no request sent') 'UpdateFileTranslation dry-run must state that no request was sent.'

    $updateTransForceOverwriteDryRun = & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -ForceOverwrite -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($updateTransForceOverwriteDryRun.forceOverwrite -eq $true -and $updateTransForceOverwriteDryRun.formForce -eq 'true') 'UpdateFileTranslation -ForceOverwrite should set formForce to true.'

    $updateTransExtGuard = $false
    $nonJsonFixture = Join-Path $testRoot 'not_json.txt'
    Set-Content -LiteralPath $nonJsonFixture -Value 'plain text' -Encoding UTF8
    try {
        & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $nonJsonFixture -DryRun -Force -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $updateTransExtGuard = $_.Exception.Message -match 'expects a .json file'
    }
    Assert-True $updateTransExtGuard 'UpdateFileTranslation must reject non-JSON files.'

    if ($PSVersionTable.PSVersion.Major -ge 6) {
        $updateTransPathGuard = $false
        try {
            & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'wrong.json' -FilePath $inputFile -Force -BaseUrl 'https://example.invalid/api' | Out-Null
        }
        catch {
            $updateTransPathGuard = $_.Exception.Message -match 'path mismatch'
        }
        Assert-True $updateTransPathGuard 'UpdateFileTranslation must stop when ExpectedRemotePath mismatches.'

        $updateTransResult = & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -Force -BaseUrl 'https://example.invalid/api'
        Assert-True ($updateTransResult.message -eq 'Translation updated' -and $updateTransResult.force -eq 'false') 'UpdateFileTranslation should post form force=false after preflight passes.'
    }

    $updateDryRun = & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Translation '测试' -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($updateDryRun.action -eq 'UpdateString') 'UpdateString dry-run should return its action.'
    Assert-True ($updateDryRun.method -eq 'PUT') 'UpdateString dry-run should report PUT.'
    Assert-True ($updateDryRun.body.translation -eq '测试') 'UpdateString dry-run should preserve the translation payload.'

    $stageDryRun = & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Stage 2 -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($stageDryRun.body.stage -eq 2) 'UpdateString dry-run should emit the official stage field.'
    Assert-True (-not ($stageDryRun.body.ContainsKey('status'))) 'UpdateString dry-run must not emit the retired status field.'

    $statusGuardTriggered = $false
    try {
        & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Status '2' -DryRun -Force -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $statusGuardTriggered = $_.Exception.Message -match 'Status is retired'
    }
    Assert-True $statusGuardTriggered 'UpdateString must fail closed when callers use the retired Status parameter.'

    $invalidStageGuardTriggered = $false
    try {
        & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Stage 4 -DryRun -Force -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $invalidStageGuardTriggered = $_.Exception.Message -match 'ValidateSet'
    }
    Assert-True $invalidStageGuardTriggered 'UpdateString must reject stage values outside the reviewed ParaTranz enum.'

    $forceGuardTriggered = $false
    try {
        & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Translation '测试' -DryRun -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $forceGuardTriggered = $_.Exception.Message -match 'Force'
    }
    Assert-True $forceGuardTriggered 'Write-side dry-run should still require -Force.'

    $termsRead = & $tool -Action Terms -ProjectId 930001 -PageSize 10 -BaseUrl 'https://example.invalid/api'
    Assert-True ($termsRead.rowCount -eq 2) 'Terms should return the API pagination metadata.'
    Assert-True ($termsRead.results[0].term -eq 'Archives') 'Terms should return the term rows untouched.'
    Assert-True ($termsRead.results[1].variants[0] -eq 'Sample Manor') 'Terms should preserve term variants.'

    $updateProjectDryRun = & $tool -Action UpdateProject -ProjectId 930001 -PayloadFile $inputFile -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($updateProjectDryRun.action -eq 'UpdateProject') 'UpdateProject dry-run should return its action.'
    Assert-True ($updateProjectDryRun.method -eq 'PUT') 'UpdateProject dry-run should report PUT.'
    Assert-True ($updateProjectDryRun.uri -match '/projects/930001$') 'UpdateProject should target the project resource.'
    Assert-True ($updateProjectDryRun.note -match 'no request sent') 'UpdateProject dry-run must state that no request was sent.'

    $createTermDryRun = & $tool -Action CreateTerm -ProjectId 930001 -PayloadFile $inputFile -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($createTermDryRun.method -eq 'POST') 'CreateTerm dry-run should report POST.'
    Assert-True ($createTermDryRun.uri -match '/projects/930001/terms$') 'CreateTerm should target the project term collection.'

    $importTermsDryRun = & $tool -Action ImportTerms -ProjectId 930001 -FilePath $inputFile -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($importTermsDryRun.method -eq 'PUT') 'ImportTerms dry-run should report PUT.'
    Assert-True ($importTermsDryRun.uri -match '/projects/930001/terms$') 'ImportTerms should target the project term collection.'
    Assert-True ($importTermsDryRun.note -match 'inserted') 'ImportTerms dry-run should describe the API insertion count.'

    $importTermsExtensionGuard = $false
    $textFixture = Join-Path $testRoot 'sample.txt'
    Set-Content -LiteralPath $textFixture -Value 'term,translation' -Encoding UTF8
    try {
        & $tool -Action ImportTerms -ProjectId 930001 -FilePath $textFixture -Force -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $importTermsExtensionGuard = $_.Exception.Message -match 'expects a .json or .csv'
    }
    Assert-True $importTermsExtensionGuard 'ImportTerms must reject files that are neither JSON nor CSV.'

    $deleteTermDryRun = & $tool -Action DeleteTerm -ProjectId 930001 -TermId 501 -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($deleteTermDryRun.method -eq 'DELETE') 'DeleteTerm dry-run should report DELETE.'
    Assert-True ($deleteTermDryRun.termId -eq 501) 'DeleteTerm dry-run should preserve the term ID.'

    $uploadImageDryRun = & $tool -Action UploadImage -FilePath $inputFile -DryRun -Force -BaseUrl 'https://example.invalid/api'
    Assert-True ($uploadImageDryRun.uri -match '/images$') 'UploadImage should target the shared image host without a project ID.'
    Assert-True ($uploadImageDryRun.method -eq 'POST') 'UploadImage dry-run should report POST.'

    $uploadImageExtensionGuard = $false
    try {
        & $tool -Action UploadImage -FilePath $inputFile -Force -BaseUrl 'https://example.invalid/api' | Out-Null
    }
    catch {
        $uploadImageExtensionGuard = $_.Exception.Message -match 'image extensions'
    }
    Assert-True $uploadImageExtensionGuard 'UploadImage must reject non-image files before uploading.'

    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $legacyOutput = @(& powershell -NoProfile -ExecutionPolicy Bypass -File $tool -Action UploadFile -ProjectId 999999 -FilePath $inputFile -RemotePath 'tests' -Force -BaseUrl 'https://example.invalid/api' 2>&1)
    $legacyExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousErrorAction
    Assert-True ($legacyExitCode -ne 0) 'Windows PowerShell real UploadFile should stop before any request.'
    Assert-True (($legacyOutput -join "`n") -match 'PowerShell 7') 'Legacy runtime failure should instruct the user to use pwsh.'

    $previousErrorAction = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    $legacyUpdateTransOutput = @(& powershell -NoProfile -ExecutionPolicy Bypass -File $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -Force -BaseUrl 'https://example.invalid/api' 2>&1)
    $legacyUpdateTransExitCode = $LASTEXITCODE
    $ErrorActionPreference = $previousErrorAction
    Assert-True ($legacyUpdateTransExitCode -ne 0) 'Windows PowerShell real UpdateFileTranslation should stop before any request.'
    Assert-True (($legacyUpdateTransOutput -join "`n") -match 'PowerShell 7') 'Legacy UpdateFileTranslation runtime failure should instruct the user to use pwsh.'

    Write-Host 'ParaTranz offline guard tests passed; no request was sent.'
}
finally {
    [Environment]::SetEnvironmentVariable('PARATRANZ_TOKEN', $previousToken, 'Process')
    Remove-Variable -Name ParaTranzTestDeleteRequestCount -Scope Global -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
