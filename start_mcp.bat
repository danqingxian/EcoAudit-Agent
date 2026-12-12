@echo off
cd /d "%~dp0"
setlocal
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
echo Review studio: http://127.0.0.1:8900/
echo MCP endpoint: http://127.0.0.1:8900/sse
"%PY%" mcp_servers\ecoaudit_mcp.py --host 127.0.0.1 --port 8900
if errorlevel 1 pause
