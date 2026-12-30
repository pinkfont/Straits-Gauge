@echo off
rem Straits Gauge weekly job (Saturday), for Windows Task Scheduler.
rem Updates the data, re-runs the backtest, saves the report and charts,
rem and sends the weekly summary to Telegram (only once per week).

cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONUTF8=1

set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if exist "..\.venv\Scripts\python.exe" set "PY=..\.venv\Scripts\python.exe"

rem Only one Straits Gauge job at a time: wait up to 20 minutes if another holds the lock.
rem Windows releases the lock when that job ends, even after a crash.
set "RAN="
set /a TRIES=0
:wait
2>nul ( >>logs\job.lock call :job )
if defined RAN exit /b %RC%
set /a TRIES+=1
if %TRIES% geq 40 (
  echo ===== %date% %time% ===== gave up waiting for another job >> logs\scheduled_weekly.log
  exit /b 1
)
ping -n 31 127.0.0.1 >nul
goto wait

:job
set RAN=1
echo ===== %date% %time% ===== >> logs\scheduled_weekly.log
"%PY%" -m straits_gauge.main backtest --send >> logs\scheduled_weekly.log 2>&1
set RC=%errorlevel%
exit /b
