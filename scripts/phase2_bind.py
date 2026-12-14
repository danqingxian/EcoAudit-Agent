"""Explicit local operator grant for one complete, immutable Studio revision."""

import argparse
import json
from pathlib import Path
import secrets
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecoaudit.intake import analyse, review
from ecoaudit.parser.loader import fingerprint
from ecoaudit.review_pipeline import build_reviews
from mcp_servers.review_mcp import _loader


def prepare(path, rebuild=False):
    path = Path(path).resolve(strict=True)
    root = path.parent
    s = json.loads(path.read_text("utf8"))
    docs = s["documents"]
    scope, load = _loader(root, docs)
    idx = scope.indexes(load)
    if not docs or len(docs) != len(idx):
        raise ValueError("未找到独立的授权文档")
    if rebuild:
        for d in docs:
            d.update(analyse(idx[d["code"]]))
        projects, s["refused"] = review(docs, idx.__getitem__)
        previous = []
        prior = root / f"r{s['revision']-1}.json"
        if s["revision"] > 1 and prior.exists():
            old = json.loads(prior.read_text("utf8"))["documents"]
            allowed = {d["code"]: d for d in docs}
            if all(d["code"] in allowed and allowed[d["code"]]["sha256"] == d["sha256"] for d in old):
                earlier = [allowed[d["code"]] for d in old]
                prev, _ = review(earlier, idx.__getitem__)
                previous = build_reviews(prev, earlier, idx, root)
        s["projects"] = build_reviews(projects, docs, idx, root, previous)
        s["answer"] = ""
        path = root / ("proof-" + secrets.token_hex(10) + ".json")
        with path.open("x", encoding="utf8") as f:
            json.dump(s, f, ensure_ascii=False, allow_nan=False)
    if not s["projects"] or not all(p.get("audit", {}).get("key") for p in s["projects"]):
        raise ValueError("缺少审核版本")
    return dict(file=str(path), sha256=fingerprint(path), documents=sorted(scope.digests.values()))


def bind(grant, binding):
    target = Path(binding)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix("." + secrets.token_hex(8) + ".pending")
    tmp.write_text(json.dumps(grant, ensure_ascii=False), "utf8")
    tmp.replace(target)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("--binding", type=Path, required=True)
    cli.add_argument(
        "--rebuild",
        action="store_true",
        help="recompute from immutable indexes without overwriting the earlier revision",
    )
    args = cli.parse_args()
    grant = prepare(args.snapshot, args.rebuild)
    bind(grant, args.binding)
    print("已绑定", len(grant["documents"]), "份原件", grant["sha256"])
