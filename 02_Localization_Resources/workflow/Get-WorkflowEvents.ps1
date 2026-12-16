[CmdletBinding()]
param(
    [string[]] $Ref = @('HEAD'),
    [switch] $AllRefs,
    [switch] $WorkingTree,
    [switch] $ContinueOnError,
    [ValidateSet('all', 'proposed', 'triaged', 'accepted', 'integrated', 'deferred', 'rejected')]
    [string] $Status = 'all',
    [ValidateSet('all', 'shared-change', 'sync-needed', 'blocker', 'hotfix', 'governance')]
    [string] $EventType = 'all'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRootStartInfo = [System.Diagnostics.ProcessStartInfo]::new()
$repoRootStartInfo.FileName = 'git'
$repoRootStartInfo.Arguments = 'rev-parse --show-toplevel'
$repoRootStartInfo.WorkingDirectory = (Get-Location).ProviderPath
$repoRootStartInfo.UseShellExecute = $false
$repoRootStartInfo.RedirectStandardOutput = $true
$repoRootStartInfo.RedirectStandardError = $true
$repoRootStartInfo.StandardOutputEncoding = [System.Text.Encoding]::UTF8
$repoRootStartInfo.StandardErrorEncoding = [System.Text.Encoding]::UTF8
$repoRootProcess = [System.Diagnostics.Process]::Start($repoRootStartInfo)
$repoRootText = $repoRootProcess.StandardOutput.ReadToEnd()
$null = $repoRootProcess.StandardError.ReadToEnd()
$repoRootProcess.WaitForExit()
if ($repoRootProcess.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($repoRootText)) {
    throw 'Run this script from inside the localization Git repository.'
}
$repoRoot = $repoRootText.Trim()
$recordsRoot = '02_Localization_Resources/workflow/workflow_events/records'
$validStatuses = @('proposed', 'triaged', 'accepted', 'integrated', 'deferred', 'rejected')
$validClassifications = @('untriaged', 'local-only', 'shared-core', 'shared-core-plus-adapter')
$validSourceScopes = @('workflow', 'game', 'comic', 'release', 'tooling', 'other')
$validEventTypes = @('shared-change', 'sync-needed', 'blocker', 'hotfix', 'governance')
$requiredFields = @(
    'schema_version',
    'event_id',
    'source_scope',
    'source_id',
    'source_worktree',
    'source_branch',
    'evidence_commit',
    'event_type',
    'created_at',
    'updated_at',
    'status',
    'classification',
    'summary',
    'evidence_paths',
    'affected_scopes',
    'proposed_shared_scope',
    'local_adaptation',
    'known_counterexamples',
    'validation_plan',
    'target_workflow_milestone',
    'integration_commit'
)

function Invoke-GitRead {
    param([Parameter(Mandatory = $true)] [string[]] $Arguments)

    $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = 'git'
    $startInfo.Arguments = ((@('-C', $repoRoot) + $Arguments) | ForEach-Object { '"{0}"' -f ($_ -replace '"', '\"') }) -join ' '
    $startInfo.UseShellExecute = $false
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    $startInfo.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $startInfo.StandardErrorEncoding = [System.Text.Encoding]::UTF8
    $process = [System.Diagnostics.Process]::Start($startInfo)
    $stdout = $process.StandardOutput.ReadToEnd()
    $null = $process.StandardError.ReadToEnd()
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) {
        throw "git $($Arguments -join ' ') failed with code $($process.ExitCode)"
    }
    $lines = @($stdout -split "`r?`n")
    if ($lines.Count -gt 0 -and $lines[-1] -eq '') {
        if ($lines.Count -eq 1) { $lines = @() } else { $lines = $lines[0..($lines.Count - 2)] }
    }
    return $lines
}

function Get-TextDigest {
    param([Parameter(Mandatory = $true)] [string] $Text)

    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [System.Text.Encoding]::UTF8.GetBytes($Text)
        return ([System.BitConverter]::ToString($sha256.ComputeHash($bytes)) -replace '-', '').ToLowerInvariant()
    }
    finally {
        $sha256.Dispose()
    }
}

