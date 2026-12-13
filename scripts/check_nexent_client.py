r"""Exercise EcoAudit from an isolated Nexent 2.8.5-compatible client environment.

The client and the application require different FastMCP versions. In a fresh
Python 3.11 client venv, install the following (not requirements.txt):
    python -m pip install "fastmcp>=2.14.2,<3" "mcp>=1.24,<1.30" "smolagents[mcp]==1.23.0" "mcpadapt>=0.1.13"
    python scripts/check_nexent_client.py --server-python /path/to/project/.venv/bin/python
On Windows the server interpreter is .venv\Scripts\python.exe. If omitted, the
interpreter defaults to the project's .venv. No credentials, Docker, live
reports or model are used. This checks client compatibility, not tenant import.
"""

from __future__ import annotations

import argparse
import asyncio
from importlib.metadata import version
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
from urllib.request import build_opener, ProxyHandler
from zipfile import ZipFile

from build_skills import build

ROOT = Path(__file__).resolve().parents[1]
SERVER = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
REPORT = "涂装_演示报告.pdf"
SPEC = "涂装_设备清单.pdf"
SAMPLES = {REPORT, SPEC, "示例_通报.txt", "示例_青竹正例.txt", "示例_银杏对照.txt", "示例_木棉回扫.txt"}


def require(valid, message):
    if not valid:
        raise RuntimeError(message)


def bindings(url):
    with ZipFile(io.BytesIO(build(url)["EcoAudit-Agent.zip"])) as archive:
        bundle = json.loads(archive.read("agent.json"))
        agent = bundle["agent_info"][str(bundle["agent_id"])]
        for skill in agent["skill_names"]:
            with ZipFile(io.BytesIO(archive.read(f"skills/{skill}.zip"))) as nested:
                require(nested.read(f"{skill}/SKILL.md"), f"Missing skill: {skill}")
    names = {item["class_name"] for item in agent["tools"]}
    require(len(names) == 23, f"Expected 23 business tools, found {len(names)}")
    return names


async def discover(url, names):
    from fastmcp import Client
    from fastmcp.client.transports import SSETransport
    from jsonschema.validators import validator_for

    async with Client(SSETransport(url), timeout=60) as client:
        catalog = {tool.name: tool for tool in await client.list_tools()}
        require(names <= catalog.keys(), f"Unregistered tools: {names - catalog.keys()}")
        require(not any(n.startswith(("approve_", "rollback_")) for n in catalog),
                "An approval or rollback tool is visible to the agent")
        schemas = {}
        for name in sorted(names):
            schema = catalog[name].inputSchema
            validator_for(schema).check_schema(schema)
            require(schema["type"] == "object" and set(schema.get("required", [])) <= schema["properties"].keys(),
                    f"Invalid argument schema for {name}")
            schemas[name] = schema
        files = await client.call_tool("list_reports", {})
        require(set(files.data) == SAMPLES, "Unexpected files in synthetic workspace")
        print(f"FastMCP SSE: {len(names)} bound tools / {len(catalog)} visible, 4 packaged skills")
        return schemas


