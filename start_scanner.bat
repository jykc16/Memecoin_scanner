@echo off
title Memecoin Scanner
cd /d "%~dp0"
python -m pip install --quiet requests pandas
:loop
python run_pc.py
echo Scanner stopped, restarting in 30 seconds...
timeout /t 30 >nul
goto loop