function ConvertTo-WorkflowEventResult {
    param(
        [Parameter(Mandatory = $true)] [string] $JsonText,
        [Parameter(Mandatory = $true)] [string] $RefName,
        [Parameter(Mandatory = $true)] [string] $RecordPath
    )

    $objectName = '{0}:{1}' -f $RefName, $RecordPath
    try {
        $record = $JsonText | ConvertFrom-Json -ErrorAction Stop
    }
    catch {
        throw "Invalid JSON in $objectName`: $($_.Exception.Message)"
    }

    $propertyNames = @($record.PSObject.Properties.Name)
    $missing = @($requiredFields | Where-Object { $_ -notin $propertyNames })
    if ($missing.Count -gt 0) {
        throw "Missing required fields in $objectName`: $($missing -join ', ')"
    }
    if ([int] $record.schema_version -ne 1) {
        throw "Unsupported schema_version in $objectName`: $($record.schema_version)"
    }
    if ([string] $record.event_id -notmatch '^WEV-[0-9]{8}-[a-z0-9][a-z0-9-]*$') {
        throw "Invalid event_id in $objectName`: $($record.event_id)"
    }
    $recordFileName = [System.IO.Path]::GetFileNameWithoutExtension($RecordPath)
    if ($recordFileName -ne [string] $record.event_id) {
        throw "event_id must match the JSON filename in $objectName"
    }
    if ([string] $record.source_scope -notin $validSourceScopes) {
        throw "Invalid source_scope in $objectName`: $($record.source_scope)"
    }
    if ([string] $record.event_type -notin $validEventTypes) {
        throw "Invalid event_type in $objectName`: $($record.event_type)"
    }
    if ([string] $record.status -notin $validStatuses) {
        throw "Invalid status in $objectName`: $($record.status)"
    }
    if ([string] $record.classification -notin $validClassifications) {
        throw "Invalid classification in $objectName`: $($record.classification)"
    }
    if ([string]::IsNullOrWhiteSpace([string] $record.source_id)) {
        throw "source_id must not be empty in $objectName"
    }
    if ([string]::IsNullOrWhiteSpace([string] $record.summary)) {
        throw "summary must not be empty in $objectName"
    }
    try {
        $updatedAtValue = [datetimeoffset] $record.updated_at
    }
    catch {
        throw "Invalid updated_at in $objectName`: $($record.updated_at)"
    }
    foreach ($pathField in @('evidence_paths', 'proposed_shared_scope')) {
        foreach ($candidatePath in @($record.$pathField)) {
            $pathText = [string] $candidatePath
            if ([System.IO.Path]::IsPathRooted($pathText) -or $pathText -match '(^|[\\/])\.\.([\\/]|$)') {
                throw "$pathField must contain repository-relative paths in $objectName`: $pathText"
            }
        }
    }
    if ([string] $record.status -ne $Status -and $Status -ne 'all') {
        return $null
    }
    if ([string] $record.event_type -ne $EventType -and $EventType -ne 'all') {
        return $null
    }

    return [pscustomobject]@{
        eventId = [string] $record.event_id
        eventType = [string] $record.event_type
        status = [string] $record.status
        classification = [string] $record.classification
        sourceScope = [string] $record.source_scope
        sourceId = [string] $record.source_id
        sourceWorktree = [string] $record.source_worktree
        sourceBranch = [string] $record.source_branch
        evidenceCommit = [string] $record.evidence_commit
        integrationCommit = [string] $record.integration_commit
        affectedScopes = @($record.affected_scopes)
        targetMilestone = [string] $record.target_workflow_milestone
        summary = [string] $record.summary
        updatedAt = $updatedAtValue.ToString('o')
        ref = $RefName
        path = $RecordPath
        _updatedAtTicks = $updatedAtValue.UtcDateTime.Ticks
        _recordDigest = Get-TextDigest -Text ($record | ConvertTo-Json -Depth 20 -Compress)
    }
}

$refsToScan = @($Ref)
if ($AllRefs) {
    $refsToScan += Invoke-GitRead -Arguments @(
        'for-each-ref',
        '--format=%(refname:short)',
        'refs/heads',
        'refs/remotes'
    )
}

