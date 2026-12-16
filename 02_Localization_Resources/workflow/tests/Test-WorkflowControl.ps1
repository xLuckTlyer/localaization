Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

$workflowDir = Split-Path -Parent $PSScriptRoot
$control = Join-Path $workflowDir 'Invoke-WorkflowControl.ps1'
$worktreeContext = Join-Path (Split-Path -Parent $workflowDir) 'git\Test-WorktreeContext.ps1'
$scanner = Join-Path $workflowDir 'Get-WorkflowEvents.ps1'
$testRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("localization_control_tests_" + [guid]::NewGuid().ToString('N'))
$projectRoot = "$testRoot-project"
$detachedRoot = "$testRoot-detached"
$uncoveredRoot = "$testRoot-uncovered"
$projectBranch = 'codex/game-alpha-with-a-deliberately-long-name-for-windows-ref-event-recovery'

function Assert-True {
    param([bool] $Condition, [string] $Message)
    if (-not $Condition) { throw $Message }
}

function Invoke-TestGit {
    param(
        [Parameter(Mandatory = $true)] [string[]] $Arguments,
        [string] $WorkingDirectory = $testRoot
    )
    & git -C $WorkingDirectory @Arguments | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments -join ' ') failed with code $LASTEXITCODE"
    }
}

function Add-IntegratedFixtureEvent {
    param(
        [Parameter(Mandatory = $true)] [string] $EventId,
        [Parameter(Mandatory = $true)] [string] $EventType,
        [Parameter(Mandatory = $true)] [string] $IntegrationCommit,
        [string[]] $AffectedScope = @('workflow:all-worktrees')
    )

    $relativePath = "02_Localization_Resources/workflow/workflow_events/records/$EventId.json"
    $eventFile = Join-Path $testRoot ($relativePath -replace '/', [System.IO.Path]::DirectorySeparatorChar)
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $eventFile) | Out-Null
    $record = [ordered]@{
        schema_version = 1
        event_id = $EventId
        source_scope = 'workflow'
        source_id = 'WorkflowFixture'
        source_worktree = 'fixture-main'
        source_branch = 'main'
        evidence_commit = $IntegrationCommit
        event_type = $EventType
        created_at = '2026-07-10T02:00:00+08:00'
        updated_at = '2026-07-10T02:00:00+08:00'
        status = 'integrated'
        classification = 'shared-core'
        summary = "Integrated $EventType fixture."
        evidence_paths = @('BASELINE.md')
        affected_scopes = @($AffectedScope)
        proposed_shared_scope = @('02_Localization_Resources/workflow/')
        local_adaptation = @('Project adaptation must be reviewed locally.')
        known_counterexamples = @()
        validation_plan = @('Run project regression after the shared update.')
        target_workflow_milestone = 'fixture-integration'
        related_events = @()
        integration_commit = $IntegrationCommit
        task_hint = ''
        notes = ''
    }
    [System.IO.File]::WriteAllText($eventFile, ($record | ConvertTo-Json -Depth 8), [System.Text.UTF8Encoding]::new($false))
    Invoke-TestGit -Arguments @('add', $relativePath)
}

New-Item -ItemType Directory -Force -Path $testRoot | Out-Null

