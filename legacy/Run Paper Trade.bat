@echo off
REM Paper-trading replay of the last 12 months with 2 shares per pick.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" paper_trade.py --months 12 --qty 2
pause
