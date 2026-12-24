@echo off
setlocal EnableExtensions

set "SCRIPT_DIR=%~dp0"
set "TARGET_PS1=%SCRIPT_DIR%tools\install.ps1"

if not exist "%TARGET_PS1%" (
    echo [ERROR] Installer script not found: "%TARGET_PS1%"
    echo [HINT] Please extract the entire ZIP archive to a normal folder before running this launcher.
    set "EXIT_CODE=1"
    goto :check_pause
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%TARGET_PS1%" %*
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if "%EXIT_CODE%"=="0" (
    echo [OK] Patch installation finished ^(exit code 0^).
) else (
    echo [FAILED] Patch installation exited with code %EXIT_CODE%.
)

:check_pause
set "NO_PAUSE=0"
:parse_args
if "%~1"=="" goto :after_parse
if /I "%~1"=="-NonInteractive" set "NO_PAUSE=1"
shift
goto :parse_args

:after_parse
if "%NO_PAUSE%"=="0" pause
exit /b %EXIT_CODE%
