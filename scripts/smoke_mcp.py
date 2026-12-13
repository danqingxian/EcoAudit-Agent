"""Exercise a real loopback SSE connection in an isolated process with synthetic PDFs."""
import asyncio
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.request import build_opener, ProxyHandler, Request

from fastmcp import Client
from fastmcp.client.transports import SSETransport

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from examples.demo import generate
from scripts.connect_local import host_sse


async def exercise(url):
    # Real SSE handshake and tool POSTs on loopback with the Host used by Docker Desktop.
    host = "host.docker.internal:" + url.rsplit(":", 1)[1]
    async with Client(SSETransport(url + "/sse", headers={"Host": host}), timeout=40) as client:
        tools = {x.name for x in await client.list_tools()}
        assert "rollback_kg" not in tools
        print(f"SSE OK: {len(tools)} tools")
        files = await client.call_tool("list_reports", {})
        assert len(files.data) == 2
        for name, code, op in [("涂装_演示报告.pdf", "SMOKE", "audit_report"),
                               ("涂装_设备清单.pdf", "SPEC", "parse_report")]:
            r = await client.call_tool(op, {"report": name, "project_code": code})
            if op == "audit_report":
                assert r.data["findings"] and r.data["coverage_note"]
                assert "候选排序" in r.data["root_cause_md"] and "出错概率" not in r.data["root_cause_md"]
        empty = await client.call_tool("search_assets", {"project_code": "SPEC", "keyword": "风量"})
        assert empty.data == [] and len(empty.content) == 1 and empty.content[0].text == "[]"
        graph = await client.call_tool("extract_asset_graph", {"report": "涂装_演示报告.pdf",
                                                                 "project_code": "SMOKE", "pages": [1, 2]})
        assert graph.data["summary"]["flow_edges"] == 2
        result = await client.call_tool("reconcile_carbon_documents", {"report_codes": ["SMOKE", "SPEC"],
                                                                       "facility_id": "DA001"})
        assert result.data["status"] == "review"
        print("PDF, flow diagram and cross-document comparison OK")


def main():
    for key in ("NO_PROXY", "no_proxy"):
        os.environ[key] = "localhost,127.0.0.1"
    opener = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        generate(base / "reports" / "涂装_演示报告.pdf")
        generate(base / "reports" / "涂装_设备清单.pdf", True)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        env = dict(os.environ, ECOAUDIT_REPORTS=str(base / "reports"), ECOAUDIT_OUT=str(base / "out"),
                   ECOAUDIT_STATE=str(base / "state"), ECOAUDIT_USE_LLM="0", PYTHONUTF8="1")
        p = subprocess.Popen([sys.executable, "mcp_servers/ecoaudit_mcp.py", "--port", str(port)],
                             env=env, cwd=ROOT, stdout=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if p.poll() is not None:
                    raise RuntimeError("MCP server exited during startup")
                try:
                    with opener.open(url + "/", timeout=2) as response:
                        assert response.status == 200 and response.read()
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                raise TimeoutError("Review studio unavailable")
            try:
                with opener.open(Request(url + "/", headers={"Host": "untrusted.invalid"}), timeout=3):
                    raise AssertionError("Unlisted host was accepted")
            except HTTPError as exc:
                assert exc.code == 421, exc.code
                exc.close()
            assert host_sse(url) == "ok"
            asyncio.run(exercise(url))
            print("Docker Desktop Host header OK, unlisted hostname rejected")
            for path in ("/report/SMOKE", "/upload", "/approve", "/evolve", "/api/report/SMOKE"):
                with opener.open(url + path, timeout=5) as response:
                    assert response.status == 200 and response.read()
            print("Studio routes OK")
        finally:
            p.terminate()
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


if __name__ == "__main__":
    main()
