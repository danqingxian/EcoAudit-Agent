"""Compare local acceptance output with the published, versioned regression cases."""
import argparse
from collections import Counter
import json
from pathlib import Path

BASELINE = Path(__file__).resolve().parents[1] / "docs" / "samples.json"


def check(results, baseline):
    expected = {row["code"]: row for row in baseline}
    errors = []
    seen = set()
    for row in results:
        code = row["code"]
        if code in seen or code not in expected:
            errors.append(f"{code} 编码重复或未收录")
            continue
        seen.add(code)
        ref = expected[code]
        if ref["sha256"] != row["sha256"]:
            errors.append(f"{code} 文件散列值不同，不能与本版本对照")
            continue
        values = {"pages": row["pages"], **row["coverage"]}
        for key in ("pages", "status", "n_findings", "n_passed"):
            if values[key] != ref[key]:
                errors.append(f"{code} {key} 本次 {values[key]}，基准 {ref[key]}")
        def signature(item):
            return Counter((f["category"], tuple(sorted(f["pages"]))) for f in item["findings"])
        if signature(row) != signature(ref):
            errors.append(f"{code} 疑点类别或证据页码有变化")
    if not seen:
        errors.append("没有可比对的样本")
    return errors


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("summary", type=Path, help="scripts/acceptance.py --output 输出的 JSON")
    args = parser.parse_args()
    reports = json.loads(args.summary.read_text(encoding="utf-8-sig"))
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    errors = check(reports, baseline)
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"本次提供的 {len(reports)} 份报告与回归记录一致，已核对文件、页数、覆盖状态、计数及疑点类别和页码。")
