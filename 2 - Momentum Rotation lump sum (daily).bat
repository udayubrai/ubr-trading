@echo off
REM Run every trading day after 15:30. Set your total capital for this system below.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" daily.py --capital 1000000
pause
