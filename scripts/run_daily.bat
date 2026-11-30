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

echo ===== %date% %time% ===== >> logs\scheduled_run.log
"%PY%" -m straits_gauge.main run >> logs\scheduled_run.log 2>&1
