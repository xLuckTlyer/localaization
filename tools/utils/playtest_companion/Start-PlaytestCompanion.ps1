[CmdletBinding()]
param(
    [switch] $Foreground,
    [switch] $InitConfig,
    [switch] $CheckConfig,
    [switch] $SilentStart,
    [switch] $InstallStartup,
    [switch] $UninstallStartup,
    [string] $ConfigPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$appPy = Join-Path $PSScriptRoot 'app.py'
if (-not (Test-Path -LiteralPath $appPy -PathType Leaf)) {
    throw "找不到伴侣主入口脚本: $appPy"
}

function Resolve-PythonExecutables {
    $pythonCmd = Get-Command 'python' -ErrorAction SilentlyContinue
    $pythonExe = if ($pythonCmd) { $pythonCmd.Source } else { '' }
    if ([string]::IsNullOrWhiteSpace($pythonExe)) {
        $pyCmd = Get-Command 'py' -ErrorAction SilentlyContinue
        if ($pyCmd) {
            $pythonExe = $pyCmd.Source
        }
    }
    if ([string]::IsNullOrWhiteSpace($pythonExe)) {
        throw '未找到 python 可执行文件，请确认 Python 3 已加入 PATH。'
    }

    $pythonwExe = ''
    $pythonwCmd = Get-Command 'pythonw' -ErrorAction SilentlyContinue
    if ($pythonwCmd) {
        $pythonwExe = $pythonwCmd.Source
    }
    elseif ($pythonExe -match '(?i)python\.exe$') {
        $sibling = Join-Path (Split-Path -Parent $pythonExe) 'pythonw.exe'
        if (Test-Path -LiteralPath $sibling -PathType Leaf) {
            $pythonwExe = $sibling
        }
    }

    return [PSCustomObject]@{
        Python  = $pythonExe
        Pythonw = $pythonwExe
    }
}

function Format-ProcessArg {
    param(
        [Parameter(Mandatory = $true)] [string] $Value,
        [switch] $AlwaysQuote
    )
    if ($AlwaysQuote -or ($Value -match '[\s"]')) {
        return '"' + ($Value -replace '"', '\"') + '"'
    }
    return $Value
}

$startupDir = [Environment]::GetFolderPath('Startup')
$startupLnk = Join-Path $startupDir 'PlaytestCompanion.lnk'

if ($UninstallStartup) {
    if (Test-Path -LiteralPath $startupLnk -PathType Leaf) {
        Remove-Item -LiteralPath $startupLnk -Force
        Write-Host "[OK] 已移除开机自启快捷方式: $startupLnk"
    }
    else {
        Write-Host "[INFO] 未检测到开机自启快捷方式（无需移除）: $startupLnk"
    }
    exit 0
}

$py = Resolve-PythonExecutables

if ($InstallStartup) {
    $usePythonw = -not [string]::IsNullOrWhiteSpace($py.Pythonw)
    $targetExe = if ($usePythonw) { $py.Pythonw } else { $py.Python }
    $lnkArgParts = [System.Collections.Generic.List[string]]::new()
    $lnkArgParts.Add((Format-ProcessArg -Value $appPy -AlwaysQuote))
    $lnkArgParts.Add('--silent-start')
    if (-not [string]::IsNullOrWhiteSpace($ConfigPath)) {
        $lnkArgParts.Add('--config')
        $lnkArgParts.Add((Format-ProcessArg -Value $ConfigPath -AlwaysQuote))
    }
    $quotedLnkArgs = $lnkArgParts -join ' '

    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($startupLnk)
    $shortcut.TargetPath = $targetExe
    $shortcut.Arguments = $quotedLnkArgs
    $shortcut.WorkingDirectory = $PSScriptRoot
    $shortcut.Description = '跨引擎试玩截图与问题反馈伴侣（后台托盘）'
    $shortcut.WindowStyle = 7
    $shortcut.Save()

    Write-Host "[OK] 已添加开机自启快捷方式: $startupLnk"
    Write-Host "     目标: $targetExe $quotedLnkArgs"
    exit 0
}

$pyArgs = [System.Collections.Generic.List[string]]::new()
$pyArgs.Add($appPy)
if (-not [string]::IsNullOrWhiteSpace($ConfigPath)) {
    $pyArgs.Add('--config')
    $pyArgs.Add($ConfigPath)
}
if ($InitConfig) {
    $pyArgs.Add('--init-config')
}
elseif ($CheckConfig) {
    $pyArgs.Add('--check-config')
}
elseif ($SilentStart) {
    $pyArgs.Add('--silent-start')
}

$prevUtf8 = $env:PYTHONUTF8
if ($InitConfig -or $CheckConfig -or $Foreground) {
    try {
        $env:PYTHONUTF8 = '1'
        & $py.Python @pyArgs
        exit $LASTEXITCODE
    }
    finally {
        if ($null -eq $prevUtf8) {
            Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
        }
        else {
            $env:PYTHONUTF8 = $prevUtf8
        }
    }
}

$usePythonw = -not [string]::IsNullOrWhiteSpace($py.Pythonw)
$launcher = if ($usePythonw) { $py.Pythonw } else { $py.Python }
$quotedArgParts = [System.Collections.Generic.List[string]]::new()
$quotedArgParts.Add((Format-ProcessArg -Value $appPy -AlwaysQuote))
for ($i = 1; $i -lt $pyArgs.Count; $i++) {
    $quotedArgParts.Add((Format-ProcessArg -Value $pyArgs[$i]))
}
$quotedArgs = $quotedArgParts -join ' '

$startParams = @{
    FilePath         = $launcher
    ArgumentList     = $quotedArgs
    WorkingDirectory = $PSScriptRoot
    PassThru         = $true
}
if (-not $usePythonw) {
    $startParams['WindowStyle'] = 'Hidden'
}

try {
    $env:PYTHONUTF8 = '1'
    $proc = Start-Process @startParams
}
finally {
    if ($null -eq $prevUtf8) {
        Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    }
    else {
        $env:PYTHONUTF8 = $prevUtf8
    }
}

Start-Sleep -Milliseconds 500
$proc.Refresh()
if ($proc.HasExited) {
    if ($proc.ExitCode -eq 0) {
        Write-Host "[INFO] 伴侣已在后台运行（单实例保护已跳过重复启动，请查看右下角托盘红框图标，或展开 ^ 隐藏图标区）。"
        exit 0
    }
    Write-Error ("试玩反馈伴侣启动后即异常退出 (ExitCode={0})。请运行 -Foreground 或检查 local/playtest_companion.error.log 排查。" -f $proc.ExitCode)
    exit $proc.ExitCode
}

$modeLabel = if ($usePythonw) { 'pythonw 静默托盘' } else { 'python 隐藏窗口回退' }
Write-Host ("[OK] 试玩反馈伴侣已后台启动并存活 (PID={0}, 模式={1})。进入对照表游戏后按热键（默认 Alt+Q）即可截图标注；右下角托盘红框图标（若被 Win11 折叠请点 ^ 展开）右键可随时退出。" -f $proc.Id, $modeLabel)
