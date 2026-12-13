"""Publish or verify private EcoAudit 1+4 on the local Nexent 2.8.5 stack."""
import argparse
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile

if __package__:
    from . import nexent_team_spec as spec, verify_nexent_pair as pair
    from .build_skills import archive
else:
    import nexent_team_spec as spec
    import verify_nexent_pair as pair
    from build_skills import archive


def call(mode, cfg, *, natural=False, **extra):
    target = "nexent-runtime" if mode == "run" else "nexent-config"
    tag = subprocess.run(["docker", "inspect", "--format", "{{.Config.Image}}", target],
                         capture_output=True, timeout=20, check=True).stdout.strip()
    if not tag.endswith(b"nexent:v2.8.5"):
        raise SystemExit("Nexent 2.8.5 required")
    # Ship the two reviewed modules over stdin. No tokens, credentials or container writes.
    code = "import types,sys,traceback,json\n"
    modules = ["nexent_pair_worker", "nexent_team_worker"]
    if natural:
        modules.append("nexent_natural_worker")
    for key in modules:
        src = (pair.HERE / (key + ".py")).read_text("utf-8")
        code += (f"mod=sys.modules[{key!r}]=types.ModuleType({key!r})\n"
                 f"exec(compile({src!r},{key!r},'exec'),mod.__dict__)\n")
    code += "payload = " + repr(dict(cfg, mode=mode, **extra)) + "\n" + """
try:
    result = mod.execute(payload)
    print("REPORT " + json.dumps(result), flush=True)
except Exception as exc:
    frames = traceback.extract_tb(exc.__traceback__)
    detail = str(exc) if isinstance(exc,sys.modules["nexent_pair_worker"].CheckError) else type(exc).__name__
    print("CHECK_FAILED",detail,[(f.filename.split("/")[-1],f.lineno) for f in frames[-6:]])
    raise SystemExit(1)
"""
    proc = subprocess.run(["docker", "exec", "-i", "-w", "/opt/backend", target,
                           "python", "-u", "-"], input=code.encode(),
                          timeout=1500 if mode == "run" else 240, capture_output=True)
    lines = proc.stdout.decode("utf-8", "replace").splitlines()
    reports = [s[7:] for s in lines if s.startswith("REPORT ")]
    if proc.returncode or len(reports) != 1:
        err = next((s for s in lines if s.startswith("CHECK_FAILED ")), "worker failed")
        raise SystemExit(f"{mode}: {err}")
    return json.loads(reports[0])


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_export(folder, native, cfg, roles, *, root=spec.CHIEF, extra_servers=(), filename="EcoAudit-1plus4.zip"):
    data = native["config"]
    if (data["agent_id"] != roles[root]["id"] or len(data["agent_info"]) != len(roles)
            or {row["mcp_url"] for row in data["mcp_info"]} != {spec.URL, pair.MCP, *extra_servers}
            or set(native["skills"]) != set(cfg["new_skills"])):
        raise ValueError("Unexpected native export")
    for name, role in roles.items():
        item = data["agent_info"][str(role["id"])]
        if (item["name"] != name or sorted(item["skill_names"]) != sorted(role["skills"])
                or sorted(t["name"] for t in item["tools"]) != sorted(role["tools"])
                or sorted(item["managed_agents"]) != sorted(pin[0] for pin in role["pins"])):
            raise ValueError("Incomplete native role " + name)
    write(folder / "agent.json", data)
    files = {"agent.json": (folder / "agent.json").read_bytes()}
    for name, encoded in native["skills"].items():
        blob = base64.b64decode(encoded, validate=True)
        with zipfile.ZipFile(io.BytesIO(blob)) as nested:
            path = f"{name}/SKILL.md"
            if nested.namelist() != [path] or nested.testzip():
                raise ValueError("Invalid skill archive " + name)
            text = nested.read(path).decode("utf-8").replace("\r\n", "\n")
            if text.partition("\n---\n")[2].strip() != cfg["new_skills"][name]["content"]:
                raise ValueError("Skill export drift " + name)
        files["skills/" + name + ".zip"] = blob
    bundle = archive(files)
    (folder / filename).write_bytes(bundle)
    return hashlib.sha256(bundle).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--knowledge-id", type=int, required=True)
    parser.add_argument("--baseline-id", type=int, default=3)
    parser.add_argument("--apply", action="store_true", help="Add missing private resources and sync v2 tool descriptions")
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--run", choices=[*spec.TASKS, "all"])
    args = parser.parse_args()
    base = pair.manifest(args.baseline_id)
    before, blob = pair.invoke("backup", base)
    pair.verify_archive(blob, base)
    pair.OUT.mkdir(exist_ok=True)
    folder = Path(tempfile.mkdtemp(dir=pair.OUT, prefix="nexent-team-"))
    print("Run folder", folder, flush=True)
    (folder / "baseline.zip").write_bytes(blob)
    cfg = dict(base, service=spec.SERVICE, url=spec.URL, knowledge_id=args.knowledge_id,
               team=spec.TEAM, checksum=before["baseline_digest"], chief=spec.CHIEF,
               new_skills=spec.skill_manifest())
    try:
        mode = "install" if args.apply else ("export" if args.export else "inspect")
        state = call(mode, cfg)
        native = state.pop("export", None)
        write(folder / "bindings.json", state)
        if native:
            print("Native ZIP sha256", save_export(folder, native, cfg, state["roles"]))
        print("Draft + V1 verified", {k: v["id"] for k, v in state["roles"].items()}, flush=True)
        failed = []
        if args.run:
            for case in (spec.TASKS if args.run == "all" else [args.run]):
                start = datetime.now(timezone.utc).isoformat(timespec="seconds")
                trace = call("run", cfg, **state, question=spec.TASKS[case])
                trace.update(case=case, started=start)
                write(folder / (case + ".json"), trace)
                if __package__:
                    from .nexent_trace import validate
                else:
                    from nexent_trace import validate
                proof = validate(trace, state["roles"])
                write(folder / (case + ".proof.json"), proof)
                print(case, trace["seconds"], proof["checks"], flush=True)
                if not proof["passed"]:
                    failed.append(case)
            if call("inspect", cfg) != state:
                raise SystemExit("Snapshot drift after run")
        if failed:
            raise SystemExit("Failed verification: " + ", ".join(failed))
    finally:
        after, blob = pair.invoke("backup", base)
        pair.verify_archive(blob, base)
        write(folder / "baseline.json", dict(before=before, after=after))
        if before != after:
            raise SystemExit("Baseline drift")


if __name__ == "__main__":
    main()
