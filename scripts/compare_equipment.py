"""Compare two local PDFs independently of the evaluation fixtures."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.equipment import compare_equipment  # noqa: E402
from ecoaudit.carbon_compare import compare_carbon  # noqa: E402
from ecoaudit.carbon_view import render_html as render_carbon  # noqa: E402
from ecoaudit.equipment_view import render_html  # noqa: E402
from ecoaudit.parser.loader import index_any  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("eia", type=Path)
    parser.add_argument("acceptance", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "out/comparison")
    args = parser.parse_args()
    if any(not path.is_file() or path.suffix.lower() != ".pdf" for path in (args.eia, args.acceptance)):
        parser.error("请提供环评和验收清单两份 PDF 文件。")
    left, _ = index_any(args.eia, "EIA")
    right, _ = index_any(args.acceptance, "ACC")
    result = compare_equipment(left, right)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf8", newline="\n")
    (args.out / "comparison.html").write_text(render_html(result), encoding="utf8", newline="\n")
    print(result["status"], result.get("reason") or result["counts"], args.out / "comparison.html")
    carbon = compare_carbon(left, right)
    (args.out / "carbon.json").write_text(json.dumps(carbon, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf8", newline="\n")
    (args.out / "carbon.html").write_text(render_carbon(carbon), encoding="utf8", newline="\n")
    print(carbon["status"], carbon.get("reason") or f"{len(carbon['evidence'])} 条候选证据", args.out / "carbon.html")
    return 0 if result["rows"] or carbon["evidence"] else 1


if __name__ == "__main__":
    sys.exit(main())
