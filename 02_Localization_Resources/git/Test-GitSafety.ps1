param(
    [switch] $ShowIgnored
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-CheckedCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string] $Exe,
        [Parameter(Mandatory = $true)]
        [string[]] $Arguments
    )

    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "$Exe exited with code $LASTEXITCODE"
    }
}

Write-Host '== Git status candidates =='
Invoke-CheckedCommand -Exe 'git' -Arguments @('status', '--short', '--untracked-files=all')

if ($ShowIgnored) {
    Write-Host ''
    Write-Host '== Ignored sample =='
    & git status --ignored --short | Select-Object -First 160
}

Write-Host ''
Write-Host '== Secret pattern scan (staged diff only) =='
$patterns = @(
    'sk-[A-Za-z0-9]{16,}',
    'Bearer [A-Za-z0-9_\-\.]{20,}',
    'API_KEY\s*=\s*[''"][^''"]+[''"]',
    'SECRET\s*=\s*[''"][^''"]+[''"]',
    'TOKEN\s*=\s*[''"][^''"]+[''"]'
)
$excludedPaths = @(
    ':(exclude)99_Unsorted_Archive/**',
    ':(exclude)01_Games/**/translation_source/**',
    ':(exclude)01_Games/**/legacy/**',
    ':(exclude)01_Games/**/archive/**',
    ':(exclude)01_Games/**/paratranz_exports/**',
    ':(exclude)01_Games/**/paratranz_export/**'
)

$stagedCount = @(& git diff --cached --name-only --diff-filter=ACMR -- . @excludedPaths).Count
if ($stagedCount -eq 0) {
    Write-Host 'No staged files to scan.'
    return
}

# Per-file git grep breaks on non-ASCII filenames (core.quotepath octal-escapes
# the name, the escaped pathspec fails to match, git exits 128). Scan the staged
# diff's added lines instead; filenames never cross an argument boundary.
$diffArgs = @('-c', 'core.quotepath=false', 'diff', '--cached', '-U0', '--', '.') + $excludedPaths
$diffLines = & git @diffArgs
$hits = @($diffLines |
    Where-Object { $_.StartsWith('+') -and -not $_.StartsWith('+++') } |
    Select-String -Pattern ($patterns -join '|'))
if ($hits.Count -gt 0) {
    $hits | ForEach-Object { Write-Host $_.Line }
    throw 'Potential secret-like strings were found in the staged diff. Review output before committing.'
}

Write-Host 'No secret-like strings found in the staged diff.'
