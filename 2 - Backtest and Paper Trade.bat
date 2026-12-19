@echo off
REM Backtest since 2018 + paper trade of the last 12 months (about 2 minutes). Run monthly.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" backtest.py --capital 1000000 --months 12
pause
