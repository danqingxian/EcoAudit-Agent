"""Build an offline Nexent 2.8.5 import ZIP and four standalone skill ZIPs."""
from __future__ import annotations

import argparse
import io
import json
import re
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def archive(entries: dict[str, bytes]) -> bytes:
    """Use stable ordering, timestamps and file modes across checkouts."""
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as output:
        for name, payload in sorted(entries.items()):
            entry = zipfile.ZipInfo(name, date_time=(2025, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            output.writestr(entry, payload, compress_type=zipfile.ZIP_DEFLATED)
    return stream.getvalue()


def build(mcp_url: str | None = None) -> dict[str, bytes]:
    config = ROOT / "nexent_config"
    template = json.loads((config / "agent.json").read_text(encoding="utf-8"))
    agent = template["agent_info"][str(template["agent_id"])]
    if agent["agent_id"] != template["agent_id"] or not agent["name"].isidentifier():
        raise ValueError("Invalid root agent id or name")
    if agent["prompt"] != (config / "agent_prompt.md").read_text(encoding="utf-8").strip():
        raise ValueError("Update agent.json prompt to match agent_prompt.md")
    server, = template["mcp_info"]
    if mcp_url is not None:
        server["mcp_url"] = mcp_url
    server["mcp_url"] = server["mcp_url"].rstrip("/")
    url = urlsplit(server["mcp_url"])
    if (url.scheme not in ("http", "https") or not url.hostname or url.username is not None
            or url.query or url.fragment or not url.path.endswith("/sse")):
        raise ValueError("Use an HTTP(S) /sse URL without credentials, query or fragment")
    tools = agent["tools"]
    names = {tool["name"] for tool in tools}
    if (len(names) != len(tools) or not {"audit_report", "review_carbon_balance",
            "extract_asset_graph", "reconcile_carbon_documents", "compare_equipment_inventory", "compare_carbon_parameters"} <= names):
        raise ValueError("Duplicate or missing core MCP tools")
    for tool in tools:
        if (tool["source"] != "mcp" or tool["usage"] != server["mcp_server_name"]
                or tool["class_name"] != tool["name"] or tool["params"]
                or tool["name"].startswith(("approve_", "rollback_", "test_"))):
            raise ValueError(f"Unexpected MCP configuration for {tool['name']}")
    skills = agent["skill_names"]
    if len(skills) != 4 or len(set(skills)) != 4:
        raise ValueError("Expected four distinct skills")
    payloads = {}
    for name in skills:
        if not re.fullmatch(r"[a-z][a-z0-9-]{0,63}", name):
            raise ValueError(f"Invalid skill name: {name}")
        text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        if not text.startswith(f"---\nname: {name}\ndescription: ") or "\n---\n" not in text[4:]:
            raise ValueError(f"Missing or inconsistent SKILL.md header: {name}")
        payloads[f"skills/{name}.zip"] = archive({f"{name}/SKILL.md": text.encode("utf-8")})
    config_bytes = (json.dumps(template, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    payloads["EcoAudit-Agent.zip"] = archive({"agent.json": config_bytes, **payloads})
    return payloads


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "dist", help="Destination directory")
    parser.add_argument("--mcp-url", help="SSE endpoint reachable from the Nexent backend")
    parser.add_argument("--check", action="store_true", help="Build and verify in memory, without writing")
    args = parser.parse_args()
    payloads = build(args.mcp_url)
    for name, data in payloads.items():
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if z.testzip() is not None:
                raise ValueError(f"Corrupt ZIP: {name}")
        if not args.check:
            dest = args.out / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        print(f"{name} ({len(data)} bytes)")


if __name__ == "__main__":
    main()
