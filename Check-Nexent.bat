@echo off
setlocal
cd /d "%~dp0"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -X utf8 scripts\nexent_health.py --start-stopped --wait 100
echo.
echo Report: out\nexent-health.json
pause
