@echo off
REM Records a sale: moves the stock from positions.csv to journal.csv and shows your stats.
cd /d "%~dp0"
if "%PY%"=="" set PY=C:\venvs\swing\Scripts\python.exe
set /p T=Ticker sold (e.g. TCS):
set /p P=Sell price:
set /p Q=Quantity sold (Enter = all):
set /p N=Note (optional):
if "%Q%"=="" ("%PY%" journal.py close %T% %P% --note "%N%") else ("%PY%" journal.py close %T% %P% --qty %Q% --note "%N%")
pause
