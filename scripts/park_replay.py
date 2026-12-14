"""Seal a genuine first upload or re-run the same public inputs without rewriting history."""

import argparse
import json
from pathlib import Path
import sys
import time
import zipfile

from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.studio.intake import application
from phase2_first import sha, seal
from phase2_replay import post


def run(files, out, bundle=False, model=False, *, trial=None):
    if trial and model:
        raise ValueError("试用和模型须分组")
    zipped = len(files) == 1 and files[0].suffix.lower() == ".zip"
    if zipped:
        bundle = True
    out.mkdir(parents=True, exist_ok=False)
    seal(
        out / "freeze.json",
        {
            "inputs": [sha(f) for f in files],
            "sources": {
                str(p.relative_to(ROOT)): sha(p)
                for tree in ("ecoaudit", "domains", "mcp_servers")
                for p in sorted((ROOT / tree).rglob("*"))
                if p.suffix in (".py", ".yaml")
            },
            "bundle": bundle,
            "model": model,
            "trial_version": trial[1] if trial else None,
        },
    )
    with TestClient(application(out, trial=trial)) as c:
        c.get("/intake").raise_for_status()
        start = time.monotonic()
        if bundle:
            archive = out / "materials.zip"
            if zipped:
                import shutil

                shutil.copyfile(files[0], archive)
                if sha(archive) != sha(files[0]):
                    raise ValueError("ZIP 复制校验失败")
            else:
                with zipfile.ZipFile(archive, "x") as z:
                    for i, f in enumerate(files):
                        z.write(f, f"资料/材料{i+1}{f.suffix.lower()}")
            with archive.open("rb") as f:
                res = c.post(
                    "/api/intake",
                    files={"files": ("资料.zip", f, "application/zip")},
                    data={
                        "model": "nexent" if model == "nexent" else "on" if model else "off",
                        "trial": "on" if trial else "off",
                    },
                    headers={"X-Intake": "1"},
                )
                res.raise_for_status()
            while time.monotonic() - start < 1800:
                state = c.get("/api/intake").json()
                if not state["busy"]:
                    break
                time.sleep(1)
            else:
                raise TimeoutError
        else:
            if model or trial or any(f.suffix.lower() != ".pdf" for f in files):
                raise ValueError("Use --bundle to process mixed files or enable model assistance")
            state = post(c, [(str(i), f) for i, f in enumerate(files)])
        seal(out / "result.json", state)
        summary = dict(
            seconds=round(time.monotonic() - start, 2),
            documents=len(state["documents"]),
            projects=len(state["projects"]),
            issues=state["issues"],
        )
        seal(out / "summary.json", summary)
        print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("out", type=Path)
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--bundle", action="store_true")
    ap.add_argument(
        "--model", action="store_true", help="Authorize model assistance on the supplied documents"
    )
    ap.add_argument("--allow-nexent-text", action="store_true")
    ap.add_argument("--trial-vocabulary", type=Path)
    ap.add_argument("--version")
    args = ap.parse_args()
    if bool(args.trial_vocabulary) != bool(args.version) or (args.model and args.allow_nexent_text):
        ap.error("请独立指定试用词表和版本，或选择一种读表方式")
    trial = None
    if args.trial_vocabulary:
        from scripts.park_learning import sealed

        trial = (sealed(args.trial_vocabulary), args.version)
    run(args.files, args.out, args.bundle, "nexent" if args.allow_nexent_text else args.model, trial=trial)
