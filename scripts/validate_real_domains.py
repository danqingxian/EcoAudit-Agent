"""Replay the nine external originals by hash. Never export file names, quotes or OCR caches."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from domains.gov_budget_audit.real import fiscal_checks
from domains.mfg_bom_audit.real import acceptance_checks, contract_checks, quote_checks
from domains.real_documents import audit
from ecoaudit.core.domain_registry import digest
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.loader import fingerprint, index_any
from ecoaudit.parser.ocr import ocr_index, read_cell
from ecoaudit.parser.text_layers import index_text_layers

MANIFEST = json.loads((ROOT / "domains/real_fingerprints.json").read_text(encoding="utf8"))
DEFAULT = ROOT.parent / "Cross_Industry_Real_Samples"
LOCAL = ROOT / "out/real_domains"


def originals(folder):
    if not folder.is_dir():
        raise FileNotFoundError("请通过 --root 或 ECOAUDIT_REAL_SAMPLES 指向本地真实样本文件夹")
    names = {r["sha256"]: code for code, r in MANIFEST.items()}
    paths = {}
    for path in folder.iterdir():
        if path.is_file() and path.suffix.lower() in (".pdf", ".html"):
            code = names.get(fingerprint(path))
            if code:
                paths[code] = path
    missing = sorted(MANIFEST.keys() - paths.keys())
    if missing:
        raise ValueError(f"以下原件缺失或 SHA-256 不符：{', '.join(missing)}")
    return paths


def _read_ocr(path, code, cache, fresh):
    """Cached OCR is reusable only when both original and transcript are pinned."""
    cache.mkdir(exist_ok=True, parents=True)
    location = cache / f"{code}_assets.json"
    use_cache = not fresh and location.is_file()
    idx = AssetIndex.from_json(location) if use_cache else ocr_index(path, code)
    spec = MANIFEST[code]
    if idx.project_code != code or idx.source_sha256 != spec["sha256"]:
        raise ValueError(f"{code} OCR 原件版本不符")
    if use_cache and digest([vars(a) for a in idx.assets]) != spec["transcript_sha256"]:
        raise ValueError(f"{code} OCR 缓存被改动，须使用 --fresh-ocr 重读原件")
    if not use_cache and digest([vars(a) for a in idx.assets]) == spec["transcript_sha256"]:
        idx.to_json(location)
    # A renamed but byte-identical copy can use the same checked transcription.
    idx.source_pdf = path.name
    return idx


def read_sources(paths, *, cache=LOCAL / "ocr", fresh=False):
    indices = {}
    for code, path in paths.items():
        spec = MANIFEST[code]
        if fingerprint(path) != spec["sha256"]:
            raise ValueError(f"{code} 原件已变化")
        if spec["reader"] == "ocr":
            idx = _read_ocr(path, code, cache, fresh)
        elif spec["reader"] == "layers":
            idx = index_text_layers(path, code)
        elif spec["reader"] == "native":
            idx = index_any(path, code)[0]
        else:
            raise ValueError("未知解析方式")
        if idx.source_sha256 != spec["sha256"]:
            raise ValueError(f"{code} 索引与原件不符")
        indices[code] = idx
    return indices


def validate(folder, *, fresh=False):
    paths = originals(folder)
    idx = read_sources(paths, fresh=fresh)
    crop = MANIFEST["M3CONTRACT"]["quantity_cell"]
    quantity, confidence = read_cell(paths["M3CONTRACT"], idx["M3CONTRACT"], crop["page"], crop["bbox"])
    idx["M3CONTRACT"].add(quantity)
    procurement = "mfg_bom_audit"
    projects = {
        "M1": (procurement, acceptance_checks(idx["M1HTML"], idx["M1ACCEPT"])),
        "M2": (procurement, acceptance_checks(idx["M2HTML"], idx["M2ACCEPT"])),
        "M3_quote": (procurement, quote_checks(idx["M3QUOTE"], idx["M3DECL"])),
        "M3_contract": (procurement, contract_checks(idx["M3CONTRACT"], quantity)),
        "G1": ("gov_budget_audit", fiscal_checks(idx["GBUDGET"], idx["GFINAL"])),
    }
    results = {}
    summary = Counter()
    for name, (domain, (checks, notes)) in projects.items():
        rows = audit(domain, checks, idx, paths)
        for row in rows:
            summary["total"] += 1
            summary["gate_passed"] += int(row["passed"])
            summary["cross_document" if row["cross_document"] else "within_document"] += 1
            summary[row["calculation"].get("status", "unknown")] += 1
        results[name] = dict(domain=domain, **notes, checks=rows)
    results["M3_contract"]["quantity_ocr_score"] = round(confidence, 6)
    return dict(summary=dict(summary), documents={k: {"sha256": v.source_sha256, "pages": v.n_pages,
                                                       "reader": MANIFEST[k]["reader"]} for k, v in idx.items()},
                projects=results, legal_determination=None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=os.getenv("ECOAUDIT_REAL_SAMPLES", DEFAULT))
    parser.add_argument("--fresh-ocr", action="store_true", help="Ignore pinned caches and rerun local OCR")
    args = parser.parse_args()
    report = validate(args.root, fresh=args.fresh_ocr)
    LOCAL.mkdir(parents=True, exist_ok=True)
    (LOCAL / "validation.json").write_text(json.dumps(report, indent=2, ensure_ascii=False)+"\n", encoding="utf8")
    summary = report["summary"]
    print(json.dumps(summary))
    return 0 if summary["total"] == summary["gate_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
