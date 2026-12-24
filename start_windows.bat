@echo off
rem Starts OpenBioRecorder. The first start prepares everything it needs in the folder .venv.
rem   start_windows.bat            open the app (a double-click is enough)
rem   .\start_windows.bat --help    all commands, typed into a terminal in this folder
setlocal
title OpenBioRecorder
cd /d "%~dp0"
if exist ".venv\ready.txt" goto start

echo Preparing OpenBioRecorder. This is done once and takes a few minutes.
if exist ".venv\Scripts\python.exe" goto packages
rem The tested versions of Python come first, then the newest one.
for %%P in ("py -3.12" "py -3.13" "py -3" "python") do (
    %%~P -c "import sys; sys.exit(sys.version_info < (3, 10))" <nul >nul 2>&1
    if not errorlevel 1 (
        set "PYTHON=%%~P"
        goto found
    )
)
goto nopython

:found
%PYTHON% -m venv .venv
if errorlevel 1 goto failed

:packages
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -e ".[neon,matlab]"
if errorlevel 1 goto failed
echo ready> ".venv\ready.txt"

:start
".venv\Scripts\python.exe" -m openbiorecorder %*
if errorlevel 1 pause
exit /b

:nopython
echo.
echo Please install Python 3.10 or newer from https://www.python.org/downloads/
echo If the installer shows "Add python.exe to PATH", tick it. Then start this file again.
pause
exit /b 1

:failed
echo.
echo The preparation stopped. The file docs\troubleshooting.md explains what to do.
pause
exit /b 1
