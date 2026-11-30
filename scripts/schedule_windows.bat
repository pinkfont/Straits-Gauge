@echo off
rem Creates two Windows scheduled tasks for Straits Gauge, Monday to Friday:
rem   6:30pm  main run (SGX closes at 5pm)
rem   8:30pm  catch-up, in case Yahoo was late or the laptop was busy (sends nothing if 6:30pm worked)
rem Run this once. To remove the tasks later:
rem   schtasks /delete /tn "Straits Gauge 1830" /f
rem   schtasks /delete /tn "Straits Gauge 2030" /f

set "JOB=%~dp0run_daily.bat"
schtasks /create /f /tn "Straits Gauge 1830" /tr "\"%JOB%\"" /sc weekly /d MON,TUE,WED,THU,FRI /st 18:30
schtasks /create /f /tn "Straits Gauge 2030" /tr "\"%JOB%\"" /sc weekly /d MON,TUE,WED,THU,FRI /st 20:30
echo.
echo Done. Your laptop must be switched on (not asleep) at those times for the tasks to run.
