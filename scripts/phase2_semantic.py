"""Compare local table extraction with opt-in Nexent cell pointers on S1 and S3.

Run with --use-nexent --pdf-dir <directory containing public S1.pdf and S3.pdf>.
Only approved PDF digests are accepted. No saved index, private upload, image,
raw completion or prompt is sent as a document or stored in the JSON report.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from ecoaudit.intake_facts import observations
from ecoaudit.parser import semantic_cells
from ecoaudit.parser.loader import fingerprint, read_report
from ecoaudit.reason.lifecycle import infer_stage
from scripts.nexent_extraction import NexentExtractor

PUBLIC = {
    "S1": "d4daecaaa400bf141337ec98876582b7558516c81566fc6ecb3d8ee09ccfbfec",
    "S3": "ff3a85525324d72b8b5a8ed72adac2cd94ca0361b42b809916a69b1eea66b96e",
}
PAGE_BUDGET = 4
UNITS = {"fill_kg": "kg", "waste_kg_y": "kg/年", "cycles": "次/年"}


class CellReader:
    """Adapt the existing extractor's required JSON key, not its output values."""

    def __init__(self, model):
        self.model = model
        self.pointers = 0

    def chat_json(self, system, user):
        if not isinstance(user, str):
            raise ValueError("仅允许文本单元格")
        reply = self.model.chat_json(system.replace('"choices"', '"candidates"'), user)
        self.pointers += len(reply["candidates"])
        return {"choices": reply["candidates"]}


def quantities(rows):
    # These are observations, not independent true positives. The same value
    # can occur on separate rows or in both planned and whole-plant columns.
    result = Counter()
    for row in rows:
        field = "cycles" if row["field"] == "times_per_year" else row["field"]
        if field in UNITS and row["unit"] == UNITS[field]:
            result[row["page"], field, row["value"]] += 1
    return [dict(page=p, field=f, value=v, unit=UNITS[f], occurrences=count)
            for (p, f, v), count in sorted(result.items())]


def evaluate(directory):
    files = {code: directory / (code + ".pdf") for code in PUBLIC}
    if any(fingerprint(path) != PUBLIC[code] for code, path in files.items()):
        raise ValueError("公开样本指纹不符，未发起请求")
    model = NexentExtractor()
    report = dict(page_budget=PAGE_BUDGET, text_only=True, candidates_require_review=True,
                  reader_sha256=fingerprint(Path(semantic_cells.__file__)), samples={})
    for code, path in files.items():
        idx, _, _ = read_report(path, "U" + PUBLIC[code][:15])
        if idx.source_sha256 != PUBLIC[code]:
            raise ValueError("建档前后样本不一致，已停止")
        local = quantities(observations(idx, infer_stage(idx)))
        client = CellReader(model)
        start, completed = model.calls, model.completed
        result = semantic_cells.propose(idx, path, client, max_pages=PAGE_BUDGET, vision=False)
        calls = model.calls - start
        done = model.completed - completed
        retained = result["candidates"]
        report["samples"][code] = dict(
            sha256=PUBLIC[code], calls=calls, completed=done, failed=calls - done,
            reader_errors=len(result["errors"]), proposed=client.pointers,
            retained=len(retained), rejected_or_duplicate=client.pointers - len(retained),
            local=local, semantic_candidates=quantities(retained),
        )
        print(code, "calls", calls, "completed", done, "retained", len(retained), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--use-nexent", action="store_true", required=True)
    parser.add_argument("--pdf-dir", type=Path, default=ROOT / "out/phase2/incoming/singles")
    parser.add_argument("--output", type=Path, default=ROOT / "out/phase2/semantic.json")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("已有记录，请为本次运行另选输出文件")
    data = evaluate(args.pdf_dir)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    if any(not item["calls"] or item["reader_errors"] for item in data["samples"].values()):
        raise SystemExit("存在未完成项，已记录实际调用数及错误数")


if __name__ == "__main__":
    main()
