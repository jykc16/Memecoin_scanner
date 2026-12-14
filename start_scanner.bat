@echo off
title Memecoin Scanner
cd /d "%~dp0"
echo Folder: %cd%
echo.

set PY=
python --version >nul 2>&1 && set PY=python
if not defined PY py --version >nul 2>&1 && set PY=py
if not defined PY (
  echo [ERROR] Python is not installed or not added to PATH.
  echo Install it from https://www.python.org/downloads/
  echo and TICK "Add python.exe to PATH" on the first screen.
  echo.
  pause
  exit /b
)
%PY% --version

if not exist "run_pc.py" (
  echo [ERROR] run_pc.py is not in this folder. Extract the whole ZIP first, then run this file from the extracted folder.
  pause
  exit /b
)

echo Installing / checking packages...
%PY% -m pip install --quiet --disable-pip-version-check requests pandas
if errorlevel 1 (
  echo [ERROR] Could not install requests/pandas. Check your internet connection.
  pause
  exit /b
)

:loop
echo Starting scanner...
%PY% run_pc.py
echo.
echo Scanner stopped (see the message above). Restarting in 30 seconds... close this window to stop.
timeout /t 30 >nul
goto loop
