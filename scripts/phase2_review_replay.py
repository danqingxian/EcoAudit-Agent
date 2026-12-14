"""Freeze the inputs and parser before opening any new original via the intake API."""

import argparse
import json
from pathlib import Path
import sys
import time
from starlette.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.studio.intake import application
from phase2_first import seal, sha
from phase2_replay import post


def run(manifest, out):
    files = []
    rows = json.loads(manifest.read_text("utf8"))
    for n, r in enumerate(rows):
        path = manifest.parent / r["file"]
        if sha(path) != r["sha256"]:
            raise ValueError("原件与公示来源指纹不一致")
        files.append((f"anonymous-{n+1}", path))
    out.mkdir(parents=True, exist_ok=False)
    seal(
        out / "freeze.json",
        dict(
            inputs=[sha(f) for _, f in files],
            sources={
                p.relative_to(ROOT).as_posix(): sha(p)
                for sub, pat in (("ecoaudit", "*.py"), ("domains", "*.yaml"))
                for p in sorted((ROOT / sub).rglob(pat))
            },
            assessment="仅按公开元数据核对主体、项目名和阶段。另报可定位、可核算、待补证数，不作字段准确率。",
        ),
    )
    with TestClient(application(out)) as c:
        c.get("/intake").raise_for_status()
        start = time.monotonic()
        state = post(c, files)
        seal(out / "result.json", state)
        by_sha = {d["sha256"]: d for d in state["documents"]}
        scores = []
        for r in rows:
            d = by_sha.get(r["sha256"], {})
            p = next((p for p in state["projects"] if d.get("code") in p["codes"]), {})
            audit = p.get("audit", {})
            scores.append(
                dict(
                    file=r["file"],
                    sha256=r["sha256"],
                    parsed=bool(d),
                    match={k: d.get(k) == r[k] for k in ("company", "project", "stage")},
                    facts=len(d.get("facts", [])),
                    graph=audit.get("metrics"),
                    screens=[f["screen"] for f in audit.get("findings", []) if f.get("screen")],
                    plans=len(audit.get("sandbox", {}).get("plans", [])),
                    warnings=d.get("warnings", []),
                )
            )
        seal(
            out / "summary.json",
            dict(scores=scores, seconds=round(time.monotonic() - start, 2), issues=state["issues"]),
        )
        print(scores)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    run(args.manifest, args.out)