def exercise(url, schemas):
    from jsonschema import validate
    from mcpadapt.core import MCPAdapt
    from mcpadapt.smolagents_adapter import SmolAgentsAdapter

    with MCPAdapt({"url": url}, SmolAgentsAdapter(structured_output=False),
                  client_session_timeout_seconds=60.0) as tools:
        mapped = {tool.name: tool for tool in tools}
        for name, schema in schemas.items():
            require(set(mapped[name].inputs) == set(schema["properties"]),
                    f"Adapter changed input fields for {name}")

        def call(name, **args):
            validate(args, schemas[name])
            value = mapped[name].forward(**args)
            return json.loads(value) if isinstance(value, str) else value

        require(set(call("list_reports")) == SAMPLES, "Adapter lost filenames")
        report = call("audit_report", report=REPORT, project_code="DEMO", use_llm=False)
        require(report["findings"] and report["meta"]["coverage"]["message"] == report["coverage_note"],
                "Missing findings or inconsistent coverage")
        require(call("parse_report", report=SPEC, project_code="SPEC")["assets"] > 0, "No equipment data")
        require(call("search_assets", project_code="SPEC", keyword="风量") == [],
                "Nexent must receive an empty list for an unmatched keyword")
        graph = call("extract_asset_graph", report=REPORT, project_code="DEMO", pages=[1, 2])
        require(graph["summary"]["flow_edges"] == 2, "Synthetic diagram should have two edges")
        cross = call("reconcile_carbon_documents", report_codes=["DEMO", "SPEC"], facility_id="DA001")
        require(cross["status"] == "review", "Missed cross-document discrepancy")
        guard = call("compare_equipment_inventory", eia_code="DEMO", acceptance_code="SPEC")
        auto = call("compare_carbon_parameters", eia_code="DEMO", acceptance_code="SPEC")
        require("comparisons" in auto and "evidence_total" in auto, "Missing carbon evidence contract")
        require(guard["status"] == "insufficient" and not guard["rows"],
                "A carbon specification is not an acceptance inventory")
        rows = [r for r in cross["evidence"] if r["document"] == "DEMO"]

        def pick(field, page=1):
            return next(r["asset_id"] for r in rows if r["field"] == field and r["page"] == page)

        totals = []
        for page in (1, 2):
            result = call("review_carbon_balance", project_code="DEMO", fill_id=pick("fill_kg", page),
                          cycles_id=pick("cycles"), removal_id=pick("removed_kg"), waste_id=pick("waste_kg"))
            totals.append((result["expected_kg"], result["status"]))
        require(totals == [(4847.4, "consistent"), (1727.4, "review")], f"Unexpected balances: {totals}")
        print(f"SmolAgentsAdapter: PDF, flow diagram, DA001 comparison and balances OK: {totals}")

        hits = call("search_assets", project_code="DEMO", keyword="DA001")
        options = call("search_assets", project_code="DEMO", keyword="", page=2, carbon_candidates=True)
        require(any(r["page"] == 2 and r["field"] == "fill" and r["value"] == "300"
                    and r["requires_confirmation"] and r["sha256"] == report["meta"]["sha256"]
                    for r in options), "Candidate search lost scope, version or confirmation requirement")
        quotes = {h["asset_id"]: h["text"] for h in hits}
        ids = [pick("fill_kg", page) for page in (1, 2)]
        args = dict(project_code="DEMO", asset_ids=ids, standard_reference="合成报告装填量内部复核")
        originals = {key: quotes[key] for key in ids}
        require(call("verify_finding", **args, quotes=originals)["passed"], "Lost a valid citation")
        originals[ids[0]] = "整套装填量为 9999 kg"
        require(not call("verify_finding", **args, quotes=originals)["passed"], "Accepted a false quote")
        originals[ids[0]] = "80 kg"
        require(not call("verify_finding", **args, quotes=originals)["passed"], "Accepted a partial number")
        call("parse_report", project_code="OK", report="示例_银杏对照.txt")
        call("parse_report", project_code="RECHECK", report="示例_木棉回扫.txt")
        proposal = call("propose_rules_from_notice", notice="示例_通报.txt", item=1,
                        positive_report="示例_青竹正例.txt", positive_code="FLAG", negative_codes=["OK"])
        require(proposal["status"] == "pending", "Expected pending human review")
        status = call("get_approval_status", query=proposal["notice"]["id"])
        require(len(status["proposals"]) == 1 and not status["active_rules"]
                and not status["proposals"][0]["records"], "Unapproved rule became active")
        require(not call("backscan")["hits"], "Pending proposal affected prior reports")
        print("SmolAgentsAdapter: citations, rejected false quote and pending rule isolation OK")


def check(python):
    from packaging.requirements import Requirement

    for spec in ("fastmcp>=2.14.2,<3", "mcp>=1.24,<1.30", "mcpadapt>=0.1.13", "smolagents==1.23.0"):
        req = Requirement(spec)
        installed = version(req.name)
        require(installed in req.specifier, f"Use a separate client environment with {spec}, got {installed}")
        print(f"{req.name} {installed}")
    require(python.is_file(), f"Server interpreter not found: {python}")
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"
    opener = build_opener(ProxyHandler({}))
    with tempfile.TemporaryDirectory(prefix="ecoaudit-client-") as tmp:
        base = Path(tmp)
        env = {k: v for k, v in os.environ.items() if not k.startswith("ECOAUDIT_")}
        env.update(ECOAUDIT_REPORTS=str(base / "reports"), ECOAUDIT_OUT=str(base / "out"),
                   ECOAUDIT_STATE=str(base / "state"), ECOAUDIT_USE_LLM="0",
                   PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
        subprocess.run([str(python), "-c",
                        "import sys; from pathlib import Path; from examples.demo import generate; "
                        "from ecoaudit.evolve.demo import write_samples; write_samples(Path(sys.argv[1]).parent); "
                        "generate(Path(sys.argv[1])); generate(Path(sys.argv[2]), specification=True)",
                        str(base / "reports" / REPORT), str(base / "reports" / SPEC)],
                       cwd=ROOT, env=env, check=True, timeout=60)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        address = f"http://127.0.0.1:{port}"
        url = address + "/sse"
        names = bindings(url)
        p = subprocess.Popen([str(python), "mcp_servers/ecoaudit_mcp.py", "--host", "127.0.0.1",
                              "--port", str(port)], cwd=ROOT, env=env, stdout=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 40
            while time.monotonic() < deadline:
                require(p.poll() is None, "EcoAudit server exited during startup")
                try:
                    with opener.open(address + "/", timeout=2) as response:
                        require(response.status == 200 and response.read(), "Empty review studio")
                        break
                except OSError:
                    time.sleep(0.25)
            else:
                raise TimeoutError("EcoAudit server did not start")
            schemas = asyncio.run(discover(url, names))
            exercise(url, schemas)
        finally:
            if p.poll() is None:
                p.terminate()
            try:
                p.wait(timeout=8)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test Nexent client dependencies on synthetic inputs")
    parser.add_argument("--server-python", type=Path, default=SERVER)
    check(parser.parse_args().server_python.absolute())
