"""Auditable paired trial over authorized Studio snapshots, no answer keys in the runner.

Use with public sources cleared for Nexent. The four arms share the same
candidate extraction, ledger, private runtime and verification budget.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.intake import review
from ecoaudit.parser.evidence_grid import restore
from ecoaudit.parser.relation_experience import validate
from ecoaudit.parser.relation_reader import discover
from ecoaudit.review_pipeline import build_reviews
from mcp_servers.review_mcp import _loader
from scripts.park_archive import _source, _batch
from scripts.park_learning import sealed
from scripts.park_reader import reader
from scripts.park_team_probe import probe
from scripts.phase2_first import seal, sha

QUESTION = "这家厂刚把材料交过来，帮我看看有没有问题，哪些地方要找他们再核实一下？"


def freeze():
    paths = sorted(
        p
        for folder in ("ecoaudit", "domains", "mcp_servers", "scripts", "skills")
        for p in (ROOT / folder).rglob("*")
        if p.is_file() and p.suffix.lower() in (".py", ".yaml", ".yml", ".md", ".html")
    )
    return {str(p.relative_to(ROOT).as_posix()): sha(p) for p in paths}


def prepare_grid(snapshot, target):
    """Restore once. Re-read the same immutable index in every experiment."""
    path = _source(snapshot)
    target.mkdir(parents=True, exist_ok=False)
    sources, inventory = {}, []
    batch, _ = _batch(path, target, 1, {}, sources, inventory)
    docs = list(sources.values())
    if not docs:
        raise ValueError("没有可读取的材料")
    scope, load = _loader(target, docs)
    for d in docs:
        c = d["code"]
        idx = scope.load(c, load)
        d["structure"] = restore(idx, target / (c + d["suffix"]))
        index = target / (c + ".json")
        idx.to_json(index)
        d["index_sha256"] = sha(index)
    seal(
        target / "r1.json",
        dict(revision=1, documents=docs, issues=batch["issues"], inventory=inventory, batches=[batch]),
    )


def arm(source, target, name, experience):
    if name not in {"A", "B", "C", "D"}:
        raise ValueError("未知实验组")
    base = sealed(source)
    target.mkdir(parents=True, exist_ok=False)
    local = target / "snapshot"
    local.mkdir()
    start = time.monotonic()
    inventory, sources = [], {}
    batch, _ = _batch(_source(source), local, 1, {}, sources, inventory)
    docs = list(sources.values())
    scope, load = _loader(local, docs)
    indexes = scope.indexes(load)
    model = reader() if name in ("C", "D") else None
    for d in docs:
        c = d["code"]
        d["structure"] = next(x["structure"] for x in base["documents"] if x["code"] == c)
        discover(indexes[c], d, model, experience=experience if name in ("B", "D") else None)
    projects, refused = review(docs, indexes.__getitem__)
    build_reviews(projects, docs, indexes, local)
    seal(
        local / "r1.json",
        dict(
            revision=1,
            documents=docs,
            projects=projects,
            inventory=inventory,
            refused=refused,
            issues=batch["issues"],
            batches=[batch],
            question=QUESTION,
            answer="",
            changes=[],
        ),
    )
    seal(
        target / "reader.json",
        dict(
            arm=name,
            source=sha(source),
            seconds=round(time.monotonic() - start, 2),
            receipts=[d["relations"] for d in docs],
        ),
    )
    return local / "r1.json"


def run(source, target, name, experience, port):
    snapshot = arm(source, target, name, experience)
    probe(snapshot, target / "run", QUESTION, port=port)


def reviewed_layout(snapshot, target, keys, reviewer):
    """Create an unpublished template from operator-selected, checked source rows."""
    from ecoaudit.parser.header_inference import learn_layout

    source = _source(snapshot)
    state = sealed(source)
    if len(state["documents"]) != 1 or not keys:
        raise ValueError("需指定单一来源版本和已复核的组")
    doc = state["documents"][0]
    scope, load = _loader(source.parent, [doc])
    idx = scope.load(doc["code"], load)
    profile = learn_layout(doc, idx, keys, reviewer=reviewer)
    seal(target, profile)
    return profile["version"]


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("source", type=Path)
    p.add_argument("target", type=Path)
    p.add_argument("--arm", choices=list("ABCD"))
    p.add_argument("--experience", type=Path)
    p.add_argument("--version")
    p.add_argument("--allow-nexent-text", action="store_true")
    p.add_argument("--port", type=int, choices=(8914, 8915, 8917), default=8915)
    p.add_argument("--reviewed-layout", nargs="+", help="人工逐项核对过的来源分组键，仅生成本地试用经验")
    p.add_argument("--reviewer")
    opts = p.parse_args()
    if opts.reviewed_layout:
        if not opts.reviewer or opts.arm:
            p.error("复核试用经验需提供复核人，不能与评测混用")
        print(reviewed_layout(opts.source, opts.target, opts.reviewed_layout, opts.reviewer))
    elif not opts.arm:
        prepare_grid(opts.source, opts.target)
    else:
        if not opts.experience or not opts.version or not opts.allow_nexent_text:
            p.error("需要锁定试用版本和授权 Nexent 文字处理")
        knowledge = sealed(opts.experience)
        validate(knowledge, expected=opts.version)
        run(opts.source, opts.target, opts.arm, knowledge, opts.port)
