@echo off
REM Run one search now with the browser visible.
cd /d "%~dp0"
.venv\Scripts\python -m rentbot.run --visible %*
pause
