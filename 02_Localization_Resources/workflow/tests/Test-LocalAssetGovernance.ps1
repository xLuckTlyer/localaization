param(
    [string] $Python = $(if ($env:LOCALIZATION_PYTHON) { $env:LOCALIZATION_PYTHON } else { (Get-Command python -ErrorAction SilentlyContinue).Source })
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($Python)) {
    throw 'No Python interpreter found: set LOCALIZATION_PYTHON or ensure python is on PATH.'
}
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$Tool = Join-Path $RepoRoot '02_Localization_Resources\workflow\tools\local_asset_governance.py'

function Assert-True {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) { throw $Message }
}

function Invoke-Governance {
    param([string[]]$Arguments)
    $Output = & $Python $Tool @Arguments 2>&1
    return [pscustomobject]@{ ExitCode = $LASTEXITCODE; Json = ([string]@($Output)[-1] | ConvertFrom-Json) }
}

Assert-True (Test-Path -LiteralPath $Tool -PathType Leaf) 'Governance tool is missing.'
& $Python -m py_compile $Tool
Assert-True ($LASTEXITCODE -eq 0) 'Governance tool py_compile failed.'

# 1. 校验仓库自带的模板 local_asset_roots.json
$Registry = Invoke-Governance @('validate-registry')
Assert-True ($Registry.ExitCode -eq 0) 'Registry validation failed.'

$PlannedWrite = Invoke-Governance @('preflight', '--project', 'sample-game', '--mode', 'write')
Assert-True ($PlannedWrite.ExitCode -eq 2) 'Planned project write was not rejected.'
Assert-True ($PlannedWrite.Json.error -match 'not writable') 'Planned project returned the wrong error.'

$Unknown = Invoke-Governance @('preflight', '--project', 'not-real', '--mode', 'read')
Assert-True ($Unknown.ExitCode -eq 2) 'Unknown project was not rejected.'
Assert-True ($Unknown.Json.error -match 'unknown project') 'Unknown project returned the wrong error.'

# 2. 纯离线临时 fixture：覆盖 canonical read/write、缺失根报错、全量递归盘点与 Windows >260 字符长路径预算
$FixtureRegistryPath = $null
$FixtureRoot = $null
$PreviousFixtureRoot = [Environment]::GetEnvironmentVariable('LPG_FIXTURE_ROOT', 'Process')
$PreviousMissingRoot = [Environment]::GetEnvironmentVariable('LPG_MISSING_ROOT', 'Process')
$PathBudgetChecks = 0
$InventoryChecks = 0

