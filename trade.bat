@echo off
REM Record a trade:  trade buy WELCORP 4 2350   /   trade sell WELCORP 4 2600   [--date 2026-12-21]
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" invest.py %*
