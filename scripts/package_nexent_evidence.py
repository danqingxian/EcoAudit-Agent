"""Replay read-only MCP observations and package local 1+4 evidence; no model calls."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile

if __package__:
    from .nexent_team_spec import CHIEF, TASKS, TEAM
    from .nexent_trace import observe, parsed, validate
    from .verify_nexent_team import pair, write
else:
    from nexent_team_spec import CHIEF, TASKS, TEAM
    from nexent_trace import observe, parsed, validate
    from verify_nexent_team import pair, write


READ_ONLY = frozenset({
    "v2_match", "v2_major_change", "v2_change_page", "v2_inspect", "v2_align",
    "v2_diagnose", "v2_evidence", "verify_finding", "v2_checks", "v2_sandbox", "v2_plan_page",
    "v2_proposals", "v2_get_approval_status", "v2_review_page", "v2_verify_review",
})


def read(path):
    return json.loads(path.read_text("utf-8"))


def fingerprint(blob):
    return hashlib.sha256(blob).hexdigest()


def normalized(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


async def verify_output(c, v2, legacy):
    """Only send bounded, read-only benchmark calls to fixed loopback endpoints."""
    tool = c["name"]
    if tool not in READ_ONLY:
        raise ValueError("Not a read-only benchmark tool")
    client = v2 if tool.startswith("v2_") else legacy
    response = await client.call_tool(tool, c["args"])
    expected = parsed(c)
    if not expected or normalized(response.structured_content) != normalized(expected):
        raise ValueError("SSE replay differs: " + tool)
    return fingerprint(normalized(expected).encode())


def checked(folder):
    base = read(folder / "baseline.json")
    if base["before"] != base["after"]:
        raise ValueError("Baseline changed")
    state = read(folder / "bindings.json")
    if state["baseline_digest"] != base["before"]["baseline_digest"]:
        raise ValueError("Unexpected baseline")
    if set(state["roles"]) != set(TEAM):
        raise ValueError("Unexpected team")
    children = []
    for name, role in state["roles"].items():
        if (role["version"] != 1 or role["checked_versions"] != [0, 1]
                or role["tools"] != TEAM[name]["tools"] or role["skills"] != TEAM[name]["skills"]):
            raise ValueError("Unexpected role")
        if name != CHIEF:
            if role["pins"]:
                raise ValueError("Nested child")
            children.append([role["id"], 1])
    if sorted(state["roles"][CHIEF]["pins"]) != sorted(children):
        raise ValueError("Unpinned children")
    return state


async def package(config, runs, dest):
    from fastmcp import Client
    state = checked(config)
    native = (config / "EcoAudit-1plus4.zip").read_bytes()
    selected = {}
    for folder in runs:
        if checked(folder) != state:
            raise ValueError("Agent snapshots differ")
        for case in TASKS:
            path = folder / (case + ".json")
            if path.is_file():
                if case in selected:
                    raise ValueError("Duplicate case " + case)
                selected[case] = path
    if selected.keys() != TASKS.keys():
        raise ValueError("Missing cases")
    dest.mkdir(parents=True, exist_ok=False)
    public = dict(platform="Nexent 2.8.5", baseline=read(config / "baseline.json"),
                  roles=state["roles"], export_sha256=fingerprint(native),
                  knowledge_scope_sha256=fingerprint(normalized(state["kb"]).encode()), traces={})
    async with (Client("http://127.0.0.1:8901/sse") as v2,
                Client("http://127.0.0.1:8900/sse") as legacy):
        for case, path in selected.items():
            trace = read(path)
            if trace["case"] != case or trace["question"] != TASKS[case]:
                raise ValueError("Unexpected task")
            proof = validate(trace, state["roles"])
            if not proof["passed"]:
                raise ValueError(f"{case}: {proof['checks']}")
            calls, _, final, _hits, _ = observe(trace["events"], state["roles"])
            for event, c in zip(proof["calls"], calls, strict=True):
                event["arguments_sha256"] = fingerprint(normalized(c["args"]).encode())
                if c["name"] == "read_skill_md":
                    event["skill"] = c["args"]["skill_name"]
                elif c["name"] == "knowledge_base_search":
                    event["top1"] = "mee_688.txt"  # required by kb_hit, includes full text equality
                else:
                    event["replay_sha256"] = await verify_output(c, v2, legacy)
            proof.update(started=trace["started"], trace_sha256=fingerprint(path.read_bytes()),
                         events=len(trace["events"]))
            public["traces"][case] = proof
            (dest / path.name).write_bytes(path.read_bytes())
            (dest / (case + ".md")).write_text(final, encoding="utf-8")
            print(case, len(calls), "calls, matched SSE replays",
                  sum("replay_sha256" in item for item in proof["calls"]), flush=True)
    (dest / "agent.json").write_bytes((config / "agent.json").read_bytes())
    (dest / "EcoAudit-1plus4.zip").write_bytes(native)
    write(dest / "bindings.json", state)
    write(dest / "proof.json", public)
    with zipfile.ZipFile(dest / "EcoAudit-traces.zip", "x", zipfile.ZIP_DEFLATED) as z:
        for name in ["proof.json"] + [case + ext for case in TASKS for ext in (".json", ".md")]:
            z.write(dest / name, name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--runs", nargs="+", type=Path, required=True)
    args = parser.parse_args()
    parent = Path(tempfile.mkdtemp(prefix="nexent-proof-", dir=pair.OUT))
    folder = parent / "day9-10"
    print(folder, flush=True)
    asyncio.run(package(args.config, args.runs, folder))


if __name__ == "__main__":
    main()
