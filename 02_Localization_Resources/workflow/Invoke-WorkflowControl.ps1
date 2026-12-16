[CmdletBinding()]
param(
    [ValidateSet('Resume', 'Status', 'Publish', 'Validate')]
    [string] $Action = 'Resume',
    [string] $BaselineRef = '',
    [switch] $AllRefs,
    [switch] $AsJson,
    [ValidateSet('workflow', 'game', 'comic', 'release', 'tooling', 'other')]
    [string] $SourceScope = 'other',
    [string] $SourceId = '',
    [string] $SourceSlug = '',
    [ValidateSet('shared-change', 'sync-needed', 'blocker', 'hotfix', 'governance')]
    [string] $EventType = 'shared-change',
    [string] $EventSlug = '',
    [string] $Summary = '',
    [string[]] $EvidencePath = @(),
    [string[]] $AffectedScope = @(),
    [string[]] $ProposedSharedScope = @(),
    [string[]] $LocalAdaptation = @(),
    [string[]] $KnownCounterexample = @(),
    [string[]] $ValidationPlan = @(),
    [string] $TargetWorkflowMilestone = 'unassigned'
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
    throw 'Run this component from inside the localization Git repository.'
}
$repoRoot = $repoRootText.Trim()
$eventScanner = Join-Path $PSScriptRoot 'Get-WorkflowEvents.ps1'
$eventRecordsRelative = '02_Localization_Resources/workflow/workflow_events/records'
# Contract marker for -AsJson consumers: v5 removed the SyncPlan action and the
# incorporation/urgentAttention ancestry outputs (live-read has no sync actions).
$componentVersion = 5
# Shared layer: authored on main only and read live from the main checkout.
# Project worktrees carry project content only: the shared trees and shared
# root documents below must not exist in a project branch at all; AGENTS.md
# and README.md stay as thin redirect stubs carrying $sharedLayerStubMarker.
$sharedLayerForbiddenTrees = @(
    '00_AI_HANDOFF'
    '02_Localization_Resources'
    '03_Release_Packages'
    '99_Unsorted_Archive'
)
$sharedLayerForbiddenRootFiles = @(
    'LOCALIZATION_POLICY.md'
    'WORKFLOW_LIFECYCLE.md'
    'WORKFLOW_SCOPE.md'
    'PROJECT_ONBOARDING_TEMPLATE.md'
)
$sharedLayerStubFiles = @(
    'AGENTS.md'
    'README.md'
)
$sharedLayerStubMarker = 'shared-layer-live-read-stub'
$mustAskGates = @(
    'push/PR/merge/rebase or remote changes',
    'branch/worktree creation switching deletion',
    'ParaTranz or other online writes',
    'real install release authorization or copyright decisions'
)

