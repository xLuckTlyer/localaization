<#
.SYNOPSIS
    一键运行 LocaLaization 全部离线单元测试与仓库卫生守卫（零网络、零密钥）。
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\Run-AllTests.ps1
.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\Run-AllTests.ps1 -Suite Hygiene,MT
#>
param(
    [string[]]$Suite = @('All'),
    [string]$Python = 'python'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$validSuites = @('All', 'Hygiene', 'MT', 'Font', 'Unity', 'Playtest', 'Recipes', 'ParaTranz', 'Release')
$normalizedSuites = New-Object System.Collections.Generic.List[string]
foreach ($entry in $Suite) {
    foreach ($token in ($entry -split ',')) {
        $trimmed = $token.Trim()
        if (-not $trimmed) { continue }
        $matched = $validSuites | Where-Object { $_ -ieq $trimmed } | Select-Object -First 1
        if (-not $matched) {
            throw "无效的测试套件名称 '$trimmed'，可选值：$($validSuites -join ', ')"
        }
        $normalizedSuites.Add($matched)
    }
}
if ($normalizedSuites.Count -eq 0) {
    $normalizedSuites.Add('All')
}

$repoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$psExe = (Get-Process -Id $PID).Path
$runAll = $normalizedSuites -contains 'All'

$cases = @(
    @{ Group = 'Hygiene';   Name = 'repo_hygiene';        Kind = 'py';  Args = @('-B', 'tests/test_repo_hygiene.py') },
    @{ Group = 'MT';        Name = 'mt_tools';            Kind = 'py';  Args = @('-B', 'tools/mt/test_mt_tools.py') },
    @{ Group = 'MT';        Name = 'render_script';       Kind = 'py';  Args = @('-B', 'tools/mt/test_render_script.py') },
    @{ Group = 'Font';      Name = 'font_tools';          Kind = 'py';  Args = @('-B', 'tools/utils/test_font_tools.py') },
    @{ Group = 'Font';      Name = 'build_font_gallery';  Kind = 'py';  Args = @('-B', 'tools/utils/test_build_font_gallery.py') },
    @{ Group = 'Unity';     Name = 'unity_tools';         Kind = 'py';  Args = @('-B', 'tools/unity/test_unity_tools.py') },
    @{ Group = 'Playtest';  Name = 'playtest_companion';  Kind = 'py';  Args = @('-B', 'tools/utils/playtest_companion/tests/test_playtest_companion.py') },
    @{ Group = 'Recipes';   Name = 'renpy_tools';         Kind = 'py';  Args = @('-B', 'recipes/renpy-embedded-sample/test_renpy_tools.py', '-v') },
    @{ Group = 'Recipes';   Name = 'godot_pck_tool';      Kind = 'py';  Args = @('-B', 'recipes/godot4-ink-sample/test_pck_tool.py') },
    @{ Group = 'Recipes';   Name = 'godot_gdc_v100';      Kind = 'py';  Args = @('-B', 'recipes/godot4-ink-sample/test_gdc_v100.py') },
    @{ Group = 'Release';   Name = 'check_build_env';     Kind = 'py';  Args = @('-B', 'tools/release/tests/test_check_build_env.py') },
    @{ Group = 'ParaTranz'; Name = 'paratranz_tool';      Kind = 'ps1'; Args = @('tools/paratranz/tests/Test-ParatranzTool.ps1') },
    @{ Group = 'Release';   Name = 'release_tools';       Kind = 'ps1'; Args = @('tools/release/tests/Test-ReleaseTools.ps1') },
    @{ Group = 'Release';   Name = 'patch_kit';           Kind = 'ps1'; Args = @('tools/release/tests/Test-PatchKit.ps1') }
)

$selected = @($cases | Where-Object { $runAll -or ($normalizedSuites -contains $_.Group) })
if ($selected.Count -eq 0) {
    throw "未匹配到任何测试套件：$($normalizedSuites -join ', ')"
}

$results = New-Object System.Collections.Generic.List[object]
$totalSw = [System.Diagnostics.Stopwatch]::StartNew()

$prevPyUtf8 = $env:PYTHONUTF8
$prevPyIoEnc = $env:PYTHONIOENCODING
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'

Push-Location -LiteralPath $repoRoot
try {
    foreach ($item in $selected) {
        $sw = [System.Diagnostics.Stopwatch]::StartNew()
        Write-Host "`n=== [$($item.Group)] $($item.Name) ===" -ForegroundColor Cyan
        if ($item.Kind -eq 'py') {
            & $Python @($item.Args)
            $code = $LASTEXITCODE
        }
        else {
            & $psExe -NoProfile -ExecutionPolicy Bypass -File $item.Args[0]
            $code = $LASTEXITCODE
        }
        $sw.Stop()
        $status = if ($code -eq 0) { 'PASS' } else { "FAIL($code)" }
        $results.Add([pscustomobject]@{
            Group   = $item.Group
            Name    = $item.Name
            Status  = $status
            Seconds = [Math]::Round($sw.Elapsed.TotalSeconds, 2)
        })
    }
}
finally {
    Pop-Location
    if ($null -eq $prevPyUtf8) { Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue } else { $env:PYTHONUTF8 = $prevPyUtf8 }
    if ($null -eq $prevPyIoEnc) { Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue } else { $env:PYTHONIOENCODING = $prevPyIoEnc }
}

$totalSw.Stop()
$failed = @($results | Where-Object { $_.Status -ne 'PASS' })

Write-Host "`n================ 离线自测汇总 ================" -ForegroundColor White
$results | Format-Table -AutoSize | Out-String | Write-Host
Write-Host ("总计：{0}/{1} 通过，耗时 {2:N2}s" -f ($results.Count - $failed.Count), $results.Count, $totalSw.Elapsed.TotalSeconds)

if ($failed.Count -gt 0) {
    exit 1
}
exit 0
