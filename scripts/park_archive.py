"""Combine explicitly selected Studio revisions in operator-supplied order.

Usage: python scripts/park_archive.py NEW_FOLDER OLD/r2.json NEW/proof-abc.json
Only the resulting local revision goes to the normal grant/consent workflow.
No catalogue discovery, model calls, binding, publication or approval.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecoaudit.intake import analyse, review
from ecoaudit.parser.loader import fingerprint
from ecoaudit.review_pipeline import build_reviews
from ecoaudit.studio.intake import differences
from ecoaudit.studio.intake_package import DOCUMENT_SUFFIXES
from mcp_servers.review_mcp import _doc_path, _loader
from scripts.phase2_bind import prepare


def _source(path):
    p = Path(path)
    if p.is_symlink() or not re.fullmatch(r"(r[1-9]\d*|proof-[A-Za-z0-9_-]+)\.json", p.name):
        raise ValueError("请显式选择 Studio 的 rN.json 或 proof-*.json 版本")
    return p.resolve(strict=True)


def _files(folder, doc):
    if doc["suffix"] not in DOCUMENT_SUFFIXES:
        raise ValueError("原件类型无效")
    for suffix, key in ((doc["suffix"], "sha256"), (".json", "index_sha256")):
        path = _doc_path(folder, doc["code"], suffix)
        if fingerprint(path) != doc[key]:
            raise ValueError("原件或索引版本发生变化，停止归档")
        yield path


def _check_source(path, sha, docs):
    if fingerprint(path) != sha:
        raise ValueError("归档期间所选快照发生变化")
    for doc in docs:
        tuple(_files(path.parent, doc))


def _batch(path, dest, n, registered, by_sha, inventory, *, experience=None):
    sha = fingerprint(path)
    s = json.loads(path.read_text("utf8"))
    if (
        type(s["revision"]) is not int
        or s["revision"] < 1
        or (path.stem.startswith("r") and path.stem != f"r{s['revision']}")
    ):
        raise ValueError("所选快照版本与文件名不一致")
    docs = s["documents"]
    scope, load = _loader(path.parent, docs)
    if len(docs) != len(scope.codes):
        raise ValueError("同一快照包含重复原件编号")
    batch = dict(
        batch=n, revision=s["revision"], snapshot_sha256=sha, sources=[], issues=s.get("issues", [])
    )
    for d in docs:
        code, digest = d["code"], d["sha256"]
        if registered.setdefault(code, digest) != digest:
            raise ValueError("同一原件编号对应不同内容，拒绝合并")
        # Check even duplicates against their OWN index and source.
        idx = scope.load(code, load)
        earlier = by_sha.get(digest)
        batch["sources"].append(
            dict(
                code=code,
                sha256=digest,
                index_sha256=d["index_sha256"],
                added=d.get("added"),
                duplicate=bool(earlier),
            )
        )
        if earlier:
            earlier["batches"].append(n)
            inventory.append(
                dict(
                    name=code,
                    code=earlier["code"],
                    added=n,
                    sha256=digest,
                    status="duplicate",
                    detail="同一原件已归档，保留首次索引及本次来源。",
                )
            )
            continue
        for src in _files(path.parent, d):
            with src.open("rb") as stream, (dest / src.name).open("xb") as output:
                shutil.copyfileobj(stream, output)
        # Rebuild identity and facts from immutable anchors, not earlier
        # cross-document joins, free-text answers or manually supplied names.
        doc = analyse(idx)
        if experience:
            # Re-read this enterprise's own cells. Never import the source enterprise's numbers.
            from ecoaudit.parser.relation_reader import discover
            discover(idx, doc, experience=experience)
        doc.update(added=n, batches=[n], suffix=d["suffix"], index_sha256=d["index_sha256"])
        doc["warnings"] = list(dict.fromkeys(doc["warnings"] + d.get("warnings", [])))
        if d.get("sheets"):
            doc["sheets"] = d["sheets"]
        if any(f.get("provenance") == "semantic_verified" for f in d.get("facts", [])):
            doc["warnings"].append("当前按原件索引重新核算，原批次的辅助读表增补项请回到来源版本复核。")
        by_sha[digest] = doc
        if not any(
            row.get("code") == code and row["status"] == "unread" for row in s.get("inventory", [])
        ):
            inventory.append(
                dict(
                    name=code,
                    code=code,
                    added=n,
                    sha256=digest,
                    status="indexed",
                    detail="已核对来源版本及原件索引。",
                )
            )
    for row in s.get("inventory", []):
        if row["status"] in {"unread", "skipped", "failed"}:
            inventory.append(dict(row, added=n, source_added=row.get("added")))
    _check_source(path, sha, docs)
    return batch, docs


def archive(out, snapshots, *, published_layouts=False):
    """Build cumulative revisions without changing source tasks or granting access."""
    experience = None
    if published_layouts:
        from ecoaudit.evolve.experience import active
        experience = active(Path(__file__).resolve().parents[1] / "out")
        if not experience:
            raise ValueError("暂无正式生效的读表经验")
    sources = [_source(x) for x in snapshots]
    if not sources:
        raise ValueError("请按顺序提供至少一个档案版本")
    dest = Path(out).resolve()
    if dest.exists() or any(dest.is_relative_to(p.parent) for p in sources):
        raise ValueError("请选择原任务之外的全新目录")
    dest.parent.mkdir(parents=True, exist_ok=True)
    registered, by_sha = {}, {}
    batches, inputs, inventory, previous = [], [], [], []
    with TemporaryDirectory(dir=dest.parent, prefix="park-") as tmp:
        work = Path(tmp) / "archive"
        work.mkdir()
        for n, source in enumerate(sources, 1):
            batch, original_docs = _batch(source, work, n, registered, by_sha, inventory, experience=experience)
            batches.append(batch)
            inputs.append((source, batch["snapshot_sha256"], original_docs))
            docs = list(by_sha.values())
            scope, load = _loader(work, docs)
            indexes = scope.indexes(load)
            projects, refused = review(docs, indexes.__getitem__)
            build_reviews(projects, docs, indexes, work, previous)
            snapshot = dict(
                revision=n,
                batches=batches,
                documents=docs,
                inventory=inventory,
                projects=projects,
                refused=refused,
                changes=differences(previous, projects),
                companies=len({p["company"] for p in projects if p["company"]}),
                issues=[f"第{b['batch']}批：{i}" for b in batches for i in b["issues"]],
                received=[d["sha256"] for d in batch["sources"]],
                question="",
                answer="",
                answer_source="local_archive",
            )
            path = work / f"r{n}.json"
            with path.open("x", encoding="utf8") as f:
                json.dump(snapshot, f, ensure_ascii=False, allow_nan=False)
            if docs:
                prepare(path)  # validate the normal caller's read path, without binding
            previous = projects
        for args in inputs:
            _check_source(*args)
        if dest.exists():
            raise FileExistsError("目标目录已存在")
        work.rename(dest)
    return dest / path.name


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("snapshots", type=Path, nargs="+")
    parser.add_argument("--published-layouts", action="store_true", help="将本轮已审批的读表经验用于所选档案")
    options = parser.parse_args()
    final = archive(options.out, options.snapshots, published_layouts=options.published_layouts)
    state = json.loads(final.read_text("utf8"))
    print(final.name, len(state["documents"]), "份独立原件", len(state["projects"]), "个项目，未授权外发")
