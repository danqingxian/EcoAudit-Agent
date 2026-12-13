"""Check existing local Nexent services. Does not create, stop or replace containers."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parents[1]
PREFIX = "nexent-"
SERVICES = ("postgresql", "redis", "minio", "elasticsearch", "config", "runtime", "mcp",
            "data-process", "northbound", "gateway", "web")
FILE_MOUNTS = {
    "nexent-postgresql": "/docker-entrypoint-initdb.d/init.sql",
    "nexent-config": "/opt/sync_user_supabase2pg.py",
}
HTTP = build_opener(ProxyHandler({}))


def docker(*args):
    try:
        r = subprocess.run(["docker", *args], capture_output=True, timeout=25,
                           encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def get_status():
    data = docker("ps", "--all", "--format", "{{.Names}} {{.State}}")
    if data is None:
        return None
    return {n: s for n, s in (line.split() for line in data.splitlines() if len(line.split()) == 2)
            if n in {PREFIX + service for service in SERVICES}}


def check_file_mounts(status):
    """Docker Desktop may expose empty WSL bind mounts even when the API responds."""
    checks = {}
    destinations = '{{range .Mounts}}{{if eq .Type "bind"}}{{println .Destination}}{{end}}{{end}}'
    test = 'if [ -f "$1" ] && [ -s "$1" ]; then echo ok; else echo missing_or_empty; fi'
    for name, path in FILE_MOUNTS.items():
        if not status or name not in status:
            continue
        mounts = docker("inspect", "--type", "container", "--format", destinations, name)
        if mounts is None:
            checks[name] = "unverified"
        elif path not in mounts.splitlines():
            continue
        elif status[name] != "running":
            checks[name] = "unverified"
        else:
            result = docker("exec", name, "sh", "-c", test, "sh", path)
            checks[name] = result if result in {"ok", "missing_or_empty"} else "unverified"
    return checks


def start_existing(status):
    actions = {}
    if not status or "nexent-web" not in status or "nexent-config" not in status:
        return actions
    for service in SERVICES:
        name = PREFIX + service
        if status.get(name) not in {"exited", "created"}:
            continue
        # Recheck state to avoid disturbing a container started in another terminal.
        state = docker("inspect", "--type", "container", "--format", "{{.State.Status}}", name)
        if state in {"exited", "created"}:
            actions[name] = "started" if docker("start", name) else "start_failed"
            print(name, actions[name], flush=True)
    return actions


def probe(target):
    try:
        with HTTP.open("http://127.0.0.1:" + target, timeout=3) as r:
            raw = r.read(4096)
            if target.endswith("/tool/list"):
                if "json" not in r.headers.get("Content-Type", "").lower() or not raw.strip().startswith(b"["):
                    return "unexpected_response"
            return r.status
    except HTTPError as exc:
        return exc.code
    except (OSError, URLError):
        return "unreachable"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-stopped", action="store_true", help="Only start known, stopped Nexent services")
    parser.add_argument("--wait", type=int, default=0, help="Seconds to wait for the web API")
    args = parser.parse_args()
    state = get_status()
    print("Docker:", state if state is not None else "not accessible to this process", flush=True)
    mounts = check_file_mounts(state)
    actions = {}
    if args.start_stopped and "missing_or_empty" not in mounts.values():
        actions = start_existing(state)
        if actions:
            mounts = check_file_mounts(get_status())
    failed = [name for name, result in mounts.items() if result == "missing_or_empty"]
    for name in failed:
        print(f"{name} 的挂载文件 {FILE_MOUNTS[name]} 缺失或为空。"
              "请先核对 Docker Desktop 的 WSL 挂载和原数据库目录，再登录或导入。", flush=True)
    target = ROOT / "out" / "nexent-health.json"
    target.parent.mkdir(exist_ok=True)
    deadline = time.monotonic() + max(0, args.wait)
    while True:
        api = probe("3000/api/tool/list")
        report = {"docker_access": state is not None, "before": state, "actions": actions, "file_mounts": mounts,
                  "after": get_status() if state is not None else None, "web": probe("3000/"),
                  "config": probe("5010/health/ready"), "api": api,
                  "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        target.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print("Web:", report["web"], "Config:", report["config"], "Tool list:", api, flush=True)
        if failed or api in (200, 401, 403) or time.monotonic() >= deadline or state is None:
            break
        time.sleep(5)
    return 0 if api == 200 and not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
