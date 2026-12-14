"""Physical table inventory. One cell has one owner even when it spans many rows."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
import re
import unicodedata


def clean(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).replace("−", "-")


def numeric(text):
    """No imputation, dates, qualifiers, censored results or implied exponents."""
    text = clean(text)
    if len(text) > 30:
        return None
    match = re.fullmatch(r"([+-]?\d{1,12}(?:\.\d{1,12})?)(?:(?:[eE]|[×xX*]10\^?)([+-]\d{1,2}))?", text)
    if not match or (match[2] and abs(int(match[2])) > 12):
        return None
    return Decimal(match[1]).scaleb(int(match[2] or 0))


def scale(text):
    """Only accept one unambiguous physical dimension."""
    s = clean(text).replace("⁄", "/").replace("·", "").replace("Nm3", "m3")
    units = set(re.findall(r"(?<![a-zA-Z/])(?:mg/m3|mg/L|kg/h|m3/h|kg|t|g|台|件|吨)(?![a-zA-Z0-9/])", s))
    return next(iter(units)) if len(units) == 1 else None


def unsupported_unit(text):
    s = clean(text).replace("⁄", "/").replace("Nm3", "m3")
    return bool(re.search(r"[a-zA-Zμ元吨件台千克]+/[a-zA-Zμ0-9元吨件台千克年天日]+", s) and not scale(s))


def inventory(idx):
    native, ocr, tables = set(), set(), set()
    for a in idx.assets:
        if not a.text.strip():
            continue
        if "OCR" in a.asset_id:
            ocr.add(a.page)
        elif a.kind in ("TXT", "TBL", "CELL", "GRID"):
            native.add(a.page)
        if a.kind in ("CELL", "GRID"):
            tables.add(a.page)
    return dict(
        total_pages=idx.n_pages,
        native_pages=len(native),
        ocr_only_pages=len(ocr - native),
        pages_without_text=sorted(set(range(1, idx.n_pages + 1)) - native - ocr),
        table_pages=len(tables),
    )


@dataclass
class Grid:
    page: int
    name: str
    cells: list

    def axes(self, transpose):
        """Rows of aligned cells. Spans may supply context but never duplicate a reading."""
        frames = defaultdict(dict)
        for a in self.cells:
            i, j = (a.col, a.row) if transpose else (a.row, a.col)
            frames[i][j] = a
        return frames

    def context(self, vector, transpose):
        """Find merged headers by actual intersection, not fill-down over a separator."""
        start = vector[0]
        cross = 0 if transpose else 1
        along = 1 - cross
        point = (start.bbox[cross] + start.bbox[cross + 2]) / 2
        evidence = []
        for a in self.cells:
            if a in vector or not a.bbox or not a.bbox[cross] <= point <= a.bbox[cross + 2]:
                continue
            t = clean(a.text)
            if len(t) > 58 or not t or numeric(t) is not None or t in ("—", "/", "-"):
                continue
            if a.bbox[along] >= start.bbox[along + 2] and not scale(t):
                continue
            if a.bbox[along] >= start.bbox[along + 2] and ("限" in t or "评价" in t):
                continue
            evidence.append(a)
        # A synthetic outside border and a real inside line can enclose the
        # same glyphs twice. Prefer the strictly nested cell at this reading.
        # Keep both on any disagreement; do not resolve by text similarity.
        return [
            a
            for a in evidence
            if not any(
                b is not a
                and clean(b.text) in clean(a.text)
                and all(
                    a.bbox[j] <= b.bbox[j] + 0.5 and b.bbox[j + 2] <= a.bbox[j + 2] + 0.5 for j in (0, 1)
                )
                and b.bbox[cross + 2] - b.bbox[cross] < a.bbox[cross + 2] - a.bbox[cross] - 1
                and b.bbox[along + 2] - b.bbox[along] > 0.75 * (a.bbox[along + 2] - a.bbox[along])
                for b in evidence
            )
        ]


def grids(idx):
    """Never mix grid versions on the same page."""
    recovered = {a.page for a in idx.assets if a.kind == "GRID"}
    tables = defaultdict(list)
    for a in idx.assets:
        if (
            a.kind == ("GRID" if a.page in recovered else "CELL")
            and a.row
            and a.col
            and a.bbox
            and len(a.bbox) == 4
            and a.table
        ):
            tables[a.page, a.table].append(a)
    for (page, name), cells in sorted(tables.items()):
        if len(cells) >= 4:
            yield Grid(page, name, sorted(cells, key=lambda a: (a.row, a.col)))


def restore(idx, path):
    """Preserve original anchors and new isolated grid coordinates side by side."""
    from .loader import fingerprint

    if fingerprint(path) != idx.source_sha256:
        raise ValueError("恢复前原件版本已变化")
    info = {}
    if path.suffix.lower() == ".pdf" and not any(a.kind == "GRID" for a in idx.assets):
        from .grid_recovery import recover

        info = recover(idx, path)
    if fingerprint(path) != idx.source_sha256:
        raise ValueError("恢复期间原件版本已变化")
    return dict(**inventory(idx), recovery=info)
