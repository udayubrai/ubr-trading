@echo off
REM Starts UBR Desk in the background and opens it in your browser. This window closes by itself.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" desk_app.py --start
if errorlevel 1 pause
