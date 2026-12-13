"""Pre-registered, local-only first exposure to H1..H7. No live LLM or mutable rules."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import datetime
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import zipfile

REPO = Path(__file__).resolve().parents[1]
VAULT = REPO.parent / "Holdout_Blind_Vault_DO_NOT_FEED_GPT"
OUT = REPO / "out" / "day11-12"
REV = "81da67d6797a967f1c6e5ccae616a4598c83a94c"
MANIFEST = "6997f65c4277c68b0b97616422fa773d5a491b542aed3fed1362eb8ba4769182"
STAGES = (("eia", "acceptance"),) * 3 + (("acceptance", "acceptance"),) + (("eia",),) * 3
PROTOCOL = {
    "universe": "11 frozen H files. H1-H3 cross-stage, H4 same-stage, H5-H7 single.",
    "unit": "file and pair, all failures retained; no inferred true negatives",
    "readable": ">=1 nonblank indexed text asset on >=50% of physical pages",
    "layout": "standard read_report. Local OCR added for up to 12 pages with <15 Han characters per file, in order",
    "operational_endpoints": [
        "identity from 81da67d; no externally supplied aliases",
        "per-file equipment and carbon observations, grounded candidate counts, ledger checks",
        "per-pair supported rows, graph links, ranked diagnoses, project-total five-check result",
    ],
    "limits": "No gold labels in vault. Non-empty output measures availability only; no accuracy claim.",
}


def sha(path):
    with path.open("rb") as f:
        return __import__("hashlib").file_digest(f, "sha256").hexdigest()


def dump_once(path, data):
    blob = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=1, default=str) + "\n").encode()
    with path.open("xb") as output:
        output.write(blob)
        output.flush()
        os.fsync(output.fileno())
    return sha256(blob).hexdigest()


def check_sources(vault):
    manifest = vault / "frozen_manifest_sha256.json"
    if sha(manifest) != MANIFEST:
        raise ValueError("manifest drift")
    rows = json.loads(manifest.read_text("utf-8-sig"))
    targets = [r for r in rows if re.fullmatch(r"H[1-7]_.+\.pdf", r["file"], re.I)]
    if len(targets) != 11 or len({r["sha256"] for r in targets}) != 11:
        raise ValueError("expected 11 distinct H files")
    if {p.name for p in vault.glob("*.pdf")} != {r["file"] for r in targets}:
        raise ValueError("PDF set drift")
    result = {}
    for i, kinds in enumerate(STAGES, 1):
        selected = [r for r in targets if r["file"].startswith(f"H{i}_")]
        if len(selected) != len(kinds):
            raise ValueError("wrong pair count")
        for j, (record, stage) in enumerate(zip(selected, kinds, strict=True)):
            path = vault / record["file"]
            if (path.is_symlink() or path.resolve().parent != vault.resolve()
                    or path.stat().st_size != record["bytes"] or sha(path) != record["sha256"]):
                raise ValueError(f"source drift in H{i}")
            result[f"H{i}{'AB'[j]}"] = dict(stage=stage, file=path.name, sha256=record["sha256"])
    return result


def frozen(root):
    data = subprocess.check_output(["git", "archive", "--format=zip", REV], cwd=REPO)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if not root.exists():
            z.extractall(root)
        files = [n for n in z.namelist() if n.startswith(("ecoaudit/", "domains/", "mcp_servers/", "scripts/"))
                 and not n.endswith("/")]
        for name in files:
            if (root / name).read_bytes() != z.read(name):
                raise ValueError("modified frozen source " + name)
        for tree in ("ecoaudit", "domains", "mcp_servers", "scripts"):
            for f in (root / tree).rglob("*"):
                if f.is_file() and "__pycache__" not in f.parts and f.relative_to(root).as_posix() not in files:
                    raise ValueError("unexpected frozen file " + f.name)
    return sha256(data).hexdigest()


def activate(root):
    sys.path.insert(0, str(root.resolve()))
    sys.dont_write_bytecode = True
    import ecoaudit
    if not Path(ecoaudit.__file__).resolve().is_relative_to(root.resolve()):
        raise RuntimeError("wrong algorithm checkout")


def attempt(row, name, fn):
    try:
        result = fn()
        row[name] = result
        return result
    except Exception as e:
        row.setdefault("errors", {})[name] = dict(type=type(e).__name__, message=str(e)[:600])


def graph_steps(row, docs, paths, complete=True):
    from ecoaudit.ontology.graph_store import build_graph, summary, compile_ledger
    from ecoaudit.ontology.phyreg_aligner import align_graph, diagnose_graph
    from ecoaudit.ontology.mining import mine_candidates
    from ecoaudit.ontology.governance import stage_candidates
    from ecoaudit.reason.major_change import assess_major_change
    from ecoaudit.equipment import compare_equipment, _inventory
    from ecoaudit.carbon_compare import compare_carbon
    from ecoaudit.tracer import check_finding
    from mcp_servers.v2_projects import evidence
    indexes = {idx.project_code: idx for idx in docs.values()}
    if len(docs) == 1:
        stage, idx = next(iter(docs.items()))
        attempt(row, "inventory", lambda: _inventory(idx, stage == "acceptance"))
    else:
        attempt(row, "equipment", lambda: compare_equipment(docs["eia"], docs["acceptance"]))
        attempt(row, "carbon", lambda: compare_carbon(docs["eia"], docs["acceptance"]))
    g = build_graph(docs)
    row["graph"] = summary(g)
    mined = attempt(row, "mining", lambda: mine_candidates(indexes, g, max_chunks=0))
    if mined:
        attempt(row, "proposals", lambda: stage_candidates(g, indexes, mined["candidates"], auto_threshold=.95))
    ledger = compile_ledger(g)
    row["lifecycle"] = ledger.lifecycle
    attempt(row, "alignment", lambda: align_graph(g))
    if not complete:
        return
    d = attempt(row, "diagnosis", lambda: diagnose_graph(g, indexes))
    if len(docs) > 1:
        legal = attempt(row, "major", lambda: assess_major_change(g))
        if d and legal:
            class Session:
                def diagnose(self, v, offset, limit):
                    items = d["comparisons"]
                    end = offset + limit
                    return dict(items=items[offset:end], next_offset=end if end < len(items) else None)

                def major_change(self, v):
                    return legal

            session = Session()
            session.indexes = indexes
            payload = attempt(row, "payload", lambda: evidence(session, REV, None))
            if payload and payload["finding"]:
                attempt(row, "gate", lambda: check_finding(payload["finding"], indices=indexes, originals=paths))


def run_doc(code, item, path, folder):
    from ecoaudit.parser.loader import read_report
    from ecoaudit.parser.ocr import ocr_index
    from ecoaudit.cli import check_report
    from ecoaudit.reason.lifecycle import infer_stage
    idx, tables, routing = read_report(path, code)
    han = Counter()
    for a in idx.assets:
        han[a.page] += len(re.findall("[一-龥]", a.text))
    sparse = [p for p in range(1, idx.n_pages + 1) if han[p] < 15]
    row = dict(stage=item["stage"], sha256=item["sha256"], pages=idx.n_pages, sparse=sparse,
               assets_before_ocr=len(idx.assets), ocr_assets=0, ocr_pages=sparse[:12])
    if sparse:
        try:
            extra = ocr_index(path, code, pages=sparse[:12])
            for a in extra.assets:
                idx.add(a)
            row["ocr_assets"] = len(extra.assets)
        except Exception as exc:
            row["errors"] = {"ocr": {"type": type(exc).__name__, "message": str(exc)[:600]}}
    indexed = len({a.page for a in idx.assets if a.text.strip()})
    row.update(assets=len(idx.assets), indexed_pages=indexed, readable=2 * indexed >= idx.n_pages > 0,
               inferred=infer_stage(idx), kinds=dict(Counter(a.kind for a in idx.assets)))
    target = folder / (code + "_assets.json")
    if target.exists():
        raise FileExistsError(target)
    idx.to_json(target)
    row["index_sha256"] = sha(target)
    attempt(row, "audit", lambda: check_report(idx, tables, routing, code, llm=None))
    attempt(row, "analysis", lambda: graph_steps(row, {item["stage"]: idx}, {code: path}))
    return idx, row


def group_job(group, src, vault, folder, root):
    activate(root)
    started = time.monotonic()
    group_result = {"documents": {}}
    docs, paths = {}, {}
    for code, item in src.items():
        if not code.startswith(group):
            continue
        path = vault / item["file"]
        try:
            idx, row = run_doc(code, item, path, folder)
            docs[item["stage"]] = idx
            paths[code] = path
        except Exception as e:
            row = dict(stage=item["stage"], sha256=item["sha256"], readable=False,
                       errors={"parse": dict(type=type(e).__name__, message=str(e)[:600])})
        group_result["documents"][code] = row
    if group in ("H1", "H2", "H3"):
        pair = group_result["pair"] = {}
        if len(docs) == 2:
            attempt(pair, "analysis", lambda: graph_steps(pair, docs, paths))
        else:
            pair["errors"] = {"pair": "missing input"}
    elif group == "H4":
        group_result["excluded_cross_stage"] = "two acceptance documents"
    group_result["seconds"] = round(time.monotonic() - started, 3)
    dump_once(folder / (group + ".json"), group_result)
    return group_result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vault", type=Path, default=VAULT)
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    args = parser.parse_args()
    src = check_sources(args.vault)
    target = args.out / "holdout_first_shot.json"
    if target.exists():
        raise FileExistsError("first-shot record already exists")
    root = args.out / "frozen-81da67d"
    args.out.mkdir(parents=True, exist_ok=True)
    commit_archive = frozen(root)
    folder = args.out / "first"
    folder.mkdir(exist_ok=False)
    now = lambda: datetime.datetime.now().astimezone().isoformat(timespec="seconds")
    pre = dict(protocol=PROTOCOL, start=now(), revision=REV, manifest_sha256=MANIFEST,
               harness=sha(Path(__file__)), archive_sha256=commit_archive, files=src)
    launch = dump_once(folder / "plan.json", pre)
    print("Verified 11/11. Registered", launch, flush=True)
    results = {}
    with ProcessPoolExecutor(args.workers) as pool:
        futures = {pool.submit(group_job, group, src, args.vault, folder, root): group
                   for group in ("H5", "H1", "H2", "H3", "H4", "H6", "H7")}
        for fut in as_completed(futures):
            group = futures[fut]
            try:
                results[group] = fut.result()
            except Exception as exc:
                results[group] = dict(errors={"worker": dict(type=type(exc).__name__, message=str(exc)[:600])})
            print(group, "saved", flush=True)
    if check_sources(args.vault) != src:
        raise ValueError("source drift during trial")
    digest = dump_once(target, dict(**pre, plan_sha256=launch, finish=now(), results=results))
    dump_once(folder / "receipt.json", dict(sha256=digest, plan=launch))
    target.chmod(0o444)
    print("Sealed", digest)


if __name__ == "__main__":
    main()
