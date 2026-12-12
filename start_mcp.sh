#!/bin/sh
set -eu
cd "$(dirname "$0")"
PY=python3
if [ -x .venv/bin/python ]; then PY=.venv/bin/python; fi
exec "$PY" mcp_servers/ecoaudit_mcp.py --host 127.0.0.1 --port 8900
