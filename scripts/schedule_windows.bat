@echo off
rem Creates the Windows scheduled tasks for Straits Gauge:
rem   Mon-Fri 6:30pm  daily run (SGX closes at 5pm)
rem   Mon-Fri 8:30pm  catch-up, in case Yahoo was late (sends nothing if 6:30pm worked)
rem   Saturday 10am   weekly backtest summary
rem The tasks also run on battery. The 8:30pm and Saturday tasks start late if they were missed
rem (only those two, so one catch-up covers the whole evening).
rem Safe to run again: existing tasks with these names are replaced.
rem To remove them later:
rem   schtasks /delete /tn "Straits Gauge 1830" /f
rem   schtasks /delete /tn "Straits Gauge 2030" /f
rem   schtasks /delete /tn "Straits Gauge weekly" /f

set "DAILY=%~dp0run_daily.bat"
set "WEEKLY=%~dp0run_weekly.bat"
schtasks /create /f /tn "Straits Gauge 1830" /tr "\"%DAILY%\"" /sc weekly /d MON,TUE,WED,THU,FRI /st 18:30
schtasks /create /f /tn "Straits Gauge 2030" /tr "\"%DAILY%\"" /sc weekly /d MON,TUE,WED,THU,FRI /st 20:30
schtasks /create /f /tn "Straits Gauge weekly" /tr "\"%WEEKLY%\"" /sc weekly /d SAT /st 10:00
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; foreach ($n in '1830','2030','weekly') { $t = Get-ScheduledTask -TaskName ('Straits Gauge ' + $n); $t.Settings.DisallowStartIfOnBatteries = $false; $t.Settings.StopIfGoingOnBatteries = $false; $t.Settings.StartWhenAvailable = ($n -ne '1830'); $null = Set-ScheduledTask -InputObject $t }"
if errorlevel 1 (
  echo.
  echo The tasks exist, but the battery and catch-up settings could not be applied.
  exit /b 1
)
echo.
echo Done. Your laptop must be on, awake and signed in. A missed 8:30pm or Saturday run starts when it is back.
