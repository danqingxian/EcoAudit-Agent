"""Start a local EcoAudit service and check Docker Desktop routing before optional Nexent setup."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "out" / "connection.json"
URL = "http://127.0.0.1:8900/"
CHECK_URL = "http://host.docker.internal:8900/sse"


def reachable():
    try:
        with build_opener(ProxyHandler({})).open(URL, timeout=2) as r:
            return r.status == 200 and b"EcoAudit-Agent" in r.read(1_000_000)
    except (OSError, http.client.HTTPException):
        return False


def host_sse(url=URL):
    """Preflight the Docker hostname locally. An old service may answer / but reject SSE."""
    req = Request(url.rstrip("/") + "/sse",
                  headers={"Host": "host.docker.internal:" + url.rstrip("/").rsplit(":", 1)[-1],
                           "Accept": "text/event-stream"})
    try:
        with build_opener(ProxyHandler({})).open(req, timeout=5) as r:
            return "ok" if (r.status == 200 and r.headers.get_content_type() == "text/event-stream"
                            and r.readline(256).strip() == b"event: endpoint") else "invalid_sse"
    except HTTPError as exc:
        exc.close()
        return f"http_{exc.code}"
    except (OSError, http.client.HTTPException):
        return "unreachable"


def container_sse(name):
    # Only test our own fixed SSE endpoint. Do not persist container logs or private settings.
    script = f"""
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, ProxyHandler, Request
try:
    req = Request({CHECK_URL!r}, headers={{"Accept": "text/event-stream"}})
    with build_opener(ProxyHandler({{}})).open(req, timeout=5) as r:
        print("ok" if (r.status == 200 and r.headers.get_content_type() == "text/event-stream"
                       and r.readline(256).strip() == b"event: endpoint") else "invalid_sse")
except HTTPError as exc:
    print("http_" + str(exc.code))
except URLError as exc:
    print(type(exc.reason).__name__)
except OSError as exc:
    print(type(exc).__name__)
"""
    for python in ("python", "python3"):
        try:
            result = subprocess.run(["docker", "exec", name, python, "-c", script], timeout=12,
                                    capture_output=True, encoding="utf-8", errors="replace")
        except subprocess.TimeoutExpired:
            return "timeout"
        except OSError:
            return "docker_unavailable"
        if result.returncode == 0:
            return result.stdout.strip()[:48] or "empty_response"
        if "permission denied" in result.stderr.lower() or "access is denied" in result.stderr.lower():
            return "docker_access_denied"
    return "container_exec_failed"


def main():
    REPORT.parent.mkdir(exist_ok=True)
    state = {}
    def record(**items):
        state.update(items)
        REPORT.write_text(json.dumps(state, indent=2), encoding="utf-8")
    server = None
    try:
        ready = reachable()
        record(local=ready, checked_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        if not ready:
            print("启动仅监听本机的环评智核工作台。请保持窗口开启。", flush=True)
            server = subprocess.Popen([sys.executable, "-X", "utf8", "mcp_servers/ecoaudit_mcp.py",
                                       "--host", "127.0.0.1", "--port", "8900"], cwd=ROOT,
                                      stdin=subprocess.DEVNULL)
            for _ in range(60):
                if server.poll() is not None or reachable():
                    break
                time.sleep(0.5)
            if server.poll() is not None or not reachable():
                print("工作台启动失败，请检查 Python 依赖及端口 8900。")
                return 1
            record(local=True)
        print("工作台已就绪", URL, flush=True)
        preflight = host_sse()
        record(host_sse=preflight)
        if preflight != "ok":
            if preflight == "http_421":
                print("当前工作台拒绝 Docker 主机名（HTTP 421）。请关闭旧版工作台后重新启动本脚本。")
            else:
                print("本机 SSE 检查失败，未尝试导入。", preflight)
            return 1
        details = {}
        for service in ("nexent-config", "nexent-runtime", "nexent-mcp"):
            details[service] = container_sse(service)
            ok = details[service] == "ok"
            print(service, "已连接" if ok else "未确认连接 " + details[service], flush=True)
            record(**{service: ok}, probes=details)
        if not all(state[s] for s in ("nexent-config", "nexent-runtime", "nexent-mcp")):
            print("尚未从容器确认 SSE 通路，跳过账号导入。工作台仍可独立使用。")
            return 1
        print("接下来可以在本机接入 Nexent。不需要向聊天提供任何登录信息。")
        if input("如要连接本机已有账号并新建私有草稿，请输入 Y。直接回车只启动工作台。 ").strip().lower() != "y":
            return 0
        rc = subprocess.run([sys.executable, "-X", "utf8", "scripts/import_nexent.py"], cwd=ROOT).returncode
        record(setup_exit=rc)
        return rc
    finally:
        if server and server.poll() is None:
            try:
                input("为保持工作台与 MCP 在线，请保留此窗口。需要关闭时再按回车。")
            finally:
                server.terminate()
                server.wait(timeout=10)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (EOFError, KeyboardInterrupt):
        raise SystemExit(1)
