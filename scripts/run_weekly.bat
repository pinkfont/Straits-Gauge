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

echo ===== %date% %time% ===== >> logs\scheduled_weekly.log
"%PY%" -m straits_gauge.main backtest --send >> logs\scheduled_weekly.log 2>&1
