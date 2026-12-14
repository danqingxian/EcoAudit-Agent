"""Compare schedule entries after intake has verified the two project identities.

These observations describe two documents. They never infer net changes to a
plant, convert a missing row to zero or use a re-quoted count as the EIA value.
"""
from __future__ import annotations

from collections import defaultdict
import re

from ecoaudit.equipment import (
    HEADER_UNIT, NAME, UNIT, _check, _continued_rows, _inventory, _tables, _value, norm,
)
from ecoaudit.parser.assets import AssetIndex


def _tail(tables, table, sample, unit):
    """Carry a simple caption-unit schedule over a page break with a footnote."""
    group = tables.get(table, {})
    if not group or not unit:
        return
    header, last = group[min(group)], group[max(group)]
    names = [k for k, a in header.items() if NAME.fullmatch(norm(a.text))]
    counts = [k for k, a in header.items() if norm(a.text) == sample["column"]]
    if len(names) != 1 or len(counts) != 1 or 1 not in last:
        return
    n, q = names[0], counts[0]
    # The original continuation matcher validates serial numbers, page order,
    # horizontal cell boundaries and uniqueness. Ignore only a final note.
    candidates = {}
    for key, rows in tables.items():
        if not re.fullmatch(rf"p{last[1].page + 1}-\d+", key):
            continue
        bottom = rows[max(rows)]
        if (len(rows) > 1 and set(bottom) == {1}
                and re.match(r"(?:注[:：\d一二]|[①-⑳])", bottom[1].text.strip())):
            rows = {k: row for k, row in rows.items() if k != max(rows)}
        candidates[key] = rows
    for row in _continued_rows(candidates, header, last, n, q, None, unit):
        amount = _value(row[q])
        if not amount or amount[2] not in (None, unit) or not norm(row[n].text):
            continue
        yield dict(name=row[n].text.strip(), value=int(amount[1]), unit=unit,
                   model="", design=None, column=sample["column"], table=table,
                   row=row[n].row, page=row[n].page, quantity_id=row[q].asset_id,
                   ids=[a.asset_id for a in (header[n], row[n], header[q], row[q], last[1], row[1])])


def _supplement(row, header, cells, actual):
    for k, label in header.items():
        cell = cells.get(k)
        if not cell:
            continue
        title, text = norm(label.text), norm(cell.text)
        if (not row["model"] and text not in ("", "/", "-", "—")
                and re.fullmatch(r"(?:设备|设施)?参数|(?:设备)?型号|规格型号|型号规格|规格", title)):
            row["model"] = cell.text
            row["ids"].extend([label.asset_id, cell.asset_id])
        if actual and title in ("备注", "变动说明", "变化说明"):
            pending = re.fullmatch(rf"(\d{{1,6}})({UNIT})(?:暂未|尚未)(?:上|安装|配置|到位|建设)[。.]?", text)
            if pending and pending[2] == row["unit"]:
                row["pending"] = int(pending[1])
                row["ids"].extend([label.asset_id, cell.asset_id])


def _schedules(idx, actual):
    tables = _tables(idx)
    captions = defaultdict(list)
    for a in idx.assets:
        if a.asset_id.endswith("_CAP"):
            captions[a.page, a.table].append(a)
    blocks = defaultdict(list)
    for entry in _inventory(idx, actual):
        if entry.get("trial_evidence"):
            continue
        head = idx.get(entry["ids"][0])
        if head and head.kind == "CELL":
            blocks[head.page, entry["table"]].append(entry)
    grouped = defaultdict(list)
    for key, entries in blocks.items():
        page, table = key
        caps = captions[page, table]
        if len(caps) > 1:
            continue
        title = norm(caps[0].text) if caps else ""
        if re.search(r"运行时间|运行工况|产能匹配|能力核算", title):
            continue
        match = re.search(rf"单位:?({UNIT})$", title)
        unit = match[1] if match else ""
        group = tables.get(table, {})
        header = group[min(group)] if group else {}
        # Only supplement EIA rows with units in the caption. The existing
        # parser already handles page breaks with explicit unit columns.
        if not actual and unit and not any(e["unit"] for e in entries):
            entries.extend(_tail(tables, table, entries[0], unit))
        for entry in entries:
            row = dict(entry, ids=list(entry["ids"]))
            if caps:
                row["ids"].append(caps[0].asset_id)
            if unit:
                row["unit"] = unit if row["unit"] in ("", unit) else "冲突"
            cell = idx.get(row["quantity_id"])
            if cell:
                cells = tables.get(cell.table, {}).get(cell.row, {})
                _supplement(row, header, cells, actual)
            grouped[norm(row["name"])].append(row)
    return grouped


def _quoted_unit(acceptance, record):
    """Check the EIA column's unit independently of the installed column."""
    cells = [acceptance.get(i) for i in record["ids"]]
    units = set()
    for head in cells:
        if head.kind != "CELL" or "环评" not in norm(head.text):
            continue
        for value in cells:
            if value.col != head.col or value.row != record["row"] or value.kind != "CELL":
                continue
            amount = _value(value)
            if not amount or int(amount[1]) != record["design"]:
                continue
            if amount[2]:
                units.add(amount[2])
            if m := HEADER_UNIT.search(norm(head.text)):
                units.update(u for u in m.groups() if u)
    if len(units) > 1:
        return "冲突"
    return next(iter(units), "")


def inventory(eia: AssetIndex, acceptance: AssetIndex) -> list[dict]:
    """Return exact-name, same-unit rows only. Caller enforces pair authorization."""
    if (eia.project_code == acceptance.project_code
            or eia.source_sha256 and eia.source_sha256 == acceptance.source_sha256):
        return []
    plans, actual = _schedules(eia, False), _schedules(acceptance, True)
    phase = next((a for a in acceptance.assets if a.page <= 4 and a.kind == "TXT"
                  and re.search(r"项目\((?:先行|分期|阶段性|部分)\)|(?:先行|阶段性|分期|部分)验收", norm(a.text))), None)
    result = []
    for name, entries in plans.items():
        if len(entries) != 1 or len(actual.get(name, [])) != 1:
            continue
        plan, record = entries[0], actual[name][0]
        if not plan["quantity_id"] or not record["quantity_id"]:
            continue
        unit = record["unit"]
        quoted = _quoted_unit(acceptance, record)
        if not re.fullmatch(UNIT, unit) or quoted and quoted != unit:
            continue
        if record["design"] is not None and record["design"] != plan["value"]:
            continue
        note = "仅对照环评与本次验收的记载数量，不推断全厂最终增减。"
        if phase:
            note = "先行或分期验收。" + note
        if not plan["unit"]:
            # Do not infer 台 from a bare number or from the actual column.
            if quoted != unit or plan["value"] != record["design"]:
                continue
            plan = dict(plan, unit=unit)
            note += f"环评数量未标单位，按验收表同名同量的环评列（{unit}）交叉核对。"
        if plan["unit"] != unit or _check(plan, record)[0] == "insufficient":
            continue
        if "pending" in record and record["pending"] != plan["value"] - record["value"]:
            note += f"验收表备注暂未配置{record['pending']}{unit}，与两列数量之差不符，请核对原表。"
        result.append(dict(name=plan["name"], before=plan["value"], after=record["value"],
                           unit=unit, left_ids=list(dict.fromkeys(plan["ids"])),
                           right_ids=list(dict.fromkeys(record["ids"] + ([phase.asset_id] if phase else []))),
                           note=note))
    return result
