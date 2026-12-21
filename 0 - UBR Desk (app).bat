@echo off
REM UBR Desk: TradingView-style watchlists and charts. Keep this window open while you use the app.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" desk_app.py
pause