$refsToScan = @(
    $refsToScan |
        ForEach-Object { $_.Trim() } |
        Where-Object { $_ -and $_ -notmatch '/HEAD$' } |
        Sort-Object -Unique
)

$results = [System.Collections.Generic.List[object]]::new()

foreach ($refName in $refsToScan) {
    $recordPaths = @(
        Invoke-GitRead -Arguments @('ls-tree', '-r', '--name-only', $refName, '--', $recordsRoot) |
            Where-Object { $_ -like '*.json' }
    )

    foreach ($recordPath in $recordPaths) {
        $objectName = '{0}:{1}' -f $refName, $recordPath
        # `git show` path disambiguation can stat the ref:path argument and hit MAX_PATH on Windows.
        $jsonText = (Invoke-GitRead -Arguments @('cat-file', 'blob', $objectName)) -join "`n"
        try {
            $parsed = ConvertTo-WorkflowEventResult -JsonText $jsonText -RefName $refName -RecordPath $recordPath
        }
        catch {
            if ($ContinueOnError) {
                Write-Warning $_.Exception.Message
                continue
            }
            throw
        }
        if ($null -ne $parsed) {
            $results.Add($parsed)
        }
    }
}

if ($WorkingTree) {
    $workingRecordsRoot = Join-Path $repoRoot ($recordsRoot -replace '/', [System.IO.Path]::DirectorySeparatorChar)
    if (Test-Path -LiteralPath $workingRecordsRoot) {
        foreach ($file in @(Get-ChildItem -LiteralPath $workingRecordsRoot -File -Filter '*.json')) {
            $recordPath = $file.FullName.Substring($repoRoot.Length).TrimStart('\', '/') -replace '\\', '/'
            $jsonText = [System.IO.File]::ReadAllText($file.FullName, [System.Text.Encoding]::UTF8)
            try {
                $parsed = ConvertTo-WorkflowEventResult -JsonText $jsonText -RefName 'WORKTREE' -RecordPath $recordPath
            }
            catch {
                if ($ContinueOnError) {
                    Write-Warning $_.Exception.Message
                    continue
                }
                throw
            }
            if ($null -ne $parsed) {
                $results.Add($parsed)
            }
        }
    }
}

$deduplicated = [System.Collections.Generic.List[object]]::new()

foreach ($group in @($results | Group-Object eventId)) {
    $versions = @($group.Group)
    $latestTicks = @($versions | Sort-Object _updatedAtTicks -Descending | Select-Object -First 1)[0]._updatedAtTicks
    $latestVersions = @($versions | Where-Object { $_._updatedAtTicks -eq $latestTicks })
    $latestDigests = @($latestVersions | ForEach-Object { $_._recordDigest } | Sort-Object -Unique)

    if ($latestDigests.Count -gt 1) {
        $message = "Conflicting copies share the latest updated_at for workflow event $($group.Name)"
        if ($ContinueOnError) {
            Write-Warning $message
        }
        else {
            throw $message
        }
    }

    $selected = @(
        $latestVersions | Sort-Object `
            @{ Expression = {
                if ($_.ref -eq 'WORKTREE') { return 0 }
                if ($_.ref -eq 'HEAD') { return 1 }
                if ($_.ref -like 'origin/*') { return 3 }
                return 2
            } }, `
            ref
    )[0]
    $visibleRefs = @($versions | ForEach-Object { $_.ref } | Sort-Object -Unique)

    $deduplicated.Add([pscustomobject]@{
        eventId = $selected.eventId
        eventType = $selected.eventType
        status = $selected.status
        classification = $selected.classification
        sourceScope = $selected.sourceScope
        sourceId = $selected.sourceId
        sourceWorktree = $selected.sourceWorktree
        sourceBranch = $selected.sourceBranch
        evidenceCommit = $selected.evidenceCommit
        integrationCommit = $selected.integrationCommit
        affectedScopes = @($selected.affectedScopes)
        targetMilestone = $selected.targetMilestone
        summary = $selected.summary
        updatedAt = $selected.updatedAt
        refs = $visibleRefs
        ref = $selected.ref
        path = $selected.path
    })
}

$deduplicated | Sort-Object eventId
