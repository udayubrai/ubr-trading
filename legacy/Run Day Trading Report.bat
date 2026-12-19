@echo off
REM Double-click: backtests intraday setups, lists today's signals and tomorrow's watchlist, opens the dashboard.
REM Best run after 15:30 (review + next-day plan) or during market hours (live signals).
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" day_report.py
pause
