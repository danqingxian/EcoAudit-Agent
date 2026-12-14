"""Claim-level reading of process columns and split annual-waste schedules."""
from __future__ import annotations

import re
from collections import defaultdict

from ecoaudit.carbon_compare import _mass
from ecoaudit.reason.lifecycle import infer_stage
from ecoaudit.reconcile import UNIT, _text

_WEIGHT = r"kg|千克|公斤|t|吨"
_FILL = re.compile(r"活性炭(?:填充|填装|装填|装载|充填)量(?:\((" + _WEIGHT + r")\))?", re.I)
_FREQUENCY = re.compile(r"(?:活性炭)?(?:更换|换炭)(?:频次|频率|次数)(?:\((次/(?:年|a))\))?", re.I)
_GENERATION = re.compile(r"(?:年)?产生量\((" + _WEIGHT + r")/(?:a|年)\)", re.I)
_NUMBER = re.compile(r"(\d{1,8}(?:\.\d{1,8})?)(" + _WEIGHT + r"|次/(?:年|a))?", re.I)
_PROCESS = re.compile(r"废气|工段|工序|生产线|排气筒|车间|处理装置|吸附箱")
_OLD = re.compile(r"(?:原有|现有|原)(?:项目|工程|厂区)|(?:改造|技改|迁扩建|扩建|改扩建)前")
_NEW = re.compile(r"本项目|建成后|改造后|技改后|变化量|对比|对照")


def context_role(idx, f):
    """Return a review role and the additional evidence which justifies it."""
    if f["field"] != "waste_kg_y" or f["role"] != "环评设计":
        return "", []
    refs = [idx.get(k) for k in f["ids"]]
    if not refs or not all(refs):
        return "", []
    if all(a.kind == "CELL" for a in refs):
        headers = [a for a in refs if a.row < refs[-1].row and a.col == refs[-1].col]
        if any(_NEW.search(a.text) for a in headers):
            return "", []
        titles = [a for a in idx.page_assets(f["page"]) if a.table == refs[-1].table and a.row == 0]
        for a in headers + titles:
            if _OLD.search(a.text) and not _NEW.search(a.text):
                return "原有工程", [a.asset_id]
    elif all(a.kind == "TXT" for a in refs):
        # Flattened annual schedules no longer preserve the numerical column.
        # Retain the row for inspection instead of treating the first number
        # (often the old project) as the current disposal estimate.
        if any("废活性炭" in a.text and len(re.findall(r"\d+(?:\.\d+)?(?:kg|t|吨)/(?:a|年)",
                                                       _text(a.text), re.I)) > 1 for a in refs):
            for a in idx.page_assets(f["page"]):
                if a.kind == "TXT" and _OLD.search(a.text) and _NEW.search(a.text):
                    return "多列口径待核", [a.asset_id]
    return "", []


def _amount(cell, header_unit, freq=False):
    found = _NUMBER.fullmatch(_text(cell.text))
    if not found or not (found[2] or header_unit):
        return None
    unit = (found[2] or header_unit).lower()
    if header_unit and found[2] and unit != header_unit.lower():
        return None
    if freq:
        if unit.startswith("次/") and found[1].isdigit():
            return int(found[1])
        return None
    return None if unit.startswith("次/") else _mass(found[1], unit)


