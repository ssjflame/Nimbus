@echo off
REM Double-click on Windows to start Nimbus
cd /d "%~dp0"
where /q py
if errorlevel 1 (python server.py %*) else (py -3 server.py %*)
pause
