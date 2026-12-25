@echo off
setlocal
set "APP_DIR=%~dp0"
set "LAUNCHER=%APP_DIR%background\launcher.pyw"

where pythonw >nul 2>nul
if %ERRORLEVEL%==0 (
    start "" pythonw "%LAUNCHER%"
) else (
    start "" python "%LAUNCHER%"
)
endlocal
