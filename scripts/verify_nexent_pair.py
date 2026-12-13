"""Back up a private EcoAudit baseline and verify a private Nexent 2.8.5 pair."""

import argparse
import base64
import datetime
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

if __package__:
    from .import_nexent import MCP, template
    from .nexent_pair_worker import digest
else:
    from import_nexent import MCP, template
    from nexent_pair_worker import digest


HERE = Path(__file__).resolve().parent
OUT = HERE.parent / "out"


def manifest(baseline_id):
    agent, skills = template()
    hashes = {}
    for name, skill in skills.items():
        content = skill["content"]
        for original in skills:
            content = content.replace(original, "coating-" + original)
        hashes["coating-" + name] = digest(content.strip())
    return dict(baseline_id=baseline_id, mcp=MCP, skills=hashes,
                tools=[t["name"] for t in agent["tools"]])


def invoke(mode, config, **kwargs):
    target = "nexent-runtime" if mode == "run" else "nexent-config"
    tag = subprocess.run(["docker", "inspect", "--format", "{{.Config.Image}}", target],
                         capture_output=True, timeout=20, check=True).stdout.strip()
    if not tag.endswith(b"nexent:v2.8.5"):
        raise SystemExit("Expected Nexent v2.8.5")
    worker = (HERE / "nexent_pair_worker.py").read_text("utf-8")
    code = "payload = " + repr(dict(config, mode=mode, **kwargs)) + "\n" + worker
    # No unfiltered container logs, tokens, provider errors or model text on disk.
    result = subprocess.run(["docker", "exec", "-i", "-w", "/opt/backend",
                             target, "python", "-u", "-"], input=code.encode(),
                            capture_output=True, timeout=420)
    lines = result.stdout.decode("utf-8", "replace").splitlines()
    reports = [json.loads(line[7:]) for line in lines if line.startswith("REPORT ")]
    if result.returncode or len(reports) != 1:
        err = next((s for s in lines if s.startswith("CHECK_FAILED ")), "worker failed")
        raise SystemExit(f"{mode}: {err}")
    archive = next((base64.b64decode(s[8:], validate=True)
                    for s in lines if s.startswith("ARCHIVE ")), None)
    return reports[0], archive


def verify_archive(blob, config):
    if not blob:
        raise ValueError("Missing baseline archive")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        files = ["agent.json"] + [f"skills/{name}.zip" for name in config["skills"]]
        if sorted(z.namelist()) != sorted(files) or z.testzip() is not None:
            raise ValueError("Invalid baseline files")
        data = json.loads(z.read("agent.json"))
        aid = config["baseline_id"]
        agent = data["agent_info"][str(aid)]
        if (data["agent_id"] != aid or set(data["agent_info"]) != {str(aid)}
                or agent["name"] != "ecoaudit_coating_review" or agent["managed_agents"]
                or [r["mcp_url"] for r in data["mcp_info"]] != [config["mcp"]]
                or any(t.get("params") for t in agent["tools"])
                or sorted(agent["skill_names"]) != sorted(config["skills"])
                or sorted(t["name"] for t in agent["tools"]) != sorted(config["tools"])):
            raise ValueError("Invalid baseline bindings")
        for name, expected in config["skills"].items():
            with zipfile.ZipFile(io.BytesIO(z.read(f"skills/{name}.zip"))) as skills:
                if skills.namelist() != [f"{name}/SKILL.md"] or skills.testzip() is not None:
                    raise ValueError("Missing skill")
                text = skills.read(f"{name}/SKILL.md").decode("utf8").replace("\r\n", "\n")
                if digest(text.partition("\n---\n")[2].strip()) != expected:
                    raise ValueError("Skill body differs from the private baseline")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-id", type=int, required=True)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="Create private pair and run")
    action.add_argument("--run", action="store_true", help="Only run an existing private pair")
    args = parser.parse_args()
    config = manifest(args.baseline_id)
    before, blob = invoke("backup", config)
    verify_archive(blob, config)
    OUT.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=OUT, prefix="nexent-pair-"))
    backup = folder / "baseline.zip"
    backup.write_bytes(blob)
    verify_archive(backup.read_bytes(), config)
    report = dict(before, archive_sha256=hashlib.sha256(blob).hexdigest(),
                  checked_at=datetime.datetime.now().astimezone().isoformat(timespec="seconds"))
    path = folder / "report.json"

    def save():
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    save()
    print(f"Baseline backup verified: {backup}", flush=True)
    if args.apply or args.run:
        checksum = before["baseline_digest"]
        mode = "install" if args.apply else "inspect"
        verified, _ = invoke(mode, config, checksum=checksum)
        report["pair"] = verified["pair"]
        save()
        print("Private snapshots verified", verified["pair"], flush=True)
        try:
            report["runtime"], _ = invoke("run", config, pair=verified["pair"])
        finally:
            save()
            after, _ = invoke("inspect", config, checksum=checksum)
            report["unchanged"] = after == verified
            save()
        if not report["unchanged"] or not report["runtime"]["passed"]:
            raise SystemExit(f"Verification failed: {path}")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
