"""Evaluate local files without modifying their originals or calling an LLM."""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecoaudit.cli import audit_file


def evaluate(path, code, out):
    started = perf_counter()
    result = audit_file(str(path), code, out=out, crop=False, use_llm=False)
    meta = result["meta"]
    findings = result["findings"]
    return dict(code=code, sha256=meta["sha256"], pages=meta["pages"],
                elapsed_s=round(perf_counter()-started, 1),
                coverage=meta["coverage"], findings=[
                    dict(category=f["category"], pages=sorted({e["page"] for e in f["traceable_evidence"]}),
                         conclusion=f["conclusion"]) for f in findings],
                checks=[dict(name=p["check"], passed=p["pass"]) for p in result["passed_checks"]])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pairs", nargs="+", help="文件编码=本地文件路径")
    ap.add_argument("--output", help="仅本地保存摘要，默认只输出到终端")
    opts = ap.parse_args()
    records = []
    with TemporaryDirectory() as tmp:
        for pair in opts.pairs:
            code, path = pair.split("=", 1)
            records.append(evaluate(Path(path), code, tmp))
            print(json.dumps(records[-1], ensure_ascii=False), flush=True)
    if opts.output:
        Path(opts.output).write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
