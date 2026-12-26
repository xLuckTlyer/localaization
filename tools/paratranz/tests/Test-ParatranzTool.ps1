param(
    [switch] $LegacyGuardsOnly,
    [ValidateSet('UploadFile', 'UpdateFileTranslation')]
    [string] $LegacyAction
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$tool = Join-Path (Split-Path -Parent $PSScriptRoot) 'tools/Invoke-Paratranz.ps1'
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("localization_paratranz_tests_" + [guid]::NewGuid().ToString('N'))
$inputFile = Join-Path $testRoot 'sample.json'
$stringsOutRoot = Join-Path $testRoot 'strings'
$global:ParaTranzTestDeleteRequestCount = 0

$assertions = @{ passed = 0 }
function Assert-True {
    param([bool] $Condition, [string] $Message)
    if (-not $Condition) { throw $Message }
    $assertions.passed++
}

# Shadow the environment lookup in the invoked script, including user and machine scopes.
function Read-OfflineToken { return $fixtureAuth }
Set-Alias -Name Read-ParaTranzEnvironmentToken -Value Read-OfflineToken

function Invoke-WebRequest { throw 'Unexpected offline web request.' }

function Invoke-RestMethod {
    param([string] $Uri, [string] $Method, [hashtable] $Headers, [hashtable] $Form)

    if ($Uri -ceq 'offline://example.invalid/api/projects/940002') {
        Assert-True ($Method -ceq 'GET') 'Project metadata read must use GET.'
        if ($PSBoundParameters.ContainsKey('Headers')) {
            Assert-True ($Headers.Authorization -ceq 'Bearer offline-test-auth') 'Authenticated Project read must send the configured bearer token.'
            return [pscustomobject] @{ id = 940002; name = 'Private Project'; privacy = 2 }
        }
        return [pscustomobject] @{ id = 940002; name = 'Public Project'; privacy = 0 }
    }
    if ($Uri -ceq 'offline://example.invalid/api/projects/940002/files') {
        Assert-True ($Method -ceq 'GET') 'Project files read must use GET.'
        if ($PSBoundParameters.ContainsKey('Headers')) {
            Assert-True ($Headers.Authorization -ceq 'Bearer offline-test-auth') 'Authenticated Files read must send the configured bearer token.'
            return @([pscustomobject] @{ id = 901; name = 'private/strings.json'; visibility = 'private' })
        }
        return @([pscustomobject] @{ id = 900; name = 'public/strings.json'; visibility = 'public' })
    }

    if ($Uri -ceq 'offline://example.invalid/api/projects/940001/announcements?page=2&pageSize=7') {
        Assert-True ($Method -ceq 'GET') 'Public announcements must use GET.'
        Assert-True (-not $PSBoundParameters.ContainsKey('Headers')) 'A public announcement read must omit credentials.'
        return [pscustomobject] @{
            results = @([pscustomobject] @{ id = 81; internal = $false })
            page = 2; pageSize = 7; rowCount = 8; pageCount = 2
        }
    }
    if ($Uri -ceq 'offline://example.invalid/api/projects/940001/announcements?page=1&pageSize=5') {
        Assert-True ($Method -ceq 'GET') 'Authenticated announcements must use GET.'
        Assert-True ($Headers.Authorization -ceq 'Bearer offline-test-auth') 'Announcements must use the configured bearer token.'
        return [pscustomobject] @{
            results = @([pscustomobject] @{ id = 82; internal = $true })
            page = 1; pageSize = 5; rowCount = 1; pageCount = 1
        }
    }

    if ($Uri -ceq 'offline://example.invalid/api/projects/920001') {
        Assert-True ($Method -ceq 'GET') 'Project metadata check must use GET.'
        Assert-True ($Headers.Authorization -ceq 'Bearer offline-test-auth') 'Project metadata check must send bearer token.'
        return [pscustomobject] @{ id = 920001; name = 'Solo Project'; members = 1 }
    }
    if ($Uri -ceq 'offline://example.invalid/api/projects/920002') {
        Assert-True ($Method -ceq 'GET') 'Project metadata check must use GET.'
        Assert-True ($Headers.Authorization -ceq 'Bearer offline-test-auth') 'Project metadata check must send bearer token.'
        return [pscustomobject] @{ id = 920002; name = 'Collaborative Project'; members = 5 }
    }
    if ($Uri -ceq 'offline://example.invalid/api/projects/920003') {
        Assert-True ($Method -ceq 'GET') 'Project metadata check must use GET.'
        return [pscustomobject] @{ id = 920003; name = 'Unknown Members Project' }
    }

    if ($Uri -match '/projects/(920001|920002|920003)/files$' -and $Method -eq 'GET') {
        return @(
            [pscustomobject] @{ id = 777; name = 'probe/delete-me.json' },
            [pscustomobject] @{ id = 778; name = 'keep.json' }
        )
    }
    if ($Uri -match '/projects/(920001|920002|920003)/files$' -and $Method -eq 'POST') {
        return [pscustomobject] @{ message = 'File uploaded' }
    }
    if ($Uri -match '/projects/(920001|920002|920003)/files/777$' -and $Method -eq 'DELETE') {
        $global:ParaTranzTestDeleteRequestCount += 1
        return [pscustomobject] @{ message = 'File deleted' }
    }
    if ($Uri -match '/projects/(920001|920002|920003)/files/778/translation$' -and $Method -eq 'POST') {
        return [pscustomobject] @{ message = 'Translation updated'; force = $Form.force }
    }
    if ($Uri -match '/projects/(920001|920002|920003)/terms$' -and $Method -eq 'PUT') {
        return [pscustomobject] @{ inserted = 2 }
    }
    if ($Uri -match '/projects/(920001|920002|920003)/terms/501$' -and $Method -eq 'DELETE') {
        return [pscustomobject] @{ message = 'Term deleted' }
    }

    if ($Uri -match '/projects/930001/terms\?') {
        return [pscustomobject] @{
            results  = @(
                [pscustomobject] @{ id = 501; term = 'Archives'; translation = '档案室'; pos = 'noun'; variants = @(); note = '§1'; caseSensitive = $true },
                [pscustomobject] @{ id = 502; term = 'Sample'; translation = '示例'; pos = 'noun'; variants = @('Sample Manor'); note = '§1.2'; caseSensitive = $true }
            )
            page     = 1
            pageSize = 10
            rowCount = 2
            pageCount = 1
        }
    }

    if ($Uri -ceq 'offline://example.invalid/api/projects/910001/strings?page=1&pageSize=10&file=778') {
        Assert-True ($Method -ceq 'GET') 'StringsPage with FileId must use GET.'
        Assert-True ($Headers.Authorization -ceq 'Bearer offline-test-auth') 'StringsPage with FileId must send auth header.'
        return [pscustomobject] @{ results = @([pscustomobject] @{ id = 7781; fileId = 778 }); page = 1; pageSize = 10; rowCount = 1; pageCount = 1 }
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
    return & $tool -Action StringsAll -ProjectId $ProjectId -PageSize $PageSize -OutDir $outDir -BaseUrl 'offline://example.invalid/api'
}

New-Item -ItemType Directory -Force -Path $testRoot | Out-Null
Set-Content -LiteralPath $inputFile -Value '{"key":"value"}' -Encoding UTF8

try {
    $fixtureAuth = 'offline-test-auth'
    if ($LegacyAction) {
        & $tool -Action $LegacyAction -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
        return
    }
    if ($LegacyGuardsOnly) {
        foreach ($action in 'UploadFile', 'UpdateFileTranslation') {
            try {
                & $tool -Action $action -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
            }
            catch {
                if ($_.Exception.Message -match 'PowerShell 7') { continue }
                throw
            }
            throw "Windows PowerShell $action must stop before any request and recommend PowerShell 7."
        }
        return
    }

    # Static contract + offline behavior for OptionalAuth read actions (Project, Files, Announcements)
    $toolSource = Get-Content -LiteralPath $tool -Raw -Encoding UTF8
    foreach ($optAction in @('Project', 'Files', 'Announcements')) {
        $branchPattern = "(?ms)'$optAction'\s*\{\s*\`$response\s*=\s*Invoke-JsonGet\s+-OptionalAuth\s+-Path\b"
        Assert-True ($toolSource -match $branchPattern) "Invoke-Paratranz.ps1 '$optAction' branch must call Invoke-JsonGet -OptionalAuth."
    }

    $fixtureAuth = $null
    $publicProject = & $tool -Action Project -ProjectId 940002 -BaseUrl 'offline://example.invalid/api'
    Assert-True ($publicProject.id -eq 940002 -and $publicProject.privacy -eq 0) 'Project without token must succeed as an unauthenticated public read.'
    $publicFiles = @(& $tool -Action Files -ProjectId 940002 -BaseUrl 'offline://example.invalid/api')
    Assert-True ($publicFiles.Count -eq 1 -and $publicFiles[0].visibility -eq 'public') 'Files without token must succeed as an unauthenticated public read.'

    $publicArgs = @{ Action = 'Announcements'; ProjectId = 940001; Page = 2; PageSize = 7; BaseUrl = 'offline://example.invalid/api' }
    $publicPage = & $tool @publicArgs
    Assert-True ($publicPage.page -eq 2 -and $publicPage.pageCount -eq 2 -and $publicPage.rowCount -eq 8) 'Announcements should return the requested page with its pagination metadata.'
    $announcementFile = Join-Path $testRoot 'public-page-2.json'
    & $tool @publicArgs -OutFile $announcementFile
    $savedPage = Get-Content -LiteralPath $announcementFile -Raw -Encoding UTF8 | ConvertFrom-Json
    Assert-True ($savedPage.results[0].id -eq 81 -and $savedPage.results[0].internal -eq $false -and $savedPage.pageSize -eq 7) 'Announcements -OutFile must preserve the public response.'

    $fixtureAuth = 'offline-test-auth'
    $privateProject = & $tool -Action Project -ProjectId 940002 -BaseUrl 'offline://example.invalid/api'
    Assert-True ($privateProject.id -eq 940002 -and $privateProject.privacy -eq 2) 'Project with token must send Bearer auth for privacy=2 projects.'
    $privateFiles = @(& $tool -Action Files -ProjectId 940002 -BaseUrl 'offline://example.invalid/api')
    Assert-True ($privateFiles.Count -eq 1 -and $privateFiles[0].visibility -eq 'private') 'Files with token must send Bearer auth for privacy=2 projects.'

    $announcementDir = Join-Path $testRoot 'member'
    & $tool -Action Announcements -ProjectId 940001 -PageSize 5 -OutDir $announcementDir -BaseUrl 'offline://example.invalid/api'
    $memberPage = Get-Content -LiteralPath (Join-Path $announcementDir 'announcements.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    Assert-True ($memberPage.results[0].id -eq 82 -and $memberPage.results[0].internal -eq $true -and $memberPage.page -eq 1) 'Announcements -OutDir must preserve internal announcements and the page envelope.'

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
        & $tool -Action StringsAll -ProjectId 999999 -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $explicitOutDirGuardTriggered = $_.Exception.Message -match 'explicit -OutDir'
    }
    Assert-True $explicitOutDirGuardTriggered 'StringsAll must require an explicit output directory.'

    $uploadDryRun = & $tool -Action UploadFile -ProjectId 999999 -FilePath $inputFile -RemotePath 'tests' -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($uploadDryRun.action -eq 'UploadFile') 'UploadFile dry-run should return its action.'
    Assert-True ($uploadDryRun.method -eq 'POST') 'UploadFile dry-run should report POST.'
    Assert-True ($uploadDryRun.remoteDirectory -eq 'tests') 'UploadFile should treat RemotePath as a directory.'
    Assert-True ($uploadDryRun.effectiveRemotePath -eq 'tests/sample.json') 'UploadFile should report the effective remote path including the local basename.'
    Assert-True ($uploadDryRun.existingPathBehavior -match 'does not append') 'UploadFile dry-run should report verified existing-path behavior.'
    Assert-True ($uploadDryRun.note -match 'no request sent') 'UploadFile dry-run must state that no request was sent.'
    Assert-True ($uploadDryRun.runtimeRequirement -match 'PowerShell 7') 'UploadFile dry-run should report the real runtime requirement.'

    $fullRemotePathGuardTriggered = $false
    try {
        & $tool -Action UploadFile -ProjectId 999999 -FilePath $inputFile -RemotePath 'tests/sample.json' -DryRun -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $fullRemotePathGuardTriggered = $_.Exception.Message -match 'directory, not a full file path'
    }
    Assert-True $fullRemotePathGuardTriggered 'UploadFile must reject a RemotePath that repeats the local basename.'

    $deleteDryRun = & $tool -Action DeleteFile -ProjectId 920001 -FileId 777 -ExpectedRemotePath 'probe/delete-me.json' -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($deleteDryRun.action -eq 'DeleteFile') 'DeleteFile dry-run should return its action.'
    Assert-True ($deleteDryRun.method -eq 'DELETE') 'DeleteFile dry-run should report DELETE.'
    Assert-True ($deleteDryRun.fileId -eq 777) 'DeleteFile dry-run should preserve the file ID.'
    Assert-True ($deleteDryRun.expectedRemotePath -eq 'probe/delete-me.json') 'DeleteFile dry-run should preserve the expected path.'
    Assert-True ($global:ParaTranzTestDeleteRequestCount -eq 0) 'DeleteFile dry-run must not send a delete request.'

    $deletePathGuardTriggered = $false
    try {
        & $tool -Action DeleteFile -ProjectId 920001 -FileId 777 -ExpectedRemotePath 'probe/wrong.json' -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $deletePathGuardTriggered = $_.Exception.Message -match 'path mismatch'
    }
    Assert-True $deletePathGuardTriggered 'DeleteFile must stop when the current path differs from ExpectedRemotePath.'
    Assert-True ($global:ParaTranzTestDeleteRequestCount -eq 0) 'DeleteFile path mismatch must stop before DELETE.'

    $deleteResult = & $tool -Action DeleteFile -ProjectId 920001 -FileId 777 -ExpectedRemotePath 'probe/delete-me.json' -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($deleteResult.message -eq 'File deleted') 'DeleteFile should return the API response.'
    Assert-True ($global:ParaTranzTestDeleteRequestCount -eq 1) 'DeleteFile should send exactly one DELETE after preflight succeeds.'

    $updateTransDryRun = & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($updateTransDryRun.action -eq 'UpdateFileTranslation') 'UpdateFileTranslation dry-run should return its action.'
    Assert-True ($updateTransDryRun.method -eq 'POST') 'UpdateFileTranslation dry-run should report POST.'
    Assert-True ($updateTransDryRun.uri -match '/projects/920001/files/778/translation$') 'UpdateFileTranslation dry-run should target the file translation endpoint.'
    Assert-True ($updateTransDryRun.forceOverwrite -eq $false -and $updateTransDryRun.formForce -eq 'false') 'UpdateFileTranslation should default forceOverwrite to false.'
    Assert-True ($updateTransDryRun.note -match 'no request sent') 'UpdateFileTranslation dry-run must state that no request was sent.'

    $updateTransForceOverwriteDryRun = & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -ForceOverwrite -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($updateTransForceOverwriteDryRun.forceOverwrite -eq $true -and $updateTransForceOverwriteDryRun.formForce -eq 'true') 'UpdateFileTranslation -ForceOverwrite should set formForce to true.'

    $updateTransExtGuard = $false
    $nonJsonFixture = Join-Path $testRoot 'not_json.txt'
    Set-Content -LiteralPath $nonJsonFixture -Value 'plain text' -Encoding UTF8
    try {
        & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $nonJsonFixture -DryRun -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $updateTransExtGuard = $_.Exception.Message -match 'expects a .json file'
    }
    Assert-True $updateTransExtGuard 'UpdateFileTranslation must reject non-JSON files.'

    if ($PSVersionTable.PSVersion.Major -ge 6) {
        $updateTransPathGuard = $false
        try {
            & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'wrong.json' -FilePath $inputFile -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
        }
        catch {
            $updateTransPathGuard = $_.Exception.Message -match 'path mismatch'
        }
        Assert-True $updateTransPathGuard 'UpdateFileTranslation must stop when ExpectedRemotePath mismatches.'

        $updateTransResult = & $tool -Action UpdateFileTranslation -ProjectId 920001 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $inputFile -Force -BaseUrl 'offline://example.invalid/api'
        Assert-True ($updateTransResult.message -eq 'Translation updated' -and $updateTransResult.force -eq 'false') 'UpdateFileTranslation should post form force=false after preflight passes.'
    }

    # UpdateString anti-wipe guards: only explicitly bound parameters are emitted
    $updateDryRun = & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Translation '测试' -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($updateDryRun.action -eq 'UpdateString') 'UpdateString dry-run should return its action.'
    Assert-True ($updateDryRun.method -eq 'PUT') 'UpdateString dry-run should report PUT.'
    Assert-True ($updateDryRun.body.translation -eq '测试') 'UpdateString dry-run should preserve the translation payload.'
    Assert-True (-not ($updateDryRun.body.ContainsKey('stage'))) 'UpdateString translation-only dry-run must omit stage.'
    Assert-True (-not ($updateDryRun.body.ContainsKey('context'))) 'UpdateString translation-only dry-run must omit context.'

    $stageDryRun = & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Stage 2 -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($stageDryRun.body.stage -eq 2) 'UpdateString dry-run should emit the official stage field.'
    Assert-True (-not ($stageDryRun.body.ContainsKey('status'))) 'UpdateString dry-run must not emit the retired status field.'
    Assert-True (-not ($stageDryRun.body.ContainsKey('translation'))) 'UpdateString stage-only dry-run must omit translation instead of sending an empty string.'
    Assert-True (-not ($stageDryRun.body.ContainsKey('context'))) 'UpdateString stage-only dry-run must omit context.'

    # Regression: stage-only -Stage 0 must NOT wipe online translation with ""
    $stageZeroDryRun = & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Stage 0 -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($stageZeroDryRun.body.ContainsKey('stage') -and $stageZeroDryRun.body.stage -eq 0) 'UpdateString -Stage 0 must emit stage=0.'
    Assert-True (-not ($stageZeroDryRun.body.ContainsKey('translation'))) 'UpdateString -Stage 0 without -Translation must NOT inject translation key.'
    Assert-True (-not ($stageZeroDryRun.body.ContainsKey('context'))) 'UpdateString -Stage 0 without -Context must NOT inject context key.'

    $bothDryRun = & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Translation '新译文' -Stage 0 -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($bothDryRun.body.ContainsKey('translation') -and $bothDryRun.body.translation -ceq '新译文') 'UpdateString with -Translation and -Stage 0 must include translation.'
    Assert-True ($bothDryRun.body.ContainsKey('stage') -and $bothDryRun.body.stage -eq 0) 'UpdateString with -Translation and -Stage 0 must include stage=0.'

    $explicitEmptyTranslationDryRun = & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Translation '' -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($explicitEmptyTranslationDryRun.body.ContainsKey('translation') -and $explicitEmptyTranslationDryRun.body.translation -ceq '') 'UpdateString with explicit -Translation "" must emit empty translation to distinguish explicit clear from omitted parameter.'
    Assert-True (-not ($explicitEmptyTranslationDryRun.body.ContainsKey('stage'))) 'UpdateString with explicit -Translation "" only must omit stage.'

    $missingUpdateFieldsGuard = $false
    try {
        & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -DryRun -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $missingUpdateFieldsGuard = $_.Exception.Message -match 'requires -Translation and/or -Stage'
    }
    Assert-True $missingUpdateFieldsGuard 'UpdateString without -Translation or -Stage must fail closed instead of sending an empty translation.'

    $statusGuardTriggered = $false
    try {
        & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Status '2' -DryRun -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $statusGuardTriggered = $_.Exception.Message -match 'Status is retired'
    }
    Assert-True $statusGuardTriggered 'UpdateString must fail closed when callers use the retired Status parameter.'

    $invalidStageGuardTriggered = $false
    try {
        & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Stage 4 -DryRun -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $invalidStageGuardTriggered = $_.Exception.Message -match 'ValidateSet'
    }
    Assert-True $invalidStageGuardTriggered 'UpdateString must reject stage values outside the reviewed ParaTranz enum.'

    $forceGuardTriggered = $false
    try {
        & $tool -Action UpdateString -ProjectId 999999 -StringId 123 -Translation '测试' -DryRun -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $forceGuardTriggered = $_.Exception.Message -match 'Force'
    }
    Assert-True $forceGuardTriggered 'Write-side dry-run should still require -Force.'

    $termsRead = & $tool -Action Terms -ProjectId 930001 -PageSize 10 -BaseUrl 'offline://example.invalid/api'
    Assert-True ($termsRead.rowCount -eq 2) 'Terms should return the API pagination metadata.'

    $fileScopedStrings = & $tool -Action StringsPage -ProjectId 910001 -FileId 778 -Page 1 -PageSize 10 -BaseUrl 'offline://example.invalid/api'
    Assert-True ($fileScopedStrings.rowCount -eq 1 -and $fileScopedStrings.results[0].fileId -eq 778) 'StringsPage with -FileId should append &file=<id> and return filtered results.'
    Assert-True ($termsRead.results[0].term -eq 'Archives') 'Terms should return the term rows untouched.'
    Assert-True ($termsRead.results[1].variants[0] -eq 'Sample Manor') 'Terms should preserve term variants.'

    $updateProjectDryRun = & $tool -Action UpdateProject -ProjectId 930001 -PayloadFile $inputFile -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($updateProjectDryRun.action -eq 'UpdateProject') 'UpdateProject dry-run should return its action.'
    Assert-True ($updateProjectDryRun.method -eq 'PUT') 'UpdateProject dry-run should report PUT.'
    Assert-True ($updateProjectDryRun.uri -match '/projects/930001$') 'UpdateProject should target the project resource.'
    Assert-True ($updateProjectDryRun.note -match 'no request sent') 'UpdateProject dry-run must state that no request was sent.'

    $createTermDryRun = & $tool -Action CreateTerm -ProjectId 930001 -PayloadFile $inputFile -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($createTermDryRun.method -eq 'POST') 'CreateTerm dry-run should report POST.'
    Assert-True ($createTermDryRun.uri -match '/projects/930001/terms$') 'CreateTerm should target the project term collection.'

    $importTermsDryRun = & $tool -Action ImportTerms -ProjectId 930001 -FilePath $inputFile -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($importTermsDryRun.method -eq 'PUT') 'ImportTerms dry-run should report PUT.'
    Assert-True ($importTermsDryRun.uri -match '/projects/930001/terms$') 'ImportTerms should target the project term collection.'
    Assert-True ($importTermsDryRun.note -match 'inserted') 'ImportTerms dry-run should describe the API insertion count.'

    $importTermsExtensionGuard = $false
    $textFixture = Join-Path $testRoot 'sample.txt'
    Set-Content -LiteralPath $textFixture -Value 'term,translation' -Encoding UTF8
    try {
        & $tool -Action ImportTerms -ProjectId 930001 -FilePath $textFixture -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $importTermsExtensionGuard = $_.Exception.Message -match 'expects a .json or .csv'
    }
    Assert-True $importTermsExtensionGuard 'ImportTerms must reject files that are neither JSON nor CSV.'

    $deleteTermDryRun = & $tool -Action DeleteTerm -ProjectId 930001 -TermId 501 -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($deleteTermDryRun.method -eq 'DELETE') 'DeleteTerm dry-run should report DELETE.'
    Assert-True ($deleteTermDryRun.termId -eq 501) 'DeleteTerm dry-run should preserve the term ID.'

    # --- High-risk write ConfirmHash 2A/2B guard (collaborative members > 1 vs solo members <= 1) ---
    Assert-True ($uploadDryRun.confirmHash -match '^[0-9a-f]{12}$') 'UploadFile dry-run must output a 12-char hex confirmHash.'
    Assert-True ($updateTransDryRun.confirmHash -match '^[0-9a-f]{12}$') 'UpdateFileTranslation dry-run must output a 12-char hex confirmHash.'
    Assert-True ($deleteDryRun.confirmHash -match '^[0-9a-f]{12}$') 'DeleteFile dry-run must output a 12-char hex confirmHash.'
    Assert-True ($importTermsDryRun.confirmHash -match '^[0-9a-f]{12}$') 'ImportTerms dry-run must output a 12-char hex confirmHash.'
    Assert-True ($deleteTermDryRun.confirmHash -match '^[0-9a-f]{12}$') 'DeleteTerm dry-run must output a 12-char hex confirmHash.'

    # Solo project (920001, members=1): omitting -ConfirmHash is allowed (2B), but explicit wrong hash is rejected
    $soloWrongHashBlocked = $false
    try {
        & $tool -Action DeleteTerm -ProjectId 920001 -TermId 501 -Force -ConfirmHash '000000000000' -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $soloWrongHashBlocked = $_.Exception.Message -match 'ConfirmHash mismatch'
    }
    Assert-True $soloWrongHashBlocked 'Solo project must still reject an explicit mismatched -ConfirmHash.'
    $soloDeleteTerm = & $tool -Action DeleteTerm -ProjectId 920001 -TermId 501 -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($soloDeleteTerm.message -eq 'Term deleted') 'Solo project (members=1) must allow omitting -ConfirmHash.'

    # Collaborative project (920002, members=5): omitting -ConfirmHash must fail closed without leaking expected hash
    $collabDeleteDry = & $tool -Action DeleteFile -ProjectId 920002 -FileId 777 -ExpectedRemotePath 'probe/delete-me.json' -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    $collabNoHashBlocked = $false
    $collabErrLeakedHash = $false
    try {
        & $tool -Action DeleteFile -ProjectId 920002 -FileId 777 -ExpectedRemotePath 'probe/delete-me.json' -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $collabNoHashBlocked = $_.Exception.Message -match 'requires -ConfirmHash'
        $collabErrLeakedHash = $_.Exception.Message -like "*$($collabDeleteDry.confirmHash)*"
    }
    Assert-True $collabNoHashBlocked 'Collaborative project (members > 1) must block DeleteFile when -ConfirmHash is omitted.'
    Assert-True (-not $collabErrLeakedHash) 'Error message must never leak the expected confirmHash.'

    $collabDeleteOk = & $tool -Action DeleteFile -ProjectId 920002 -FileId 777 -ExpectedRemotePath 'probe/delete-me.json' -Force -ConfirmHash $collabDeleteDry.confirmHash -BaseUrl 'offline://example.invalid/api'
    Assert-True ($collabDeleteOk.message -eq 'File deleted') 'Collaborative DeleteFile must succeed with matching -ConfirmHash.'

    # Unknown members (920003): fail closed and require -ConfirmHash
    $unknownNoHashBlocked = $false
    try {
        & $tool -Action DeleteTerm -ProjectId 920003 -TermId 501 -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $unknownNoHashBlocked = $_.Exception.Message -match 'unknown member count'
    }
    Assert-True $unknownNoHashBlocked 'Project with missing members count must fail closed and require -ConfirmHash.'

    if ($PSVersionTable.PSVersion.Major -ge 6) {
        $collabFile = Join-Path $testRoot 'collab_upload.json'
        Set-Content -LiteralPath $collabFile -Value '{"k":"v1"}' -Encoding UTF8
        $collabUploadDry = & $tool -Action UploadFile -ProjectId 920002 -FilePath $collabFile -RemotePath 'tests' -DryRun -Force -BaseUrl 'offline://example.invalid/api'
        $collabUploadNoHash = $false
        try {
            & $tool -Action UploadFile -ProjectId 920002 -FilePath $collabFile -RemotePath 'tests' -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
        }
        catch {
            $collabUploadNoHash = $_.Exception.Message -match 'requires -ConfirmHash'
        }
        Assert-True $collabUploadNoHash 'Collaborative UploadFile must block when -ConfirmHash is omitted.'

        # Mutating file content after -DryRun must invalidate confirmHash
        Set-Content -LiteralPath $collabFile -Value '{"k":"v2-changed"}' -Encoding UTF8
        $mutatedFileBlocked = $false
        try {
            & $tool -Action UploadFile -ProjectId 920002 -FilePath $collabFile -RemotePath 'tests' -Force -ConfirmHash $collabUploadDry.confirmHash -BaseUrl 'offline://example.invalid/api' | Out-Null
        }
        catch {
            $mutatedFileBlocked = $_.Exception.Message -match 'ConfirmHash mismatch'
        }
        Assert-True $mutatedFileBlocked 'UploadFile must reject stale -ConfirmHash when local file content changed after -DryRun.'

        $collabUploadDry2 = & $tool -Action UploadFile -ProjectId 920002 -FilePath $collabFile -RemotePath 'tests' -DryRun -Force -BaseUrl 'offline://example.invalid/api'
        $collabUploadOk = & $tool -Action UploadFile -ProjectId 920002 -FilePath $collabFile -RemotePath 'tests' -Force -ConfirmHash $collabUploadDry2.confirmHash -BaseUrl 'offline://example.invalid/api'
        Assert-True ($collabUploadOk.message -eq 'File uploaded') 'Collaborative UploadFile must succeed with fresh matching -ConfirmHash.'

        $collabTermsDry = & $tool -Action ImportTerms -ProjectId 920002 -FilePath $collabFile -DryRun -Force -BaseUrl 'offline://example.invalid/api'
        $collabTermsOk = & $tool -Action ImportTerms -ProjectId 920002 -FilePath $collabFile -Force -ConfirmHash ("  $($collabTermsDry.confirmHash.ToUpperInvariant())  ") -BaseUrl 'offline://example.invalid/api'
        Assert-True ($collabTermsOk.inserted -eq 2) 'Collaborative ImportTerms must succeed with case/whitespace-normalized -ConfirmHash.'

        $collabTransDry = & $tool -Action UpdateFileTranslation -ProjectId 920002 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $collabFile -DryRun -Force -BaseUrl 'offline://example.invalid/api'
        $collabTransForceMismatch = $false
        try {
            & $tool -Action UpdateFileTranslation -ProjectId 920002 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $collabFile -ForceOverwrite -Force -ConfirmHash $collabTransDry.confirmHash -BaseUrl 'offline://example.invalid/api' | Out-Null
        }
        catch {
            $collabTransForceMismatch = $_.Exception.Message -match 'ConfirmHash mismatch'
        }
        Assert-True $collabTransForceMismatch 'Changing -ForceOverwrite after -DryRun must invalidate UpdateFileTranslation -ConfirmHash.'
        $collabTransForceDry = & $tool -Action UpdateFileTranslation -ProjectId 920002 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $collabFile -ForceOverwrite -DryRun -Force -BaseUrl 'offline://example.invalid/api'
        $collabTransOk = & $tool -Action UpdateFileTranslation -ProjectId 920002 -FileId 778 -ExpectedRemotePath 'keep.json' -FilePath $collabFile -ForceOverwrite -Force -ConfirmHash $collabTransForceDry.confirmHash -BaseUrl 'offline://example.invalid/api'
        Assert-True ($collabTransOk.message -eq 'Translation updated' -and $collabTransOk.force -eq 'true') 'Collaborative UpdateFileTranslation -ForceOverwrite must succeed with matching -ConfirmHash.'
    }

    $uploadImageDryRun = & $tool -Action UploadImage -FilePath $inputFile -DryRun -Force -BaseUrl 'offline://example.invalid/api'
    Assert-True ($uploadImageDryRun.uri -match '/images$') 'UploadImage should target the shared image host without a project ID.'
    Assert-True ($uploadImageDryRun.method -eq 'POST') 'UploadImage dry-run should report POST.'

    $uploadImageExtensionGuard = $false
    try {
        & $tool -Action UploadImage -FilePath $inputFile -Force -BaseUrl 'offline://example.invalid/api' | Out-Null
    }
    catch {
        $uploadImageExtensionGuard = $_.Exception.Message -match 'image extensions'
    }
    Assert-True $uploadImageExtensionGuard 'UploadImage must reject non-image files before uploading.'

    if ($env:OS -eq 'Windows_NT') {
        # A child process does not inherit this script's request interceptors. Load them there too.
        & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $PSCommandPath -LegacyGuardsOnly
        Assert-True ($LASTEXITCODE -eq 0) 'Windows PowerShell upload guards failed.'
        # Run each command in the intercepted child session and check its process exit as well.
        foreach ($legacyAction in 'UploadFile', 'UpdateFileTranslation') {
            $previousErrorAction = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $legacyOutput = @(& powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File $PSCommandPath -LegacyAction $legacyAction 2>&1)
            $legacyExitCode = $LASTEXITCODE
            $ErrorActionPreference = $previousErrorAction
            Assert-True ($legacyExitCode -ne 0) "Windows PowerShell real $legacyAction should stop before any request."
            Assert-True (($legacyOutput -join "`n") -match 'PowerShell 7') "Legacy $legacyAction runtime failure should instruct the user to use pwsh."
        }
    }

    Write-Host 'ParaTranz offline guard tests passed; no request was sent.'
    Write-Host "Assertions passed: $($assertions.passed)"
}
finally {
    Remove-Variable -Name ParaTranzTestDeleteRequestCount -Scope Global -ErrorAction SilentlyContinue
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
