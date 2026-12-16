param(
    [string] $DeclaredBranch,
    [string] $ExpectedWorktreeRoot,
    [string] $TaskBoundRoot,
    [string] $RepoRoot,
    [switch] $RequireClean,
    [switch] $AsJson
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$Utf8 = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = $Utf8
$OutputEncoding = $Utf8
$ContextRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$EffectiveRoot = if ($RepoRoot) { (Resolve-Path -LiteralPath $RepoRoot).Path } else { $ContextRoot }

function Invoke-Git {
    param([Parameter(Mandatory = $true)] [string[]] $Arguments)

    $startInfo = [System.Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = 'git'
    $startInfo.Arguments = ((@('-C', $EffectiveRoot) + $Arguments) | ForEach-Object { '"{0}"' -f ($_ -replace '"', '\"') }) -join ' '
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

$root = (Invoke-Git -Arguments @('rev-parse', '--show-toplevel') | Select-Object -First 1).Trim()
$gitDirValue = (Invoke-Git -Arguments @('rev-parse', '--git-dir') | Select-Object -First 1).Trim()
$gitCommonDirValue = (Invoke-Git -Arguments @('rev-parse', '--git-common-dir') | Select-Object -First 1).Trim()
$branchOutput = @(Invoke-Git -Arguments @('branch', '--show-current'))
$actualBranch = if ($branchOutput.Count -gt 0) { ([string] $branchOutput[0]).Trim() } else { '' }
$detached = [string]::IsNullOrWhiteSpace($actualBranch)
$statusLines = @(Invoke-Git -Arguments @('status', '--porcelain=v1', '--untracked-files=all'))
$worktreeLines = @(Invoke-Git -Arguments @('worktree', 'list', '--porcelain'))
$worktreeCount = @($worktreeLines | Where-Object { $_ -like 'worktree *' }).Count

function Resolve-GitPath {
    param([Parameter(Mandatory = $true)] [string] $Value)

    if ([System.IO.Path]::IsPathRooted($Value)) {
        return [System.IO.Path]::GetFullPath($Value).TrimEnd('\', '/')
    }
    return [System.IO.Path]::GetFullPath((Join-Path $root $Value)).TrimEnd('\', '/')
}

$gitDir = Resolve-GitPath -Value $gitDirValue
$gitCommonDir = Resolve-GitPath -Value $gitCommonDirValue
$usesSharedGitMetadata = -not $gitDir.Equals($gitCommonDir, [System.StringComparison]::OrdinalIgnoreCase)

$upstream = ''
if (-not $detached) {
    $upstreamOutput = @(Invoke-Git -Arguments @('for-each-ref', '--format=%(upstream:short)', "refs/heads/$actualBranch"))
    if ($upstreamOutput.Count -gt 0) {
        $upstream = $upstreamOutput[0].Trim()
    }
}

$ahead = $null
$behind = $null
if ($upstream) {
    $counts = (Invoke-Git -Arguments @('rev-list', '--left-right', '--count', "$upstream...HEAD") | Select-Object -First 1) -split '\s+'
    if ($counts.Count -ge 2) {
        $behind = [int] $counts[0]
        $ahead = [int] $counts[1]
    }
}

$problems = [System.Collections.Generic.List[string]]::new()
$mismatchCodes = [System.Collections.Generic.List[string]]::new()
$actualRoot = [System.IO.Path]::GetFullPath($root).TrimEnd('\', '/')

if ($detached) {
    $mismatchCodes.Add('unexpected-detached')
    $problems.Add('Current checkout is unexpectedly detached.')
}

if ($DeclaredBranch -and -not $actualBranch.Equals($DeclaredBranch, [System.StringComparison]::OrdinalIgnoreCase)) {
    $mismatchCodes.Add('declared-branch-mismatch')
    $problems.Add("Declared branch '$DeclaredBranch' does not match actual branch '$actualBranch'.")
}

if ($ExpectedWorktreeRoot) {
    $expected = [System.IO.Path]::GetFullPath($ExpectedWorktreeRoot).TrimEnd('\', '/')
    if (-not $actualRoot.Equals($expected, [System.StringComparison]::OrdinalIgnoreCase)) {
        $mismatchCodes.Add('worktree-root-mismatch')
        $problems.Add("Expected worktree root '$expected' does not match actual root '$actualRoot'.")
    }
}

$taskBindingMatches = $null
if ($TaskBoundRoot) {
    $taskBound = [System.IO.Path]::GetFullPath($TaskBoundRoot).TrimEnd('\', '/')
    $taskBindingMatches = $actualRoot.Equals($taskBound, [System.StringComparison]::OrdinalIgnoreCase)
    if (-not $taskBindingMatches) {
        $mismatchCodes.Add('task-root-mismatch')
        $problems.Add("Task-bound root '$taskBound' does not match actual Git worktree root '$actualRoot'. Running a command with an explicit workdir does not rebind the task.")
    }
}

if ($RequireClean -and $statusLines.Count -gt 0) {
    $mismatchCodes.Add('dirty-worktree')
    $problems.Add("Worktree is not clean; $($statusLines.Count) status entries found.")
}

$resultObject = [pscustomobject]@{
    root = $root
    gitDir = $gitDir
    gitCommonDir = $gitCommonDir
    usesSharedGitMetadata = $usesSharedGitMetadata
    actualBranch = $actualBranch
    detached = $detached
    declaredBranch = $DeclaredBranch
    expectedWorktreeRoot = if ($ExpectedWorktreeRoot) { [System.IO.Path]::GetFullPath($ExpectedWorktreeRoot).TrimEnd('\', '/') } else { $null }
    taskBoundRoot = if ($TaskBoundRoot) { [System.IO.Path]::GetFullPath($TaskBoundRoot).TrimEnd('\', '/') } else { $null }
    taskBindingMatches = $taskBindingMatches
    upstream = $upstream
    ahead = $ahead
    behind = $behind
    dirtyEntries = $statusLines.Count
    worktreeCount = $worktreeCount
    result = if ($problems.Count -eq 0) { 'pass' } else { 'fail' }
    mismatchCodes = @($mismatchCodes)
    problems = @($problems)
}

if ($AsJson) {
    $resultObject | ConvertTo-Json -Depth 6
}
else {
    $resultObject
}

if ($problems.Count -gt 0) {
    exit 1
}
