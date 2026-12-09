@echo off
REM Whole-system walk-forward backtest (one account, max positions). Run after "Run Swing Tuning".
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" portfolio.py --capital 1000000 --risk-pct 1.25 --max-positions 20 --admit 0.25
pause