function Invoke-GitRead {
    param(
        [Parameter(Mandatory = $true)] [string[]] $Arguments,
        [string] $WorkingDirectory = $repoRoot
    )

    $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = 'git'
    $startInfo.Arguments = ((@('-C', $WorkingDirectory) + $Arguments) | ForEach-Object { '"{0}"' -f ($_ -replace '"', '\"') }) -join ' '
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

function Select-GitPorcelainStatusLine {
    param([AllowEmptyCollection()] [object[]] $Lines = @())

    return @(
        $Lines |
            ForEach-Object { [string] $_ } |
            Where-Object { $_ -match '^[ MADRCUT?!]{2} ' }
    )
}

function Normalize-Slug {
    param([Parameter(Mandatory = $true)] [string] $Value)

    $slug = ($Value.ToLowerInvariant() -replace '[^a-z0-9]+', '-').Trim('-')
    if (-not $slug) {
        throw "Cannot derive an ASCII slug from '$Value'."
    }
    return $slug
}

function Write-ControlNotice {
    param([Parameter(Mandatory = $true)] [string] $Message)

    # Host output keeps the success stream machine-readable for -AsJson consumers.
    if ($AsJson) { return }
    Write-Host $Message
}

function Write-ControlAlertBlock {
    param(
        [Parameter(Mandatory = $true)] [string] $Heading,
        [AllowEmptyCollection()] [string[]] $Detail = @()
    )

    if ($AsJson) { return }
    $rule = '!' * 74
    Write-Host ''
    Write-Host $rule
    Write-Host "  $Heading"
    Write-Host $rule
    foreach ($line in $Detail) { Write-Host "  $line" }
    Write-Host $rule
    Write-Host ''
}

function Resolve-BaselineRef {
    if ($BaselineRef) {
        Invoke-GitRead -Arguments @('rev-parse', '--verify', "$BaselineRef^{commit}") | Out-Null
        Write-ControlNotice -Message "baseline: $BaselineRef (explicit -BaselineRef)"
        return $BaselineRef
    }

    & git -C $repoRoot show-ref --verify --quiet refs/remotes/origin/main
    if ($LASTEXITCODE -eq 0) {
        Write-ControlNotice -Message 'baseline: origin/main (preferred over local main)'
        return 'origin/main'
    }

    Invoke-GitRead -Arguments @('rev-parse', '--verify', 'main^{commit}') | Out-Null
    Write-ControlNotice -Message 'baseline: main (local main; refs/remotes/origin/main absent)'
    return 'main'
}

function Get-WorktreeSnapshot {
    $raw = @(Invoke-GitRead -Arguments @('worktree', 'list', '--porcelain'))
    $entries = [System.Collections.Generic.List[object]]::new()
    $current = $null

    foreach ($line in $raw) {
        if ($line -like 'worktree *') {
            if ($null -ne $current) { $entries.Add([pscustomobject] $current) }
            $current = [ordered]@{
                path = $line.Substring(9).Trim()
                head = ''
                branch = ''
                detached = $false
            }
            continue
        }
        if ($null -eq $current) { continue }
        if ($line -like 'HEAD *') { $current.head = $line.Substring(5).Trim(); continue }
        if ($line -like 'branch *') { $current.branch = $line.Substring(7).Trim() -replace '^refs/heads/', ''; continue }
        if ($line -eq 'detached') { $current.detached = $true }
    }
    if ($null -ne $current) { $entries.Add([pscustomobject] $current) }

    $snapshots = [System.Collections.Generic.List[object]]::new()
    foreach ($entry in $entries) {
        $exists = Test-Path -LiteralPath $entry.path
        $statusLines = @()
        $mismatchCodes = [System.Collections.Generic.List[string]]::new()
        $inspectionResult = if ($exists) { 'pass' } else { 'missing' }
        $inspectionError = ''
        if ($exists) {
            $previousErrorActionPreference = $ErrorActionPreference
            try {
                # Windows PowerShell 5.1 promotes native stderr to an error record under Stop.
                $ErrorActionPreference = 'Continue'
                $statusOutput = @(& git -c "safe.directory=$($entry.path)" -C $entry.path status --porcelain=v1 --untracked-files=all 2>&1)
                $statusExitCode = $LASTEXITCODE
            }
            finally {
                $ErrorActionPreference = $previousErrorActionPreference
            }
            if ($statusExitCode -ne 0) {
                $inspectionResult = 'failed'
                $inspectionError = ($statusOutput -join "`n")
            }
            else {
                $statusLines = @(Select-GitPorcelainStatusLine -Lines $statusOutput)
            }
        }
        if ([bool] $entry.detached) {
            $mismatchCodes.Add('unexpected-detached')
            if ($inspectionResult -eq 'pass') {
                $inspectionResult = 'mismatch'
            }
        }

        $snapshots.Add([pscustomobject]@{
            path = $entry.path
            head = $entry.head
            branch = $entry.branch
            detached = [bool] $entry.detached
            exists = $exists
            inspectionResult = $inspectionResult
            inspectionError = $inspectionError
            mismatchCodes = @($mismatchCodes)
            dirtyEntries = if ($inspectionResult -in @('pass', 'mismatch')) { $statusLines.Count } else { $null }
        })
    }
    return @($snapshots)
}

function Get-CurrentCheckout {
    param([Parameter(Mandatory = $true)] [string] $Baseline)

    $branchOutput = @(Invoke-GitRead -Arguments @('branch', '--show-current'))
    $branch = if ($branchOutput.Count -gt 0) { ([string] $branchOutput[0]).Trim() } else { '' }
    $detached = [string]::IsNullOrWhiteSpace($branch)
    $head = (Invoke-GitRead -Arguments @('rev-parse', 'HEAD') | Select-Object -First 1).Trim()
    $statusLines = @(Invoke-GitRead -Arguments @('status', '--porcelain=v1', '--untracked-files=all'))
    $upstream = ''
    if (-not $detached) {
        $upstreamOutput = @(Invoke-GitRead -Arguments @('for-each-ref', '--format=%(upstream:short)', "refs/heads/$branch"))
        if ($upstreamOutput.Count -gt 0) {
            $upstream = $upstreamOutput[0].Trim()
        }
    }
    $ahead = $null
    $behind = $null
    if ($upstream) {
        $counts = (Invoke-GitRead -Arguments @('rev-list', '--left-right', '--count', "$upstream...HEAD") | Select-Object -First 1) -split '\s+'
        if ($counts.Count -ge 2) {
            $behind = [int] $counts[0]
            $ahead = [int] $counts[1]
        }
    }

    $mismatchCodes = @()
    if ($detached) {
        $mismatchCodes = @('unexpected-detached')
    }

    return [pscustomobject]@{
        root = $repoRoot
        branch = $branch
        detached = $detached
        head = $head
        upstream = $upstream
        ahead = $ahead
        behind = $behind
        dirtyEntries = $statusLines.Count
        baselineRef = $Baseline
        inspectionResult = if ($detached) { 'mismatch' } else { 'pass' }
        mismatchCodes = $mismatchCodes
    }
}

$tolerantScanConflicts = [System.Collections.Generic.List[object]]::new()
$conflictWarningPattern = '^Conflicting copies share the latest updated_at for workflow event (.+)$'

function Get-VisibleEvents {
    # Tolerant scans warn per conflicting event id and keep one copy; capture those
    # warnings so Resume can repeat the total after the scroll-back is gone.
    $scanWarnings = @()
    $scannedEvents = @()

    if ($Action -eq 'Resume') {
        $scannedEvents = @(& $eventScanner -AllRefs -WorkingTree -ContinueOnError -WarningVariable scanWarnings)
    }
    elseif ($Action -eq 'Validate') {
        $scannedEvents = @(& $eventScanner -AllRefs -WorkingTree)
    }
    elseif ($AllRefs) {
        $scannedEvents = @(& $eventScanner -AllRefs -WorkingTree -ContinueOnError -WarningVariable scanWarnings)
    }
    else {
        $scannedEvents = @(& $eventScanner -WorkingTree)
    }

    foreach ($scanWarning in @($scanWarnings)) {
        $match = [regex]::Match(([string] $scanWarning), $conflictWarningPattern)
        if ($match.Success) {
            $tolerantScanConflicts.Add([pscustomobject]@{
                eventId = $match.Groups[1].Value.Trim()
                warning = [string] $scanWarning
            })
        }
    }

    return $scannedEvents
}

function Get-PendingEventSummary {
    param([AllowEmptyCollection()] [object[]] $Events = @())

    $items = @(
        $Events |
            Where-Object { $_.status -notin @('integrated', 'rejected') } |
            ForEach-Object {
                [pscustomobject]@{
                    eventId = $_.eventId
                    eventType = $_.eventType
                    status = $_.status
                    sourceScope = $_.sourceScope
                    sourceId = $_.sourceId
                    summary = $_.summary
                    affectedScopes = @($_.affectedScopes)
                    refs = @($_.refs)
                }
            }
    )

    return [pscustomobject]@{
        count = $items.Count
        items = $items
    }
}

function Get-SharedLayerCopyFindings {
    # A project worktree reads the shared layer live from the main checkout. Any
    # committed copy of a shared tree or shared root document inside a project
    # branch is a violation no matter how fresh the content is: copies drift by
    # design. AGENTS.md/README.md must survive as marked redirect stubs.
    param([AllowEmptyCollection()] [object[]] $Worktrees = @())

    $findings = [System.Collections.Generic.List[object]]::new()
    $checked = 0
    foreach ($worktree in $Worktrees) {
        # The integration checkout authors the shared layer; it holds no copy.
        # Detached or uninspectable worktrees are reported by the coverage contract.
        if ($worktree.branch -eq 'main' -or [string]::IsNullOrWhiteSpace([string] $worktree.branch)) { continue }
        if ($worktree.inspectionResult -ne 'pass') { continue }
        if (-not $worktree.exists) { continue }
        $checked++

        # Committed-tree listing only: a local uncommitted edit is never
        # mistaken for a carried copy.
        $copiedPaths = @(
            Invoke-GitRead -Arguments (@('ls-tree', '-r', '--name-only', 'HEAD', '--') + $sharedLayerForbiddenTrees + $sharedLayerForbiddenRootFiles) -WorkingDirectory $worktree.path |
                Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
        )

        $stubMissing = [System.Collections.Generic.List[string]]::new()
        foreach ($stubFile in $sharedLayerStubFiles) {
            $stubListed = @(Invoke-GitRead -Arguments @('ls-tree', '--name-only', 'HEAD', '--', $stubFile) -WorkingDirectory $worktree.path)
            if ($stubListed.Count -eq 0) {
                $stubMissing.Add($stubFile)
                continue
            }
            $stubContent = (Invoke-GitRead -Arguments @('show', "HEAD:${stubFile}") -WorkingDirectory $worktree.path) -join "`n"
            if ($stubContent -notmatch [regex]::Escape($sharedLayerStubMarker)) {
                $stubMissing.Add($stubFile)
            }
        }

        if ($copiedPaths.Count -eq 0 -and $stubMissing.Count -eq 0) { continue }

        $findings.Add([pscustomobject]@{
            path = $worktree.path
            branch = $worktree.branch
            head = $worktree.head
            worktreeRole = 'unclassified-worktree'
            copyPathCount = $copiedPaths.Count
            copiedPaths = @($copiedPaths | Select-Object -First 20)
            truncated = $copiedPaths.Count -gt 20
            stubMissing = @($stubMissing)
            remediation = 'Delete the carried copy and keep only marked AGENTS.md/README.md stubs; read the shared layer live from the main checkout (LOCALIZATION_MAIN_ROOT).'
        })
    }

    return [pscustomobject]@{
        checkedWorktreeCount = $checked
        copyPresentCount = $findings.Count
        findings = @($findings)
    }
}


function Write-Result {
    param([Parameter(Mandatory = $true)] [object] $Value)

    if ($AsJson) {
        $Value | ConvertTo-Json -Depth 10
    }
    else {
        $Value
    }
}

$resolvedBaseline = Resolve-BaselineRef

if ($Action -eq 'Publish') {
    foreach ($requiredValue in @(
        [pscustomobject]@{ name = 'SourceId'; value = $SourceId },
        [pscustomobject]@{ name = 'SourceSlug'; value = $SourceSlug },
        [pscustomobject]@{ name = 'EventSlug'; value = $EventSlug },
        [pscustomobject]@{ name = 'Summary'; value = $Summary }
    )) {
        if ([string]::IsNullOrWhiteSpace([string] $requiredValue.value)) {
            throw "$($requiredValue.name) is required for Publish."
        }
    }

    $checkout = Get-CurrentCheckout -Baseline $resolvedBaseline
    if (-not $checkout.branch) { throw 'Publish requires a named branch.' }

    $sourceSlugValue = Normalize-Slug -Value $SourceSlug
    $eventSlugValue = Normalize-Slug -Value $EventSlug
    $eventId = 'WEV-{0}-{1}-{2}-{3}' -f (Get-Date -Format 'yyyyMMdd'), $SourceScope, $sourceSlugValue, $eventSlugValue
    $recordsDirectory = Join-Path $repoRoot ($eventRecordsRelative -replace '/', [System.IO.Path]::DirectorySeparatorChar)
    $eventPath = Join-Path $recordsDirectory "$eventId.json"
    if (Test-Path -LiteralPath $eventPath) { throw "Workflow event already exists: $eventPath" }

    New-Item -ItemType Directory -Force -Path $recordsDirectory | Out-Null
    $now = (Get-Date).ToString('o')
    $affected = if ($AffectedScope.Count -gt 0) { @($AffectedScope) } else { @('{0}:{1}' -f $SourceScope, $SourceId) }
    $record = [ordered]@{
        schema_version = 1
        event_id = $eventId
        source_scope = $SourceScope
        source_id = $SourceId
        source_worktree = Split-Path -Leaf $repoRoot
        source_branch = $checkout.branch
        evidence_commit = $checkout.head
        event_type = $EventType
        created_at = $now
        updated_at = $now
        status = 'proposed'
        classification = 'untriaged'
        summary = $Summary
        evidence_paths = @($EvidencePath)
        affected_scopes = $affected
        proposed_shared_scope = @($ProposedSharedScope)
        local_adaptation = @($LocalAdaptation)
        known_counterexamples = @($KnownCounterexample)
        validation_plan = @($ValidationPlan)
        target_workflow_milestone = $TargetWorkflowMilestone
        related_events = @()
        integration_commit = ''
        task_hint = ''
        notes = ''
    }

    try {
        $record | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $eventPath -Encoding UTF8
        $validated = @(& $eventScanner -WorkingTree | Where-Object { $_.eventId -eq $eventId -and $_.ref -eq 'WORKTREE' })
        if ($validated.Count -ne 1) { throw 'Published event was not rediscovered exactly once in the working tree.' }
    }
    catch {
        if (Test-Path -LiteralPath $eventPath) { Remove-Item -LiteralPath $eventPath -Force }
        throw
    }

    Write-Result -Value ([pscustomobject]@{
        componentVersion = $componentVersion
        action = 'Publish'
        result = 'created-local-event'
        eventId = $eventId
        path = $eventPath.Substring($repoRoot.Length).TrimStart('\', '/') -replace '\\', '/'
        staged = $false
        committed = $false
        pushed = $false
        event = $validated[0]
    })
    exit 0
}

$checkout = Get-CurrentCheckout -Baseline $resolvedBaseline
$worktrees = @(Get-WorktreeSnapshot)
$sharedLayerCopies = Get-SharedLayerCopyFindings -Worktrees $worktrees
$events = @(Get-VisibleEvents)

if ($Action -eq 'Validate') {
    $validationMismatchCodes = [System.Collections.Generic.List[string]]::new()
    foreach ($code in @($checkout.mismatchCodes)) {
        if (-not $validationMismatchCodes.Contains($code)) { $validationMismatchCodes.Add($code) }
    }
    foreach ($worktree in $worktrees) {
        foreach ($code in @($worktree.mismatchCodes)) {
            if (-not $validationMismatchCodes.Contains($code)) { $validationMismatchCodes.Add($code) }
        }
    }

    # A project worktree can be spotless and still carry its own copy of the
    # shared layer. Copies drift by design: the shared layer is read live from
    # the main checkout, so any carried copy is a real mismatch.
    if ($sharedLayerCopies.copyPresentCount -gt 0 -and -not $validationMismatchCodes.Contains('shared-copy-present')) {
        $validationMismatchCodes.Add('shared-copy-present')
    }

    # A registered worktree that cannot be inspected is skipped by the pass/fail
    # contract, so report it explicitly instead of letting a partial pass stand.
    $uncovered = @(
        $worktrees |
            Where-Object { $_.inspectionResult -in @('missing', 'failed') } |
            ForEach-Object {
                [pscustomobject]@{
                    project = if ([string]::IsNullOrWhiteSpace([string] $_.branch)) { 'detached' } else { $_.branch }
                    path = $_.path
                    head = $_.head
                    reason = if ($_.inspectionResult -eq 'missing') { 'worktree-path-missing' } else { 'worktree-inspection-failed' }
                    detail = [string] $_.inspectionError
                }
            }
    )

    Write-Result -Value ([pscustomobject]@{
        componentVersion = $componentVersion
        action = 'Validate'
        result = if ($validationMismatchCodes.Count -eq 0) { 'pass' } else { 'fail' }
        checkout = $checkout
        worktreeCount = $worktrees.Count
        uncovered_count = $uncovered.Count
        uncovered = $uncovered
        eventCount = $events.Count
        sharedCopyCheckedWorktreeCount = $sharedLayerCopies.checkedWorktreeCount
        sharedCopyPresentCount = $sharedLayerCopies.copyPresentCount
        sharedCopyPresent = $sharedLayerCopies.findings
        mismatchCodes = @($validationMismatchCodes)
    })

    if ($sharedLayerCopies.copyPresentCount -gt 0) {
        $copyDetail = @(
            "$($sharedLayerCopies.copyPresentCount) project worktree(s) still carry a copy of the shared layer."
            'The shared layer lives only in the main checkout; project worktrees read it live and keep no copy.'
        )
        foreach ($entry in @($sharedLayerCopies.findings)) {
            $copyDetail += "- $($entry.path) [$($entry.branch)] copiedPaths=$($entry.copyPathCount) stubMissing=$($entry.stubMissing.Count)"
            foreach ($copiedPath in @($entry.copiedPaths)) { $copyDetail += "    $copiedPath" }
            if ($entry.truncated) { $copyDetail += '    ... (list truncated; rerun with -AsJson for the same first 20 entries)' }
            foreach ($stub in @($entry.stubMissing)) { $copyDetail += "    stub missing or unmarked: $stub" }
        }
        $copyDetail += 'Remove the copy (keep marked AGENTS.md/README.md redirect stubs), then rerun Validate.'
        Write-ControlAlertBlock -Heading 'SHARED LAYER COPY PRESENT IN PROJECT WORKTREE' -Detail $copyDetail
    }

    if ($uncovered.Count -gt 0) {
        $uncoveredDetail = @(
            "result=$(if ($validationMismatchCodes.Count -eq 0) { 'pass' } else { 'fail' }) with $($uncovered.Count) registered worktree(s) never inspected: this result does not cover them."
        )
        foreach ($entry in $uncovered) {
            $detailLine = @(([string] $entry.detail -split "`r?`n") | Where-Object { $_.Trim() } | Select-Object -First 1)
            $suffix = if ($detailLine.Count -gt 0) { " detail=$($detailLine[0])" } else { '' }
            $uncoveredDetail += "- $($entry.path) [$($entry.project)] reason=$($entry.reason)$suffix"
        }
        $uncoveredDetail += 'Fix the worktree path or prune the stale registration (git worktree prune), then rerun Validate.'
        Write-ControlAlertBlock -Heading 'VALIDATE COVERAGE INCOMPLETE' -Detail $uncoveredDetail
    }
    exit 0
}

$baselineCommit = (Invoke-GitRead -Arguments @('rev-parse', "$resolvedBaseline^{commit}") | Select-Object -First 1).Trim()
$pendingEventSummary = Get-PendingEventSummary -Events $events

if ($Action -eq 'Resume') {
    $scanConflicts = @($tolerantScanConflicts)

    Write-Result -Value ([pscustomobject]@{
        componentVersion = $componentVersion
        action = 'Resume'
        generatedAt = (Get-Date).ToString('o')
        acceptedBaseline = [pscustomobject]@{
            ref = $resolvedBaseline
            commit = $baselineCommit
        }
        checkout = $checkout
        worktrees = $worktrees
        pendingEventSummary = $pendingEventSummary
        conflict_count = $scanConflicts.Count
        sharedCopyPresentCount = $sharedLayerCopies.copyPresentCount
        sharedCopyPresentInCheckout = @($sharedLayerCopies.findings | Where-Object { (([string] $_.path) -replace '\\', '/') -ieq (([string] $checkout.root) -replace '\\', '/') }).Count -gt 0
        mustAsk = $mustAskGates
        resumeRule = 'Repository contracts and Git facts override stale task or IDE memory.'
    })

    if ($scanConflicts.Count -gt 0) {
        $conflictDetail = @(
            "$($scanConflicts.Count) workflow event(s) have conflicting copies that share the latest updated_at."
            'The tolerant scan warned per event and silently selected one copy; the ids are repeated here.'
        )
        foreach ($conflict in $scanConflicts) {
            $conflictDetail += "- $($conflict.eventId)"
        }
        $conflictDetail += 'Keep one canonical copy per event id, or rerun without -ContinueOnError to make the conflict fatal.'
        Write-ControlAlertBlock -Heading 'RESUME EVENT CONFLICTS (tolerant scan)' -Detail $conflictDetail
    }
    exit 0
}

Write-Result -Value ([pscustomobject]@{
    componentVersion = $componentVersion
    action = $Action
    generatedAt = (Get-Date).ToString('o')
    acceptedBaseline = [pscustomobject]@{
        ref = $resolvedBaseline
        commit = $baselineCommit
    }
    checkout = $checkout
    worktrees = $worktrees
    events = $events
    pendingEventSummary = $pendingEventSummary
    mustAsk = $mustAskGates
    resumeRule = 'Repository contracts and Git facts override stale task or IDE memory.'
})
