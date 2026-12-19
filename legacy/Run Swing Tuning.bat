@echo off
REM Re-tune the swing strategies on 10 years of data (run monthly, or weekly).
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
"%PY%" swing_tune.py
pause