try {
    $FixtureRoot = Join-Path ([System.IO.Path]::GetTempPath()) ('lpg_' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    $ExtendedRoot = '\\?\' + $FixtureRoot
    [void][System.IO.Directory]::CreateDirectory($ExtendedRoot)
    $DeepDir = $FixtureRoot
    for ($Index = 0; $Index -lt 6; $Index++) {
        $DeepDir = Join-Path $DeepDir ('s' + ('x' * 41))
    }
    [void][System.IO.Directory]::CreateDirectory('\\?\' + $DeepDir)
    foreach ($LeafName in @('leaf_a.txt', 'leaf_b.txt', 'excluded_deep.txt')) {
        [System.IO.File]::WriteAllText('\\?\' + (Join-Path $DeepDir $LeafName), $LeafName)
    }
    $ManifestPath = Join-Path $FixtureRoot '_gov_manifest.json'
    [System.IO.File]::WriteAllText($ManifestPath, (@{ exclude = @('_gov_manifest.json', '*excluded*', '*probe*.json') } | ConvertTo-Json -Compress))

    $FixtureRegistryPath = Join-Path ([System.IO.Path]::GetTempPath()) ('lpg_registry_' + [guid]::NewGuid().ToString('N').Substring(0, 8) + '.json')
    $RegistryDocument = [ordered]@{
        schema_version = 1
        projects = @(
            [ordered]@{
                project_id = 'canonical-fixture'
                project_path = 'SampleCanonical'
                root_locator = [ordered]@{ type = 'environment'; environment = 'LPG_FIXTURE_ROOT' }
                roles = [ordered]@{ workspace = 'rw' }
                migration_state = 'canonical'
                allowed_writers = @('fixture')
                owner = 'fixture'
                adapter = 'env'
                root_label = 'canonical long-path fixture'
                inventory_manifest = '_gov_manifest.json'
            },
            [ordered]@{
                project_id = 'missing-root-fixture'
                project_path = 'SampleMissing'
                root_locator = [ordered]@{ type = 'environment'; environment = 'LPG_MISSING_ROOT' }
                roles = [ordered]@{ workspace = 'ro' }
                migration_state = 'observe-only'
                allowed_writers = @('fixture')
                owner = 'fixture'
                adapter = 'env'
                root_label = 'missing root fixture'
            }
        )
    }
    [System.IO.File]::WriteAllText($FixtureRegistryPath, ($RegistryDocument | ConvertTo-Json -Depth 8))
    $env:LPG_FIXTURE_ROOT = $FixtureRoot
    $env:LPG_MISSING_ROOT = Join-Path ([System.IO.Path]::GetTempPath()) ('nonexistent_' + [guid]::NewGuid().ToString('N'))

    $CanRead = Invoke-Governance @('--registry', $FixtureRegistryPath, 'preflight', '--project', 'canonical-fixture', '--mode', 'read')
    Assert-True ($CanRead.ExitCode -eq 0) 'Canonical read preflight failed.'
    $CanWrite = Invoke-Governance @('--registry', $FixtureRegistryPath, 'preflight', '--project', 'canonical-fixture', '--mode', 'write')
    Assert-True ($CanWrite.ExitCode -eq 0) 'Canonical write preflight failed.'

    $MissingProbe = Join-Path ([System.IO.Path]::GetTempPath()) 'inv_probe_missing.json'
    $MissingInv = Invoke-Governance @('--registry', $FixtureRegistryPath, 'inventory', '--project', 'missing-root-fixture', '--output', $MissingProbe)
    Assert-True ($MissingInv.ExitCode -eq 2 -and $MissingInv.Json.ok -eq $false) 'Missing canonical root did not fail loudly.'
    $InventoryChecks += 3

    $FixtureProbe = Join-Path $FixtureRoot 'probe_root.json'
    $FixtureInventory = Invoke-Governance @('--registry', $FixtureRegistryPath, 'inventory', '--project', 'canonical-fixture', '--output', $FixtureProbe)
    Assert-True ($FixtureInventory.ExitCode -eq 0 -and $FixtureInventory.Json.ok -eq $true) "Deep inventory failed: $($FixtureInventory.Json.error)"
    Assert-True ([int]$FixtureInventory.Json.file_count -eq 2) 'Deep inventory did not count exactly the two non-excluded leaves.'
    $FixtureDocument = Get-Content -LiteralPath $FixtureProbe -Raw | ConvertFrom-Json
    $FixtureLeaves = @($FixtureDocument.files | Where-Object { $_.path -like '*leaf_*.txt' })
    Assert-True ($FixtureLeaves.Count -eq 2) 'Deep inventory did not record both deep leaves.'
    Assert-True (@($FixtureLeaves | Where-Object { [string]::IsNullOrWhiteSpace([string]$_.sha256) }).Count -eq 0) 'Deep inventory left a leaf unhashed.'
    $PathBudgetChecks += 4

    $DeepProbe = Join-Path $DeepDir 'probe_deep.json'
    Assert-True ($DeepProbe.Length -gt 260) 'Deep probe path is not longer than MAX_PATH.'
    $DeepOutput = Invoke-Governance @('--registry', $FixtureRegistryPath, 'inventory', '--project', 'canonical-fixture', '--output', $DeepProbe)
    Assert-True ($DeepOutput.ExitCode -eq 0 -and [System.IO.File]::Exists('\\?\' + $DeepProbe)) 'Deep inventory output failed.'
    $PathBudgetChecks += 3

    $Budget = Invoke-Governance @('--registry', $FixtureRegistryPath, 'path-budget', '--project', 'canonical-fixture', '--limit', '1')
    Assert-True ($Budget.ExitCode -eq 0 -and $Budget.Json.ok -eq $true) "path-budget failed: $($Budget.Json.error)"
    Assert-True ([int]$Budget.Json.max_absolute_length -gt 260) 'path-budget did not report a path above MAX_PATH.'
    Assert-True ([int]$Budget.Json.over_max_path_count -ge 1) 'path-budget reported no MAX_PATH overflow.'
    Assert-True ([int]$Budget.Json.over_budget_count -ge 1) 'path-budget reported no budget overflow.'
    Assert-True (@($Budget.Json.over_budget.samples).Count -eq 1 -and $Budget.Json.over_budget.truncated -eq $true) 'path-budget --limit did not cap samples.'
    Assert-True ([int]$Budget.Json.oversized_segments.count -ge 1) 'path-budget found no oversized directory segment.'
    Assert-True ([int]$Budget.Json.file_count -eq 2) 'path-budget did not exclude probe/manifest files.'
    $PathBudgetChecks += 11
} finally {
    if ($FixtureRegistryPath) { Remove-Item -LiteralPath $FixtureRegistryPath -Force -ErrorAction SilentlyContinue }
    if ($FixtureRoot) {
        $ExtendedFixtureRoot = '\\?\' + $FixtureRoot
        if ([System.IO.Directory]::Exists($ExtendedFixtureRoot)) {
            [System.IO.Directory]::Delete($ExtendedFixtureRoot, $true)
        }
    }
    if ($null -eq $PreviousFixtureRoot) { Remove-Item Env:LPG_FIXTURE_ROOT -ErrorAction SilentlyContinue } else { $env:LPG_FIXTURE_ROOT = $PreviousFixtureRoot }
    if ($null -eq $PreviousMissingRoot) { Remove-Item Env:LPG_MISSING_ROOT -ErrorAction SilentlyContinue } else { $env:LPG_MISSING_ROOT = $PreviousMissingRoot }
}

[ordered]@{
    ok = $true
    project_count = $Registry.Json.project_count
    negative_cases = 2
    inventory_checks = $InventoryChecks
    path_budget_checks = $PathBudgetChecks
} | ConvertTo-Json -Compress
