"""Local Nexent natural-language study, isolated runs and protected first outcomes."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import random
from contextlib import contextmanager
import os
import shutil
import socket
import subprocess
import sys
import time

from . import nexent_team_spec as v1, verify_nexent_pair as pair
from .nexent_natural_spec import BUDGET, COMMON, QUESTIONS, FLAT, CHIEF, policy, skills
from .verify_nexent_team import call


def read(path):
    return json.loads(path.read_text("utf-8"))


def save(path, obj):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def config(original, revision=False):
    team, flat = policy()
    plan = dict(pair.manifest(3), team=v1.TEAM, new_skills=v1.skill_manifest(),
                chief=CHIEF, service=v1.SERVICE, url=v1.URL, knowledge_id=1,
                policy=team, flat=flat, natural_skills=skills(),
                v1=original["roles"], checksum=original["baseline_digest"])
    if revision:
        from .natural_revision import revised
        plan.update(revision=True, parent_policy=team, parent_flat=flat)
        plan["policy"], plan["flat"] = revised()
    return plan


def schedule(revision=False):
    rng = random.Random(8112)
    cases = list(QUESTIONS)
    rng.shuffle(cases)
    jobs = []
    for case in cases:
        arms = ["legacy", "flat", "team"] if case in COMMON else ["flat", "team"]
        rng.shuffle(arms)
        jobs.extend((case, a) for a in arms)
    return [(q, a) for q, a in jobs if not revision or a != "legacy"]


def study(plan):
    return dict(questions=QUESTIONS, legacy_subset=COMMON, budget=BUDGET, jobs=schedule(plan.get("revision", False)),
                policy_sha256=sha([plan["policy"], plan["flat"], plan["natural_skills"]]),
                baseline_digest=plan["checksum"])


@contextmanager
def isolated_service(folder, key):
    """Parsing is a write in the old service. Use fresh per-run caches for every arm."""
    cache = folder / (key + ".cache")
    cache.mkdir()
    for source in pair.OUT.glob("*_assets.json"):
        if source.is_file() and not source.is_symlink():
            shutil.copyfile(source, cache / source.name)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    from .holdout_freeze import frozen
    frozen_root = pair.OUT / "day11-12" / "frozen-81da67d"
    if not frozen_root.is_dir():
        frozen(frozen_root)
    # Close the real Python listener even under the Windows venv redirector.
    entry = ("import threading,sys,os,runpy;"
             "threading.Thread(target=lambda:(sys.stdin.buffer.read(),os._exit(0)),daemon=True).start();"
             "runpy.run_path('mcp_servers/ecoaudit_mcp.py',run_name='__main__')")
    proc = subprocess.Popen([sys.executable, "-X", "utf8", "-c", entry,
                             "--service", "all", "--host", "127.0.0.1", "--port", str(port)],
                            stdin=subprocess.PIPE, cwd=frozen_root, env=dict(os.environ, ECOAUDIT_OUT=str(cache.resolve()),
                            ECOAUDIT_REPORTS=str(pair.OUT.parent / "reports")),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for _ in range(160):
            if proc.poll() is not None:
                raise RuntimeError("Study server unavailable")
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=.2):
                    break
            except OSError:
                time.sleep(.25)
        else:
            raise TimeoutError("Study server startup")
        yield port
    finally:
        proc.stdin.close()
        proc.wait(timeout=15)


def run(folder, state, case, arm):
    key = f"{case}-{arm}"
    # Deliberately exclude the answer key, other questions and test IDs from the runtime.
    request = dict(pair.manifest(3), budget=BUDGET, arm=arm, roles=state["roles"],
                   kb=state["kb"], question=QUESTIONS[case], flat=FLAT, chief=CHIEF)
    started = datetime.now(timezone.utc).isoformat(timespec="seconds")
    save(folder / (key + ".start.json"), dict(question_sha256=sha(QUESTIONS[case]), started=started))
    try:
        with isolated_service(folder, key) as port:
            result = call("run", request, natural=True, legacy_port=port)
    except (SystemExit, Exception) as exc:
        print(key, type(exc).__name__, str(exc)[:220] if isinstance(exc, SystemExit) else "", flush=True)
        result = dict(status="worker_error", error=type(exc).__name__, ledger=[], tools=[], events=[])
    save(folder / (key + ".json"), dict(result, started=started, arm=arm, case=case,
                                       question_sha256=sha(QUESTIONS[case])))
    print(key, result["status"], result.get("seconds"), len(result["ledger"]),
          [t["name"] for t in result["tools"]], flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--v1", type=Path, required=True, help="verified day 9 V1 export directory")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--resume-install", action="store_true", help="only for interrupted private upgrade")
    ap.add_argument("--batch", help="new study name under out/day11-12")
    ap.add_argument("--jobs", type=int, default=2, choices=(1, 2, 3))
    ap.add_argument("--revision", action="store_true", help="post-study revision, rerun all nine matched questions on both v2 arms")
    args = ap.parse_args()
    cfg = config(read(args.v1 / "bindings.json"), args.revision)
    out = pair.OUT / "day11-12"
    out.mkdir(exist_ok=True, parents=True)
    if args.apply:
        pair.verify_archive((args.v1 / "baseline.zip").read_bytes(), pair.manifest(3))
    state = call("install" if args.apply else "inspect", cfg, natural=True, resume=args.resume_install)
    print("Verified", {k: (v["id"], v["version"]) for k, v in state["roles"].items()}, flush=True)
    if not args.batch:
        return
    if Path(args.batch).name != args.batch or args.batch in {".", ".."}:
        raise ValueError("Invalid study name")
    folder = out / args.batch
    folder.mkdir()
    save(folder / "bindings.json", state)
    from .holdout_freeze import frozen
    frozen(out / "frozen-81da67d")
    protocol = pair.OUT.parent / "docs/day11-12-protocol.md"
    save(folder / "protocol.json", dict(study(cfg), revision=args.revision, jobs_parallel=args.jobs,
         scoring_sha256=hashlib.sha256(protocol.read_bytes()).hexdigest()))
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        work = [pool.submit(run, folder, state, case, arm) for case, arm in schedule(args.revision)]
        for job in as_completed(work):
            job.result()
    if call("inspect", cfg, natural=True) != state:
        raise RuntimeError("Bindings changed during study")
    save(folder / "verified.json", dict(unchanged=True, binding_sha256=sha(state)))


if __name__ == "__main__":
    main()
