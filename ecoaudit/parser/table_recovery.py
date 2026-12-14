"""Recover clipped process-table edges without modifying AssetIndex.

A column can be bound only when header width and the independent physical
data rows agree. Coordinates in this projection are not new evidence. Each
projected cell retains its original, possibly multi-line asset references.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata

from .assets import Asset

_MASS = r"(?:kg|公斤|千克|吨|t)"
_VOLUME = r"(?:m3|立方米)"
_NUM = r"\d+(?:\.\d+)?"
_RATE = r"次/(?:年|a)"
_NUMBER = re.compile(rf"{_NUM}(?:\({_NUM}\)|{_RATE}|{_MASS}(?:/(?:年|a))?)?", re.I)
_PROCESS = re.compile(
    r"^(工序|产污工序|生产工序|生产线|装置编号|排口编号|设施名称|治理设施|设备名称|工艺|车间|位置)$"
)
_CYCLE = re.compile(r"换炭|更换|替换|换装")
_LOAD = re.compile(r"装填|初装|充填|装载|填装|填充")
_WASTE = re.compile(r"废活性[炭碳]|废炭")
_LEVEL = re.compile(r"(?:[一二两三四五六七八九十\d]+|单|多)级|单箱|整套")
_DUAL = re.compile(rf"(?P<outer>{_VOLUME}|{_MASS})\((?P<inner>{_VOLUME}|{_MASS})\)$", re.I)
_PREFIX = re.compile(r"^(?:表[格\d一二三四五六七八九十]|注[:：]|说明[:：])")


def norm(text):
    return unicodedata.normalize("NFKC", text).strip()


def tokens(text):
    text = norm(text)
    text = re.sub(r"(?<=[\d)])\s+(?=(?:次\s*/|\())", "", text, flags=re.I)
    text = re.sub(r"(?<!\S)(\d+(?:\.\d+)?)\s+(?=(?:kg|公斤|千克|吨|t)\b)", r"\1", text, flags=re.I)
    text = re.sub(r"\s*/\s*", "/", text)
    text = re.sub(r"\(\s+|\s+\)", lambda m: m[0].strip(), text)
    return text.split()


def dual_literal(header, text):
    """Return the original mass literal and unit, regardless of pair order."""
    unit = _DUAL.search(norm(header).replace(" ", ""))
    match = re.fullmatch(rf"({_NUM})\(({_NUM})\)", norm(text).replace(" ", ""))
    if not unit or not match:
        return None
    masses = [(v, u) for v, u in zip(match.groups(), unit.groups()) if re.fullmatch(_MASS, u, re.I)]
    return masses[0] if len(masses) == 1 else None


@dataclass(frozen=True)
class Slice:
    text: str
    refs: tuple[Asset, ...]
    row: int
    col: int

    @property
    def page(self):
        return self.refs[-1].page

    @property
    def asset_id(self):
        return self.refs[-1].asset_id

    @property
    def bbox(self):
        return self.refs[-1].bbox


def originals(cell):
    return cell.refs if isinstance(cell, Slice) else (cell,)


def _row(text):
    data = tokens(text)
    label = ""
    if data and not _NUMBER.fullmatch(data[0]):
        label = data.pop(0)
    if len(data) < 2 or not all(_NUMBER.fullmatch(v) for v in data):
        return None
    return label, data


def _headings(lines, values):
    """Join stacked header fragments by their observed widths.

    A frequency heading centered alone between two lines is matched to
    the unique column carrying an actual annual-frequency unit.
    """
    width = len(values)
    rows = []
    extra = []
    for line in lines:
        parts = tokens(line.text)
        if not parts or _PREFIX.match(parts[0]):
            continue
        if _PROCESS.fullmatch(parts[0]):
            parts = parts[1:]
        if not parts:
            continue
        if len(parts) == 1 and _CYCLE.search(parts[0]):
            extra.append(parts[0])
        elif len(parts) in (width, width - 1):
            rows.append(parts)
    if not rows:
        return None
    freqs = [i for i, v in enumerate(values) if re.search(_RATE, v, re.I)]
    slots = [i for parts in rows if len(parts) == width for i, h in enumerate(parts) if _CYCLE.search(h)]
    if len(set(slots + freqs)) > 1:
        return None
    freq = next(iter(slots + freqs), None)
    if extra and (freq is None or len(extra) != 1):
        return None
    for parts in rows:
        if len(parts) == width - 1:
            if freq is None or not (extra or slots):
                return None
            parts.insert(freq, "")
    headers = ["".join(col) for col in zip(*rows)]
    if extra:
        headers[freq] = extra[0] + headers[freq]
    return headers


def _adjacent(lines, i, data_indices):
    row = lines[i]
    result = []
    for j in (i - 1, i + 1):
        if not 0 <= j < len(lines) or j in data_indices:
            continue
        item = lines[j]
        text = norm(item.text)
        if (
            _PREFIX.match(text)
            or re.match("合计|总计|小计", text)
            or len(text) > 45
            or not re.search(r"[一-龥]|(?:TA|DA)\d+", text)
            or len(tokens(text)) > 1
        ):
            continue
        if len(row.bbox) == len(item.bbox) == 4:
            if item.bbox[2] > row.bbox[0] or min(item.bbox[3], row.bbox[3]) <= max(
                item.bbox[1], row.bbox[1]
            ):
                continue
        elif 2 * j - i in data_indices:
            # No geometry, a single label between two rows is ambiguous.
            continue
        result.append(item)
    return result


def recover(lines, grid=None):
    """Return a rectangular, evidence-backed view or {} when ambiguous.

    Works with split or flat headers and arbitrary column order. Require
    both topic and scope before using the table, never infer grade from
    a cell's magnitude. Do not borrow an omitted mass from a volume.
    """
    if len(lines) < 2:
        return {}
    rows = {i: r for i, a in enumerate(lines) if (r := _row(a.text))}
    if not rows:
        return {}
    first = min(rows)
    front = lines[:first]
    labels = [a for a in front if any(_PROCESS.fullmatch(p) for p in tokens(a.text))]
    if not labels or not re.search("活性[炭碳]|废炭", "".join(a.text for a in front)):
        return {}
    refs = tuple(
        a
        for a in front
        if not _PREFIX.match(norm(a.text)) and (len(tokens(a.text)) > 1 or _CYCLE.search(a.text))
    )
    headers = _headings(front, rows[first][1])
    if not refs or not headers or not any(_LOAD.search(h) for h in headers):
        return {}
    if any(
        _LOAD.search(h) and re.search(r"m3|立方", h, re.I) and not dual_literal(h, rows[first][1][j])
        for j, h in enumerate(headers)
    ):
        return {}
    # Collapse only a unique semantic column for each metric. Leave
    # multi-version (planned/installed) columns to scoped table handlers.
    if any(sum(bool(rx.search(h)) for h in headers) > 1 for rx in (_LOAD, _WASTE, _CYCLE)):
        return {}
    if not any(_DUAL.search(h) for h in headers) and not any(_WASTE.search(h) for h in headers):
        return {}
    view = {
        (1, 1): Slice(
            next(s for s in tokens(labels[0].text) if _PROCESS.fullmatch(s)), (labels[0],), 1, 1
        )
    }
    for c, h in enumerate(headers, 2):
        view[1, c] = Slice(h, refs, 1, c)
    # Preserve exact original CELL anchors if the cropped grid is an
    # unambiguous subsequence of this independently recovered text table.
    ref_grid = grid or {}
    for n, (i, (label, values)) in enumerate(rows.items(), 2):
        if len(values) != len(headers):
            continue
        a = lines[i]
        adjacent = _adjacent(lines, i, rows) if not label else []
        if not label and not adjacent:
            continue
        label = label or "".join(t.text.strip() for t in adjacent)
        view[n, 1] = Slice(label, tuple(adjacent or [a]), n, 1)
        for c, v in enumerate(values, 2):
            matches = [
                (h, ref_grid[n][j])
                for j, h in ref_grid.get(1, {}).items()
                if j in ref_grid.get(n, {})
                and norm(h.text).replace(" ", "") == headers[c - 2]
                and norm(ref_grid[n][j].text).replace(" ", "") == v
            ]
            refs_value = (a,)
            if len(matches) == 1:
                head, raw = matches[0]
                if not a.bbox or not raw.bbox or raw.bbox[1] <= sum(a.bbox[1::2]) / 2 <= raw.bbox[3]:
                    view[1, c] = Slice(headers[c - 2], (head,), 1, c)
                    refs_value = (raw,)
            view[n, c] = Slice(v, refs_value, n, c)
    if len(view) <= len(headers) + 1:
        return {}
    # A lone total can only be projected onto a unique final annual
    # waste column. Other totals need explicit column alignment.
    if _WASTE.search(headers[-1]):
        for i, a in enumerate(lines[max(rows) + 1 :], len(rows) + 2):
            parts = tokens(a.text)
            if len(parts) == 2 and parts[0] in ("合计", "总计") and _NUMBER.fullmatch(parts[1]):
                view[i, 1] = Slice(parts[0], (a,), i, 1)
                view[i, len(headers) + 1] = Slice(parts[1], (a,), i, len(headers) + 1)
    return view


def metric(header):
    if _LOAD.search(header) and not re.search("年用|更换|最低需要|最少需要", header):
        layer = _LEVEL.search(header)
        return "fill_kg", (layer[0] if layer else "装填") + "质量"
    if _WASTE.search(header) and not re.search("贮存|储存|转运|处置", header):
        return "waste_kg_y", ""
    if _CYCLE.search(header):
        return "times_per_year", ""
    return None, ""
