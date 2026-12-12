@echo off
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -X utf8 scripts\connect_local.py
pause
