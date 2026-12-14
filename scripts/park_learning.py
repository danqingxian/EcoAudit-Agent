"""Rebuild one private revision with the same source indexes and one isolated reader arm."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecoaudit.intake import review
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.table_learning import discover, vocabulary, validate_profile
from ecoaudit.review_pipeline import build_reviews
from ecoaudit.review_gate import verify
from mcp_servers.review_mcp import _loader
from scripts.park_archive import _batch, _source
from scripts.phase2_bind import prepare
from scripts.phase2_first import seal


def sealed(path):
    if not path.is_file() or fingerprint(path) != path.with_suffix(".sha256").read_text("utf8").strip():
        raise ValueError("封存记录指纹不符")
    return json.loads(path.read_text("utf8"))


def replay(snapshot, target, *, pointers=None, profile=None, version=None, client=None):
    """Use no cross-company facts. Recalculate findings on the receiving project's cells."""
    if sum(x is not None for x in (pointers, profile, client)) > 1:
        raise ValueError("每次只运行一个读表模式")
    if profile is not None:
        validate_profile(profile, version)
    path = _source(snapshot)
    target.mkdir(exist_ok=False, parents=True)
    root = target / "private-intake" / "local"
    root.mkdir(parents=True)
    sources, inventory = {}, []
    batch, _ = _batch(path, root, 1, {}, sources, inventory)
    docs = list(sources.values())
    scope, load = _loader(root, docs)
    indexes = scope.indexes(load)
    for d in docs:
        code = d["code"]
        if pointers is not None:
            saved = sealed(pointers / (code + ".json"))
            if d["sha256"] != saved["sha256"] or any(m["origin"] != "model" for m in saved["column_maps"]):
                raise ValueError("模型指针与原件不一致")
            d.update(column_maps=saved["column_maps"], column_audit=saved["summary"])
        elif profile is not None or client is not None:
            discover(indexes[code], root / (code + d["suffix"]), d, client, preview=profile, expected=version)
        if d.get("column_maps"):
            seal(
                target / (code + ".json"),
                dict(
                    sha256=d["sha256"],
                    column_maps=d["column_maps"],
                    summary=d["column_audit"],
                    vocab=vocabulary(d),
                ),
            )
    projects, refused = review(docs, indexes.__getitem__)
    build_reviews(projects, docs, indexes, root)
    state = dict(
        revision=1,
        batches=[batch],
        documents=docs,
        inventory=inventory,
        projects=projects,
        refused=refused,
        changes=[],
        companies=len({p["company"] for p in projects if p["company"]}),
        issues=batch["issues"],
        received=list(sources),
        question="",
        answer="",
        answer_source="local_archive",
    )
    checked = []
    for p in projects:
        audit = p["audit"]
        refs = {k: indexes[k] for k in p["codes"]}
        for row in audit["findings"]:
            if row.get("kind") in {
                "box_fresh",
                "waste_columns",
                "waste_stock",
                "production_scope",
                "equipment_volume",
                "period_question",
                "period_repeat",
                "wastewater_route",
                "period_discrepancy",
                "annual_note",
                "waste_sum",
            }:
                result = verify(row, refs, docs, audit["references"])
                checked.append(
                    dict(kind=row["kind"], text=row["text"], checks=result["checks"], status=result["status"])
                )
    snapshot = root / "r1.json"
    seal(snapshot, state)
    prepare(snapshot)
    seal(
        target / "checks.json",
        dict(
            source=batch["snapshot_sha256"],
            version=version,
            reader=[d.get("column_audit") for d in docs],
            rows=checked,
        ),
    )
    seal(target / "result.json", state)
    return checked


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("snapshot", type=Path)
    cli.add_argument("target", type=Path)
    mode = cli.add_mutually_exclusive_group()
    mode.add_argument("--pointers", type=Path)
    mode.add_argument("--profile", type=Path)
    mode.add_argument("--allow-nexent-text", action="store_true")
    cli.add_argument("--version")
    options = cli.parse_args()
    if bool(options.version) != bool(options.profile):
        cli.error("词表与独立锁定的版本必须一同指定")
    client = None
    if options.allow_nexent_text:
        from scripts.park_reader import reader

        client = reader()
    rows = replay(
        options.snapshot,
        options.target,
        pointers=options.pointers,
        client=client,
        profile=sealed(options.profile) if options.profile else None,
        version=options.version,
    )
    print(len(rows), "项专项对照", sum(x["status"] == "拒绝" for x in rows), "项核验拒绝")