def _matrix(cells, role):
    """Require a unique, same-column process header and two matching metric rows."""
    loads, changes = [], []
    for c in cells.values():
        if label := _FILL.fullmatch(_text(c.text)):
            loads.append((c, label[1]))
        if label := _FREQUENCY.fullmatch(_text(c.text)):
            changes.append((c, label[1]))
    if len(loads) != 1 or len(changes) != 1 or loads[0][0].col != changes[0][0].col:
        return
    anchor = loads[0][0]
    first = min(anchor.row, changes[0][0].row)
    heads = defaultdict(list)
    for (row, col), cell in cells.items():
        if row < first and col > anchor.col and (_PROCESS.search(cell.text) or UNIT.search(cell.text)):
            heads[col].append(cell)
    if len(heads) < 2:
        return
    for col, labels in heads.items():
        if len(labels) != 1:
            continue
        title = labels[0]
        scope = _text(title.text)
        if len(scope) > 36 or re.search("环评|审批|现有|变化量|改造前|合计|原有", scope):
            continue
        locations = set(UNIT.findall(scope.upper()))
        for ((label, unit), field, out) in ((loads[0], "fill_kg", "kg"),
                                            (changes[0], "times_per_year", "次/年")):
            cell = cells.get((label.row, col))
            if not cell:
                continue
            value = _amount(cell, unit, field == "times_per_year")
            if value is not None and value > 0:
                yield dict(field=field, value=value, unit=out, page=cell.page, role=role, scope=scope,
                           facility=next(iter(locations)) if len(locations) == 1 else "",
                           ids=[title.asset_id, label.asset_id, cell.asset_id],
                           excerpt=f"{scope} {label.text} {cell.text}")


def _aligned(a, b):
    return a.bbox and b.bbox and all(abs(a.bbox[i]-b.bbox[i]) < 2 for i in (0, 2))


def _continuation(previous, current, row):
    # Follow the numbered sequence and physical columns, not a guessed page number
    # or matching text alone. A merged cell may shift unrelated column numbers.
    def numbers(table):
        return [a for (r, c), a in sorted(table.items()) if c == 1 and _text(a.text).isdigit()]

    old = numbers(previous)
    new = [a for a in numbers(current) if a.row <= row]
    if (not old or not new or new[-1].row != row or not _aligned(old[-1], new[0])
            or any(a.row < new[0].row and a.col == 1 for a in current.values())):
        return []
    sequence = [old[-1], *new]
    if any(int(b.text) != int(a.text) + 1 for a, b in zip(sequence, sequence[1:])):
        return []
    return sequence


def _waste(cells, previous, role):
    """Use the local unit header, or a single unambiguous adjacent continuation."""
    for (r, c), item in cells.items():
        if _text(item.text) != "废活性炭":
            continue
        bridge = []
        heads = [a for (row, _), a in cells.items() if row < r and _GENERATION.fullmatch(_text(a.text))]
        if not heads and previous:
            bridge = _continuation(previous, cells, r)
            if bridge:
                names = [a for a in previous.values() if _text(a.text) in
                         ("固体废物名称", "废物名称", "固废名称") and _aligned(a, item)]
                if len(names) != 1:
                    continue
                bridge = names + bridge
                heads = [a for a in previous.values() if _GENERATION.fullmatch(_text(a.text))]
        if len(heads) != 1:
            continue
        head = heads[0]
        val = cells.get((r, head.col))
        if not val or head.col == c or (bridge and not _aligned(head, val)):
            continue
        value = _amount(val, _GENERATION.fullmatch(_text(head.text))[1])
        if value is None:
            continue
        yield dict(field="waste_kg_y", value=value, unit="kg/年", page=val.page, role=role,
                   scope="年产生量", facility="", ids=[a.asset_id for a in [head, *bridge, item, val]],
                   excerpt=f"{item.text} {head.text} {val.text}")


def wide(idx, stage=None):
    stage = stage or infer_stage(idx)
    role = {"eia": "环评设计", "acceptance": "验收记载待核"}.get(stage, "原件记载待核")
    tables = defaultdict(dict)
    for a in idx.assets:
        if a.kind == "CELL" and a.table and a.col and a.row:
            tables[a.page, a.table][a.row, a.col] = a
    facts = []
    last, previous = None, None
    for (page, table), cells in tables.items():
        facts.extend(_matrix(cells, role))
        # A titled, unrelated table cannot continue the preceding page.
        continuation = last and page == last[0] + 1 and (table == last[1] or re.fullmatch(r"p\d+-1", table))
        facts.extend(_waste(cells, previous if continuation else None, role))
        previous, last = cells, (page, table)
    return facts
