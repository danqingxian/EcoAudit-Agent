"""Recheck two manually selected subsystems from the Dongguan EIA and bid PDFs."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re

import pdfplumber

PROJECT = "东莞市虎门宁洲污水处理厂三期工程"
OWNER = "东莞市石鼓污水处理有限公司"
EIA_HASH = "11b2c738cac152f1d490ed24138e645e323e02dd007b79d32f7ceeafe9b8bf1e"
BID_HASH = "8461d549653d627accb9bb9df3dd1691b5f05d8e5894f41e1c4240526b5d3949"
# Explicit human-selected boundaries, not a universal matching rule.
SCOPES = [
    ("次氯酸钠应急投加系统", "（三）次氯酸钠加药系统", "次氯酸钠储罐", 80, 6),
    ("液碱应急投加系统", "（五）NaOH加药系统", "NaOH储罐", 81, 14),
]


@dataclass(frozen=True)
class Row:
    number: int
    name: str
    details: str
    count: int
    unit: str


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def compact(value):
    return re.sub(r"\s+", "", value or "")


def read_selected(path, expected_hash, pages, *, bid=False):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
        require(digest.hexdigest() == expected_hash, f"{path.name} 的 SHA-256 与选证版本不符")
        stream.seek(0)
        with pdfplumber.open(stream, pages=pages) as pdf:
            selected = {}
            for page in pdf.pages:
                if bid:
                    # Diagonal serial-number watermark overlaps the quantity and name cells.
                    page = page.filter(lambda x: x["object_type"] != "char" or x["size"] < 22)
                selected[page.page_number] = page
            require(set(selected) == set(pages), "选定的 PDF 页不完整")
            return read_bid(selected) if bid else read_eia(selected)


def read_eia(pages):
    identity = compact(pages[98].extract_text())
    require(OWNER in identity and PROJECT + "处理规模10万m3/d" in identity, "环评项目或规模不符")
    require("表4.4-3主要工艺设备表" in compact(pages[117].extract_text()), "未找到环评设备表表头")
    page = pages[125]
    lines = page.extract_text_lines()
    tables = page.find_tables()
    result = {}
    for heading, *_ in SCOPES:
        # The two tables share a page, repeat row numbers and have many identical names.
        titles = [line for line in lines if compact(line["text"]) == heading]
        require(len(titles) == 1, f"{heading} 标题不唯一")
        below = [t for t in tables if 0 <= t.bbox[1] - titles[0]["bottom"] <= 12]
        require(len(below) == 1 and len(below[0].rows) == 8, f"{heading} 表格边界不符")
        table = below[0]
        rows = []
        for grid, cells in zip(table.rows, table.extract()):
            # Outer serial-number column has no left grid line in this PDF.
            _, top, _, bottom = grid.bbox
            num = compact(page.crop((54, top + 1, 95, bottom - 1)).extract_text())
            name, details, _, unit, count = map(compact, cells)
            require(num == str(len(rows) + 1) and count.isdigit() and unit, f"{heading} 环评列错位")
            rows.append(Row(int(num), name, details, int(count), unit))
        result[heading] = rows
    return result


def read_bid(pages):
    require(OWNER in compact(pages[6].extract_text()), "采购项目业主不符")
    require(PROJECT + "，10万" in compact(pages[7].extract_text()), "采购项目或规模不符")
    require("3.2.2" + PROJECT + "招标设备清单" in compact(pages[79].extract_text()), "采购厂区不符")
    end = compact(pages[83].extract_text())
    require("3.2.3" in end and "仅列出加药系统主要设备" in end.split("3.2.3")[0], "清单边界不符")
    result = {}
    for _, heading, _, page_no, first in SCOPES:
        tables = pages[page_no].extract_tables()
        require(len(tables) == 1, f"采购第 {page_no} 页表格不唯一")
        grid = [[compact(c) for c in cells] for cells in tables[0]]
        starts = [i for i, row in enumerate(grid) if row[0] == heading]
        require(len(starts) == 1, f"{heading} 未找到唯一表头")
        rows = {}
        for num, name, details, count, unit in grid[starts[0] + 1:]:
            if num.startswith("（"):
                break
            require(num == str(first + len(rows)) and count.isdigit() and unit and name not in rows,
                    f"{heading} 采购行不唯一或列错位")
            rows[name] = Row(int(num), name, details, int(count), unit)
        require(len(rows) == 4, f"{heading} 采购行数不符")
        result[heading] = rows
    return result


# Select one field per equipment class. Keep the stated unit with its own number.
FIELDS = {
    "储液桶": ("容积", r"^(?:V=)?(\d+)(m3)", "m3"),
    "磁力泵模组": ("流量", r"Q=(\d+(?:\.\d+)?)(m3/h|L/h)", "L/h"),
    "阀流模组": ("控制上限", r"控制范围\d+[-–](\d+)(L/h|/h)", "L/h"),
    "卸料泵": ("流量", r"(?:全流量|Q=)(\d+(?:\.\d+)?)(m3/h|L/min)", "m3/h"),
}
CONVERSION = {("m3/h", "L/h"): Decimal(1000), ("L/min", "m3/h"): Decimal("0.06")}


def parameter(name, left, right):
    field, pattern, target = FIELDS[name]
    raw = [re.findall(pattern, row.details) for row in (left, right)]
    require(all(raw), f"{name} 无法从指定的规格单元格读取{field}")
    pair = {"field": field, "raw": [["".join(item) for item in side] for side in raw]}
    if any(len(side) != 1 for side in raw):
        return dict(pair, status="insufficient", reason="同格多个候选值")
    values = []
    for side in raw:
        number, unit = side[0]
        factor = Decimal(1) if unit == target else CONVERSION.get((unit, target))
        if factor is None:
            return dict(pair, status="insufficient", reason="原文单位不完整")
        values.append(Decimal(number) * factor)
    return dict(pair, unit=target, values=[format(v.normalize(), "f") for v in values],
                status="consistent" if values[0] == values[1] else "review")


def compare(eia_path, bid_path):
    plans = read_selected(eia_path, EIA_HASH, [98, 117, 125])
    offers = read_selected(bid_path, BID_HASH, [6, 7, 79, 80, 81, 83], bid=True)
    rows = []
    for title, bid_title, tank, page, _ in SCOPES:
        equipment = offers[bid_title]
        require(tank in equipment, f"{bid_title} 缺少预期储罐行")
        for left in plans[title]:
            right = equipment.get(tank if left.name == "储液桶" else left.name)
            item = dict(system=title, name=left.name, eia_row=left.number,
                        eia_quantity=f"{left.count}{left.unit}", bid_page=page)
            if right is None:
                component = "电动球阀" if left.name == "电动阀" else left.name
                if component in equipment[tank].details:
                    item.update(component_in_row=equipment[tank].number, reason="套件内未单列数量")
                else:
                    item["reason"] = "该子系统未单列"
                item["quantity"] = "insufficient"
            else:
                item.update(bid_row=right.number, bid_name=right.name, bid_quantity=f"{right.count}{right.unit}")
                if left.unit != right.unit:
                    item.update(quantity="insufficient", reason="计量对象不同")
                else:
                    item["quantity"] = "consistent" if left.count == right.count else "review"
                if left.name in FIELDS:
                    item["parameter"] = parameter(left.name, left, right)
            rows.append(item)
        matched = {r["bid_row"] for r in rows if r["system"] == title and "bid_row" in r}
        require(matched == {r.number for r in equipment.values()}, f"{bid_title} 未覆盖全部清单行")
    return {"project": PROJECT, "eia_page": 125, "rows": rows,
            "quantities": dict(Counter(r["quantity"] for r in rows)),
            "parameters": dict(Counter(r["parameter"]["status"] for r in rows if "parameter" in r))}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("eia", type=Path, help="DG-EIA.pdf")
    cli.add_argument("bid", type=Path, help="DG-BID.pdf")
    args = cli.parse_args()
    try:
        print(json.dumps(compare(args.eia, args.bid), ensure_ascii=False, indent=2))
    except (OSError, ValueError) as error:
        raise SystemExit(f"复核中止。{error}")
