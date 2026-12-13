"""Recheck three human-selected fields from the Taizhou coating-project PDFs."""
from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re

import pdfplumber

PROJECT = "台州伟强智能家居有限公司年产10万套休闲用品技改项目"
EIA_HASH = "4c38c048fa455472da17517965b1845b06c2a69af51817fa23833673b3965093"
SPEC_HASH = "4f205132e50f1dfed750143c4acb29ecf7e36c9a00d0f6843d4651a68a1836ea"
BOOTH = "水性漆喷漆房"
MASS = r"(\d+(?:\.\d+)?)(kg|千克|t|吨)"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def compact(text):
    return re.sub(r"\s+", "", text or "")


def one(pattern, text, field):
    hits = re.findall(pattern, text)
    require(len(hits) == 1, f"{field} 证据缺失或不唯一")
    return hits[0]


def kg(raw):
    number, unit = raw
    amount = Decimal(number) * (1000 if unit in {"t", "吨"} else 1)
    require(amount == int(amount), "质量不能精确表示为整千克")
    return int(amount)


def months(raw):
    count, unit = raw
    value = Decimal("0.5") if count == "半" else Decimal(count)
    amount = value * (12 if unit == "年" else 1)
    require(amount == int(amount), "周期不能精确表示为整月")
    return int(amount)


def table_row(page, headers, key):
    """Ignore empty gutters around merged cells, but require the exact header and row key."""
    hits = []
    for table in page.extract_tables():
        active = False
        for cells in table:
            row = [compact(c) for c in cells if compact(c)]
            if row == headers:
                active = True
            elif active and row[:2] == key:
                hits.append(row)
    require(len(hits) == 1, f"第 {page.page_number} 页表格行不唯一或未定位")
    return hits[0]


def read_eia(pages):
    body = compact(pages[34].extract_text())
    fill = one(r"（1）活性炭装填量(.+?)（2）活性炭更换周期", body, "环评装填段")
    require("涂装车间" in fill, "缺少工序信息")
    boxes = int(one(r"配套(\d+)个活性炭吸附箱", fill, "箱数"))
    per_box = kg(one(r"单个箱体活性炭初装量约" + MASS, fill, "单箱初装量"))
    total = kg(one(r"吸附箱活性炭填装量共计为" + MASS, fill, "总装填量"))
    require(boxes * per_box == total, "单箱估算与所列总量不符")
    cycle = body.split("（2）活性炭更换周期", 1)[1].split("整体更换", 1)
    require(len(cycle) == 2, "缺少整体更换条件")
    interval = months(one(r"每(\d+)(年|个月)对箱体活性炭进行$", cycle[0], "整体更换间隔"))
    waste = one(r"废活性炭（S8）(.+?)每年废活性炭产生量", compact(pages[46].extract_text()), "S8")
    second = months(one(r"吸脱附装置大约(\d+)(年|个月)更换一次", waste, "S8 换炭间隔"))
    require(second == interval, "两处环评更换周期不相符")
    require("表2-10项目生产设备一览表" in compact(pages[16].extract_text()), "环评表号不符")
    row = table_row(pages[16], ["序号", "生产设备", "数量", "单位", "备注"], ["16", BOOTH])
    require(len(row) == 5 and row[3] == "个", "环评喷漆房列错位")
    guns = int(one(r"配备(\d+)把喷枪", row[4], "环评喷漆房备注"))
    return dict(boxes=boxes, per_box_kg=per_box, total_kg=total, months=interval, rooms=int(row[2]), guns=guns)


def read_spec(pages):
    require("表7-11项目固废产生量情况表" in compact(pages[58].extract_text()), "验收固废表号不符")
    waste = table_row(pages[58], ["序号", "名称", "废物代码", "本项目环评产生量（t/a）",
                                "统计期间（4-5月）全厂产生量（t）", "折算年产生量", "处置情况"],
                      ["4", "废活性炭"])
    require(len(waste) >= 6 and waste[5].endswith("#"), "废炭折算年量缺少井号脚注")
    # Restrict to the continuation of the waste table, above the next table.
    notes = [compact(c) for t in pages[59].find_tables() if t.bbox[3] < 260
             for row in t.extract() for c in row if compact(c).startswith("备注")]
    require(len(notes) == 1, "未定位唯一续表备注")
    note = one(r"#根据[^#。]+?废气设计方案，(.+?)，故年产生量", notes[0], "井号设计脚注")
    require("视废气情况而定" in note, "更换周期限定条件缺失")
    total = kg(one(r"活性炭总装填质量为" + MASS, note, "方案总装填量"))
    interval = months(one(r"活性炭约每(半|\d+)(年|个月)更换1次", note, "方案更换间隔"))

    require("表2-4主要设备清单" in compact(pages[14].extract_text()), "验收设备表号不符")
    row = table_row(pages[14], ["序号", "设备名称", "型号", "单位", "环评数量", "实际数量", "备注"],
                    ["16", BOOTH])
    require(len(row) == 7 and row[3] == "个", "验收喷漆房列错位")
    model = int(one(r"配备(\d+)把喷枪", row[2], "验收型号列"))
    guns = int(one(r"喷枪数量减少至(\d+)把", row[6], "验收备注"))
    change = compact(pages[15].extract_text())
    removed = int(one(BOOTH + r"较环评减少了(\d+)把喷枪", change, "验收变动说明"))
    return dict(total_kg=total, months=interval, model_guns=model, guns=guns, removed=removed,
                planned_rooms=int(row[4]), rooms=int(row[5]))


def read_selected(path, digest, numbers, reader):
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
        require(h.hexdigest() == digest, f"{path.name} 的 SHA-256 与选证版本不符")
        stream.seek(0)
        with pdfplumber.open(stream, pages=numbers) as pdf:
            pages = {p.page_number: p for p in pdf.pages}
            require(set(pages) == set(numbers), "未读到全部选定页")
            require(all(PROJECT in compact(p.extract_text()) for p in pages.values()), "项目名称不符")
            return reader(pages)


def compare(eia_path, spec_path):
    plan = read_selected(eia_path, EIA_HASH, [16, 34, 46], read_eia)
    spec = read_selected(spec_path, SPEC_HASH, [14, 15, 58, 59], read_spec)
    require(plan["rooms"] == spec["planned_rooms"] == spec["rooms"] == 1, "房间数量或范围不同")
    require(plan["guns"] == spec["model_guns"] and plan["guns"] - spec["removed"] == spec["guns"],
            "喷枪备注、型号或变动说明之间无法互证")
    rows = []
    for key, name, unit, eia_pages, spec_pages in [
        ("total_kg", "方案总装填量", "kg", [34], [58, 59]),
        ("months", "方案更换间隔", "月", [34, 46], [58, 59]),
        ("guns", BOOTH + "内喷枪", "把", [16], [14, 15]),
    ]:
        rows.append(dict(field=name, unit=unit, eia_pages=eia_pages, spec_pages=spec_pages,
                         eia=plan[key], spec=spec[key], spec_minus_eia=spec[key] - plan[key],
                         source="验收备注与变动说明" if key == "guns" else "验收脚注引用的废气设计方案"))
    return dict(project=PROJECT, rows=rows, eia_context=plan, spec_context=spec,
                limitation="脚注为方案估算，周期随工况变化。设备范围和整体更换口径待核实，不能据此确认实际用量或违规。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("eia", type=Path, help="A_EIA.pdf")
    parser.add_argument("spec", type=Path, help="A_SPEC.pdf")
    args = parser.parse_args()
    try:
        print(json.dumps(compare(args.eia, args.spec), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        raise SystemExit(f"复核中止。{error}")
