@echo off
REM One-time setup: virtual env, Playwright, browser.
cd /d "%~dp0"
if not exist .venv (
    py -3 -m venv .venv || python -m venv .venv
)
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium
echo.
echo Setup done. Next:
echo   1. Edit config.toml  (your name, Gmail address)
echo   2. login.bat         (sign in to Facebook once)
echo   3. search.bat        (first search, watch it run)
echo   4. powershell -ExecutionPolicy Bypass -File scripts\install_schedule.ps1
pause
