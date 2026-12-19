@echo off
REM Quality accumulator: run every trading day after 15:30. --unit = rupees per buy (try 2000-10000).
REM Aggressive option: add --watch 10 (fewer, stronger stocks; bigger swings).
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" invest.py --unit 5000
pause
