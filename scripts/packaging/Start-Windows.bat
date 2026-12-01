@echo off
setlocal
cd /d "%~dp0"
title Job Scout

rem Use the Python that ships in the "python" folder; otherwise find Python 3.10+ on this PC.
set "PY="
if exist "python\python.exe" set "PY=python\python.exe"
if defined PY goto run
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto run
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto run
goto nopython

:run
echo Starting Job Scout. Your browser will open in a moment.
echo Keep this window open while you use it. Close it to quit.
echo.
%PY% scout.py app
if errorlevel 1 pause
exit /b

:nopython
echo.
echo Job Scout needs Python 3.10 or newer, and it was not found on this PC.
echo.
where winget >nul 2>&1
if errorlevel 1 goto manual
choice /m "Install Python now (uses winget, free)"
if errorlevel 2 goto manual
winget install -e --id Python.Python.3.12
echo.
echo When the install finishes, close this window and double-click Start-Windows.bat again.
pause
exit /b

:manual
echo Install Python from https://www.python.org/downloads/
echo Tick "Add python.exe to PATH" in the installer, then double-click Start-Windows.bat again.
start "" "https://www.python.org/downloads/"
pause
exit /b