try {
    Invoke-TestGit -Arguments @('init', '--initial-branch=main')
    Invoke-TestGit -Arguments @('config', 'user.name', 'Workflow Test')
    Invoke-TestGit -Arguments @('config', 'user.email', 'workflow-test@example.invalid')
    Invoke-TestGit -Arguments @('config', 'commit.gpgsign', 'false')
    $emptyExcludesFile = Join-Path $testRoot '.empty-gitignore'
    [System.IO.File]::WriteAllText($emptyExcludesFile, '')
    Invoke-TestGit -Arguments @('config', 'core.excludesFile', $emptyExcludesFile)

    Set-Content -LiteralPath (Join-Path $testRoot 'README.md') -Value 'fixture' -Encoding UTF8
    Invoke-TestGit -Arguments @('add', 'README.md', '.empty-gitignore')
    Invoke-TestGit -Arguments @('commit', '-m', 'fixture base')
    Invoke-TestGit -Arguments @('worktree', 'add', '-b', $projectBranch, $projectRoot, 'main')

    Push-Location $projectRoot
    try {
        $published = & $control -Action Publish `
            -BaselineRef main `
            -SourceScope game `
            -SourceId 'Alpha Game' `
            -SourceSlug 'alpha' `
            -EventType shared-change `
            -EventSlug 'renpy-parser' `
            -Summary 'Reusable RenPy parser candidate.' `
            -EvidencePath 'README.md' `
            -AffectedScope 'game:beta' `
            -ProposedSharedScope '02_Localization_Resources/renpy/' `
            -LocalAdaptation 'Keep Alpha path mapping local.' `
            -ValidationPlan 'Run synthetic fixture tests.' `
            -TargetWorkflowMilestone 'renpy-parser-v1'

        Assert-True ($published.result -eq 'created-local-event') 'Publish should create a local workflow event.'
        Assert-True ($published.componentVersion -eq 5) 'Publish should expose component contract version 5.'
        Assert-True (-not $published.committed) 'Publish must not commit the event.'
        $eventPath = Join-Path $projectRoot $published.path
        Assert-True (Test-Path -LiteralPath $eventPath) 'Published event file is missing.'
        $fixedUpdatedAt = '2026-07-10T01:02:03.1234567+08:00'
        $utf8Summary = -join @([char] 0x4E2D, [char] 0x6587, [char] 0x3002)
        $publishedRecord = [System.IO.File]::ReadAllText($eventPath, [System.Text.Encoding]::UTF8) | ConvertFrom-Json
        $publishedRecord.updated_at = $fixedUpdatedAt
        $publishedRecord.summary = $utf8Summary
        $eventJson = $publishedRecord | ConvertTo-Json -Depth 8
        [System.IO.File]::WriteAllText($eventPath, $eventJson, [System.Text.UTF8Encoding]::new($false))

        $workingEvents = @(& $scanner -WorkingTree)
        Assert-True ($workingEvents.Count -eq 1) 'WorkingTree scan should find the published event.'
        Assert-True ($workingEvents[0].sourceScope -eq 'game') 'Published event source scope is incorrect.'
        Assert-True ($workingEvents[0].summary -eq $utf8Summary) 'WorkingTree scan must read BOM-free UTF-8 under Windows PowerShell 5.1.'
        Assert-True ($workingEvents[0].updatedAt -eq $fixedUpdatedAt) 'Event scanning must preserve fractional-second precision.'

        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('add', $published.path)
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('commit', '-m', 'add published workflow event fixture')

        $projectResume = & $control -Action Resume -BaselineRef main
        Assert-True ($projectResume.componentVersion -eq 5) 'Resume should expose component contract version 5.'
        Assert-True ($projectResume.pendingEventSummary.count -eq 1) 'Resume should deduplicate WORKTREE, HEAD, and branch copies of one event.'
        Assert-True ($projectResume.pendingEventSummary.items[0].refs.Count -ge 2) 'A deduplicated event summary should retain its visible refs.'
        Assert-True (@($projectResume.pendingEventSummary.items[0].affectedScopes) -contains 'game:beta') 'Pending event summaries should retain affected scope routing information.'
        Assert-True ($null -ne $projectResume.acceptedBaseline -and $null -ne $projectResume.checkout -and $null -ne $projectResume.worktrees) 'Resume should expose the accepted baseline, checkout, and worktree facts.'
        Assert-True ($null -ne $projectResume.pendingEventSummary) 'Resume should expose the pending event summary.'
        Assert-True ($null -ne $projectResume.mustAsk -and @($projectResume.mustAsk).Count -eq 4) 'Resume should expose the static must-ask gate list.'
        Assert-True (-not [string]::IsNullOrWhiteSpace([string] $projectResume.resumeRule)) 'Resume should expose the resume rule.'
        Assert-True ($projectResume.sharedCopyPresentCount -eq 1) 'Resume should report the project branch still carrying the published event record tree.'
        Assert-True ($projectResume.sharedCopyPresentInCheckout -eq $true) 'Resume should flag the current checkout when it carries a shared-layer copy.'
    }
    finally {
        Pop-Location
    }

    Push-Location $testRoot
    try {
        $resume = & $control -Action Resume -BaselineRef main
        Assert-True ($resume.worktrees.Count -eq 2) 'Resume should discover both worktrees.'
        Assert-True (@($resume.worktrees | Where-Object { $_.dirtyEntries -ne 0 }).Count -eq 0) 'Empty porcelain status output must be accepted as a clean worktree.'
        Assert-True ($resume.pendingEventSummary.count -eq 1) 'Resume should discover the event on another branch.'
        Assert-True ($resume.pendingEventSummary.items[0].eventId -like 'WEV-*-game-alpha-renpy-parser') 'Resume discovered the wrong event.'

        # Live-read migration: a project branch must not carry the shared layer.
        # The published event already served its discovery assertions, so remove
        # the carried tree and install marked redirect stubs before expecting a
        # green Validate.
        $publishedJsonText = [System.IO.File]::ReadAllText($eventPath, [System.Text.Encoding]::UTF8)
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('rm', '--quiet', $published.path)
        $stubBody = "<!-- shared-layer-live-read-stub -->`nRead the shared layer live from the main checkout.`n"
        [System.IO.File]::WriteAllText((Join-Path $projectRoot 'AGENTS.md'), $stubBody, [System.Text.UTF8Encoding]::new($false))
        [System.IO.File]::WriteAllText((Join-Path $projectRoot 'README.md'), $stubBody, [System.Text.UTF8Encoding]::new($false))
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('add', 'AGENTS.md', 'README.md')
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('commit', '-m', 'switch project branch to live-read stubs')

        $validationOutput = @(& $control -Action Validate -BaselineRef main 6>&1)
        $validationResult = @($validationOutput | Where-Object { $_ -isnot [System.Management.Automation.InformationRecord] })
        Assert-True ($validationResult.Count -eq 1) 'Validate should emit exactly one result object.'
        $validation = $validationResult[0]
        $validationNotices = @($validationOutput | Where-Object { $_ -is [System.Management.Automation.InformationRecord] } | ForEach-Object { [string] $_ })
        Assert-True ($validation.result -eq 'pass') 'Validate should pass for valid events.'
        Assert-True ($validation.componentVersion -eq 5) 'Validate should expose component contract version 5.'
        Assert-True ($validation.uncovered_count -eq 0 -and @($validation.uncovered).Count -eq 0) 'A fully inspectable worktree set should report no uncovered worktrees.'
        Assert-True ($validationNotices -contains 'baseline: main (explicit -BaselineRef)') 'Validate should state which baseline ref it selected and why.'
        Assert-True ($validation.sharedCopyPresentCount -eq 0) 'A stub-only project branch must report no carried shared-layer copy.'
        Assert-True ($validation.sharedCopyCheckedWorktreeCount -eq 1) 'Validate should count the project worktrees it checked for carried copies.'

        $status = & $control -Action Status -BaselineRef main
        Assert-True ($status.action -eq 'Status' -and $status.worktrees.Count -eq 2) 'Status should retain its read-only checkout/worktree semantics.'
        Assert-True ($status.componentVersion -eq 5) 'Status should expose component contract version 5.'

        Invoke-TestGit -Arguments @('worktree', 'add', '--detach', $detachedRoot, 'main')
        try {
            Push-Location $detachedRoot
            try {
                $detachedResume = & $control -Action Resume -BaselineRef main
                Assert-True $detachedResume.checkout.detached 'Detached current checkout should be reported without an empty-branch crash.'
                Assert-True ($detachedResume.checkout.inspectionResult -eq 'mismatch') 'Detached current checkout should be a structured mismatch.'
                Assert-True (@($detachedResume.checkout.mismatchCodes) -contains 'unexpected-detached') 'Detached current checkout should expose unexpected-detached.'
                $detachedWorktree = @($detachedResume.worktrees | Where-Object { $_.path -eq ($detachedRoot -replace '\\', '/') -or $_.path -eq $detachedRoot })
                Assert-True ($detachedWorktree.Count -eq 1 -and $detachedWorktree[0].inspectionResult -eq 'mismatch') 'Registered detached worktree should be a structured mismatch.'
                Assert-True (@($detachedWorktree[0].mismatchCodes) -contains 'unexpected-detached') 'Registered detached worktree should expose unexpected-detached.'

                $detachedValidation = & $control -Action Validate -BaselineRef main
                Assert-True ($detachedValidation.result -eq 'fail') 'Validate should fail when an unexpected detached worktree exists.'
                Assert-True (@($detachedValidation.mismatchCodes) -contains 'unexpected-detached') 'Validate should expose detached mismatch evidence.'

                $contextCommand = "& '$worktreeContext' -RepoRoot '$detachedRoot' -DeclaredBranch 'main' -ExpectedWorktreeRoot '$detachedRoot' -TaskBoundRoot '$detachedRoot' -AsJson"
                $contextJsonOutput = @(& powershell -NoProfile -ExecutionPolicy Bypass -Command $contextCommand)
                $contextExitCode = $LASTEXITCODE
                $detachedContext = ($contextJsonOutput -join "`n") | ConvertFrom-Json
                Assert-True ($contextExitCode -eq 1 -and $detachedContext.result -eq 'fail') 'Worktree context should fail structurally for detached checkout.'
                Assert-True (@($detachedContext.mismatchCodes) -contains 'unexpected-detached') 'Worktree context should expose unexpected-detached.'
            }
            finally {
                Pop-Location
            }
        }
        finally {
            Invoke-TestGit -Arguments @('worktree', 'remove', $detachedRoot, '--force')
        }

        Push-Location $projectRoot
        try {
            $rootMismatchCommand = "& '$worktreeContext' -RepoRoot '$projectRoot' -DeclaredBranch '$projectBranch' -ExpectedWorktreeRoot '$projectRoot' -TaskBoundRoot '$testRoot' -AsJson"
            $rootMismatchJsonOutput = @(& powershell -NoProfile -ExecutionPolicy Bypass -Command $rootMismatchCommand)
            $rootMismatchExitCode = $LASTEXITCODE
            $rootMismatchContext = ($rootMismatchJsonOutput -join "`n") | ConvertFrom-Json
            Assert-True ($rootMismatchExitCode -eq 1 -and @($rootMismatchContext.mismatchCodes) -contains 'task-root-mismatch') 'Task/root mismatch should be a structured fail result.'
        }
        finally {
            Pop-Location
        }


        # A project worktree can be spotless and still carry its own copy of a
        # shared-layer file. That must fail Validate as shared-copy-present no
        # matter how fresh the copy is; a stub-only branch must not be flagged.
        $sharedFixtureRelative = '02_Localization_Resources/workflow/SHARED_FIXTURE.md'
        $projectFixturePath = Join-Path $projectRoot ($sharedFixtureRelative -replace '/', [System.IO.Path]::DirectorySeparatorChar)
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $projectFixturePath) | Out-Null
        [System.IO.File]::WriteAllText($projectFixturePath, "carried copy`n", [System.Text.UTF8Encoding]::new($false))
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('add', $sharedFixtureRelative)
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('commit', '-m', 'carry a shared layer copy')

        $copyOutput = @(& $control -Action Validate -BaselineRef main 6>&1)
        $copyResult = @($copyOutput | Where-Object { $_ -isnot [System.Management.Automation.InformationRecord] })
        Assert-True ($copyResult.Count -eq 1) 'Validate should still emit exactly one result object with a carried copy.'
        $copyValidation = $copyResult[0]
        $copyNotices = @($copyOutput | Where-Object { $_ -is [System.Management.Automation.InformationRecord] } | ForEach-Object { [string] $_ })
        Assert-True ($copyValidation.result -eq 'fail') 'A carried shared-layer copy must fail Validate.'
        Assert-True (@($copyValidation.mismatchCodes) -contains 'shared-copy-present') 'Validate should expose shared-copy-present evidence.'
        Assert-True ($copyValidation.sharedCopyPresentCount -eq 1) 'Validate should count the worktree carrying a copy.'
        $copyEntry = @($copyValidation.sharedCopyPresent)[0]
        Assert-True ($copyEntry.branch -eq $projectBranch) 'Copy-present entries should name the affected branch.'
        Assert-True (@($copyEntry.copiedPaths) -contains $sharedFixtureRelative) 'Copy entries should list the carried shared-layer path.'
        Assert-True (-not $copyEntry.truncated) 'A small carried set must not be reported as truncated.'
        Assert-True ($copyEntry.stubMissing.Count -eq 0) 'Marked stubs must not be reported while only the copy is wrong.'
        Assert-True (@($copyNotices | ForEach-Object { $_.Trim() }) -contains 'SHARED LAYER COPY PRESENT IN PROJECT WORKTREE') 'Validate should print a conspicuous copy-present block.'

        # Dropping the copy restores green; a local uncommitted edit of a project
        # file must never be mistaken for a carried copy (committed-tree check).
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('rm', '--quiet', $sharedFixtureRelative)
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('commit', '-m', 'drop the carried copy')
        Add-Content -LiteralPath (Join-Path $projectRoot 'README.md') -Value 'scratch note' -Encoding UTF8

        $cleanOutput = @(& $control -Action Validate -BaselineRef main 6>&1)
        $cleanValidation = @($cleanOutput | Where-Object { $_ -isnot [System.Management.Automation.InformationRecord] })[0]
        Assert-True ($cleanValidation.result -eq 'pass') 'A stub-only branch with uncommitted local edits must pass.'
        Assert-True ($cleanValidation.sharedCopyPresentCount -eq 0) 'Uncommitted edits must not be reported as a carried copy.'
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('checkout', '--', 'README.md')

        # A root document stub that lost its marker counts as a carried copy.
        [System.IO.File]::WriteAllText((Join-Path $projectRoot 'AGENTS.md'), "full local copy`n", [System.Text.UTF8Encoding]::new($false))
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('add', 'AGENTS.md')
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('commit', '-m', 'replace stub with an unmarked copy')

        $stubOutput = @(& $control -Action Validate -BaselineRef main 6>&1)
        $stubValidation = @($stubOutput | Where-Object { $_ -isnot [System.Management.Automation.InformationRecord] })[0]
        Assert-True ($stubValidation.result -eq 'fail') 'An unmarked root document must fail Validate.'
        $stubEntry = @($stubValidation.sharedCopyPresent)[0]
        Assert-True (@($stubEntry.stubMissing) -contains 'AGENTS.md') 'The unmarked AGENTS.md should be reported as a missing stub.'
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('checkout', 'HEAD~1', '--', 'AGENTS.md')
        Invoke-TestGit -WorkingDirectory $projectRoot -Arguments @('commit', '-m', 'restore the marked stub')
        Set-Content -LiteralPath (Join-Path $testRoot 'BASELINE.md') -Value 'advanced' -Encoding UTF8
        Invoke-TestGit -Arguments @('add', 'BASELINE.md')
        Invoke-TestGit -Arguments @('commit', '-m', 'advance baseline')
        $integrationCommit = (& git -C $testRoot rev-parse HEAD | Select-Object -First 1).Trim()
        Add-IntegratedFixtureEvent -EventId 'WEV-20260710-workflow-shared-rules' -EventType 'shared-change' -IntegrationCommit $integrationCommit
        Add-IntegratedFixtureEvent -EventId 'WEV-20260710-workflow-safety-hotfix' -EventType 'hotfix' -IntegrationCommit $integrationCommit
        Add-IntegratedFixtureEvent -EventId 'WEV-20260710-workflow-cross-scope-blocker' -EventType 'blocker' -IntegrationCommit $integrationCommit
        Add-IntegratedFixtureEvent -EventId 'WEV-20260710-workflow-governance-update' -EventType 'governance' -IntegrationCommit $integrationCommit
        Add-IntegratedFixtureEvent -EventId 'WEV-20260710-workflow-project-hotfix' -EventType 'hotfix' -IntegrationCommit $integrationCommit -AffectedScope 'game:beta'
        Invoke-TestGit -Arguments @('commit', '-m', 'add integrated event fixtures')

        $integratedResume = & $control -Action Resume -BaselineRef main
        Assert-True ($integratedResume.pendingEventSummary.count -eq 0) 'Integrated events must not appear in the pending event summary.'
        Assert-True (-not ($integratedResume.PSObject.Properties.Name -contains 'urgentAttention')) 'Resume must not expose the retired urgentAttention ancestry signal.'
        Assert-True (-not ($integratedResume.worktrees[0].PSObject.Properties.Name -contains 'baselineRelation')) 'Worktree snapshots must not expose the retired baselineRelation sync signal.'
        Assert-True (-not ($integratedResume.worktrees[0].PSObject.Properties.Name -contains 'syncGate')) 'Worktree snapshots must not expose the retired syncGate signal.'

        $statusAfterFixtures = & $control -Action Status -BaselineRef main
        foreach ($retiredField in @('integratedEventBaselines', 'worktreeEventStates', 'sharedUpdateAttention', 'attentionSummary', 'syncCandidates')) {
            Assert-True (-not ($statusAfterFixtures.PSObject.Properties.Name -contains $retiredField)) "Status must not expose the retired incorporation field $retiredField."
        }

        $syncPlanRejected = $false
        try { $null = & $control -Action SyncPlan -BaselineRef main } catch { $syncPlanRejected = $true }
        Assert-True $syncPlanRejected 'The retired SyncPlan action must be rejected by the parameter contract.'

        # A registered worktree whose path disappeared must be surfaced, not skipped.
        Invoke-TestGit -Arguments @('worktree', 'add', '-b', 'codex/stale-uncovered', $uncoveredRoot, 'main')
        Remove-Item -LiteralPath $uncoveredRoot -Recurse -Force

        $uncoveredOutput = @(& $control -Action Validate -BaselineRef main 6>&1)
        $uncoveredResult = @($uncoveredOutput | Where-Object { $_ -isnot [System.Management.Automation.InformationRecord] })
        Assert-True ($uncoveredResult.Count -eq 1) 'Validate should emit exactly one result object when a worktree is uninspectable.'
        $uncoveredValidation = $uncoveredResult[0]
        $uncoveredNotices = @($uncoveredOutput | Where-Object { $_ -is [System.Management.Automation.InformationRecord] } | ForEach-Object { [string] $_ })
        Assert-True ($uncoveredValidation.result -eq 'pass') 'A registered worktree that cannot be inspected must not silently change the pass/fail contract.'
        Assert-True ($uncoveredValidation.worktreeCount -eq 3) 'Validate should still count every registered worktree.'
        Assert-True ($uncoveredValidation.uncovered_count -eq 1) 'Validate should count registered worktrees that were never inspected.'
        $uncoveredEntry = @($uncoveredValidation.uncovered)[0]
        Assert-True ($uncoveredEntry.reason -eq 'worktree-path-missing') 'A missing worktree path should be reported as worktree-path-missing.'
        Assert-True ($uncoveredEntry.path -eq $uncoveredRoot -or $uncoveredEntry.path -eq ($uncoveredRoot -replace '\\', '/')) 'Uncovered entries should identify the registered worktree path.'
        Assert-True (@($uncoveredNotices | ForEach-Object { $_.Trim() }) -contains 'VALIDATE COVERAGE INCOMPLETE') 'Validate should print a conspicuous uncovered block.'

        Invoke-TestGit -Arguments @('switch', '-c', 'codex/conflicting-event')
        $conflictPath = Join-Path $testRoot $published.path
        New-Item -ItemType Directory -Force -Path (Split-Path -Parent $conflictPath) | Out-Null
        $conflictRecord = $publishedJsonText | ConvertFrom-Json
        $conflictRecord.summary = 'Conflicting summary with the same updated_at.'
        $conflictRecord | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $conflictPath -Encoding UTF8
        Invoke-TestGit -Arguments @('add', $published.path)
        Invoke-TestGit -Arguments @('commit', '-m', 'add conflicting event fixture')
        Invoke-TestGit -Arguments @('switch', 'main')

        # The project branch dropped its copy during the live-read switch, so the
        # original copy needs its own carrier branch to conflict against.
        Invoke-TestGit -Arguments @('switch', '-c', 'codex/conflicting-peer')
        [System.IO.File]::WriteAllText($conflictPath, $publishedJsonText, [System.Text.UTF8Encoding]::new($false))
        Invoke-TestGit -Arguments @('add', $published.path)
        Invoke-TestGit -Arguments @('commit', '-m', 'add original event copy on peer branch')
        Invoke-TestGit -Arguments @('switch', 'main')

        $conflictRejected = $false
        try {
            & $scanner -Ref @('codex/conflicting-peer', 'codex/conflicting-event') | Out-Null
        }
        catch {
            $conflictRejected = $_.Exception.Message -match 'Conflicting copies'
        }
        Assert-True $conflictRejected 'Strict event scan must reject conflicting latest copies.'

        $conflictResumeOutput = @(& $control -Action Resume -BaselineRef main 6>&1)
        $conflictResumeResult = @($conflictResumeOutput | Where-Object { $_ -isnot [System.Management.Automation.InformationRecord] })
        Assert-True ($conflictResumeResult.Count -eq 1) 'Resume should emit exactly one result object.'
        $conflictResume = $conflictResumeResult[0]
        $conflictNotices = @($conflictResumeOutput | Where-Object { $_ -is [System.Management.Automation.InformationRecord] } | ForEach-Object { [string] $_ })
        Assert-True ($conflictResume.conflict_count -eq 1) 'Resume tolerant mode should expose the conflicting event count.'
        Assert-True (@($conflictNotices | ForEach-Object { $_.Trim() }) -contains 'RESUME EVENT CONFLICTS (tolerant scan)') 'Resume tolerant mode should repeat conflicts in a conspicuous block.'
        Assert-True (@($conflictNotices | Where-Object { $_ -like '*- WEV-*' }).Count -eq 1) 'The conflict block should repeat the conflicting event id.'

        Invoke-TestGit -Arguments @('switch', '-c', 'codex/broken-event')
        $recordsDir = Join-Path $testRoot '02_Localization_Resources/workflow/workflow_events/records'
        New-Item -ItemType Directory -Force -Path $recordsDir | Out-Null
        $badPath = Join-Path $recordsDir 'WEV-20260710-other-broken-event.json'
        Set-Content -LiteralPath $badPath -Value '{ broken json' -Encoding UTF8
        Invoke-TestGit -Arguments @('add', $badPath)
        Invoke-TestGit -Arguments @('commit', '-m', 'add malformed event fixture')
        Invoke-TestGit -Arguments @('switch', 'main')

        $strictRejected = $false
        try {
            & $scanner -Ref codex/broken-event | Out-Null
        }
        catch {
            $strictRejected = $_.Exception.Message -match 'Invalid JSON'
        }
        Assert-True $strictRejected 'Strict event scan must reject malformed JSON.'

        $recoveryEvents = @(& $scanner -AllRefs -ContinueOnError -WarningAction SilentlyContinue)
        Assert-True ($recoveryEvents.Count -eq 6) 'Recovery scan should retain all valid events when another ref is malformed.'
    }
    finally {
        Pop-Location
    }

    Write-Host 'Workflow control component tests passed.'
}
finally {
    if ((Test-Path -LiteralPath $testRoot) -and (Test-Path -LiteralPath $detachedRoot)) {
        & git -C $testRoot worktree remove $detachedRoot --force 2>$null
    }
    if (Test-Path -LiteralPath $detachedRoot) {
        Remove-Item -LiteralPath $detachedRoot -Recurse -Force
    }
    if (Test-Path -LiteralPath $testRoot) {
        & git -C $testRoot worktree remove $projectRoot --force 2>$null
    }
    if (Test-Path -LiteralPath $projectRoot) {
        Remove-Item -LiteralPath $projectRoot -Recurse -Force
    }
    if (Test-Path -LiteralPath $uncoveredRoot) {
        Remove-Item -LiteralPath $uncoveredRoot -Recurse -Force
    }
    if (Test-Path -LiteralPath $testRoot) {
        & git -C $testRoot worktree prune 2>$null
    }
    if (Test-Path -LiteralPath $testRoot) {
        Remove-Item -LiteralPath $testRoot -Recurse -Force
    }
}
