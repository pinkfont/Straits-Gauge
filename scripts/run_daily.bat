@echo off
rem Straits Gauge daily job, for Windows Task Scheduler.
rem Updates the data and sends any new Telegram messages. Safe to run more than once a day:
rem messages that were already sent are never sent again.

rem Go to the project folder (the folder above this scripts folder)
cd /d "%~dp0.."
if not exist logs mkdir logs
set PYTHONUTF8=1

rem Use the project's virtual environment: inside the project, or one folder up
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
  echo ===== %date% %time% ===== gave up waiting for another job >> logs\scheduled_run.log
  exit /b 1
)
ping -n 31 127.0.0.1 >nul
goto wait

:job
set RAN=1
echo ===== %date% %time% ===== >> logs\scheduled_run.log
"%PY%" -m straits_gauge.main run >> logs\scheduled_run.log 2>&1
set RC=%errorlevel%
exit /b
