@echo off
REM Double-click to run the weekly swing report and open the dashboard.
REM Set PY to your venv's python if it lives somewhere else.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" run_report.py --mode Weekly --exchange NSE --open
pause
