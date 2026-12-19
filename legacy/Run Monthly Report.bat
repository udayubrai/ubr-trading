@echo off
REM Double-click to run the monthly swing report and open the dashboard.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" run_report.py --mode Monthly --exchange NSE --open
pause
