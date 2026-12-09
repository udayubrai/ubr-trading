@echo off
REM Run every trading day after 15:30. Edit capital / risk below.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" swing_daily.py --capital 1000000 --risk-pct 1.25 --max-positions 20 --min-history 0.25
pause
