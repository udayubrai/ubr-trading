@echo off
REM Re-tune the intraday setups on the latest 60 sessions (run once a week, e.g. Saturday).
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" tune.py
pause
