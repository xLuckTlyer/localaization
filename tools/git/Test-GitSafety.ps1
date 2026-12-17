param(
    [switch] $ShowIgnored,
    [string] $RepoRoot = (Join-Path $PSScriptRoot '..\..')
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $RepoRoot).Path

function Invoke-Git {
    param([string[]] $Arguments)
    & git -C $root @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments[0]) exited with code $LASTEXITCODE"
    }
}

Write-Host '== Git status candidates =='
Invoke-Git @('status', '--short', '--untracked-files=all')
if ($ShowIgnored) {
    Write-Host '== Ignored sample =='
    Invoke-Git @('status', '--ignored', '--short') | Select-Object -First 160
}

Write-Host '== Secret pattern scan (staged diff only) =='
$patterns = @(
    'sk-[A-Za-z0-9_-]{16,}',
    'Bearer [A-Za-z0-9_\-\.]{20,}',
    'API_KEY\s*=\s*[''"][^''"]+[''"]',
    'SECRET\s*=\s*[''"][^''"]+[''"]',
    'TOKEN\s*=\s*[''"][^''"]+[''"]'
)

# Keep filenames out of pathspec arguments, including non-ASCII names.
$hits = 0
Invoke-Git @('diff', '--cached', '--no-ext-diff', '--no-color', '-U0', '--', '.') |
    Where-Object { $_.StartsWith('+') -and -not $_.StartsWith('+++ ') } |
    Select-String -Pattern $patterns |
    ForEach-Object { $hits++ }
if ($hits -gt 0) {
    throw "$hits potential secret(s) found. Review the staged diff locally."
}
Write-Host 'No secret-like strings found in the staged diff.'
