"""Bounded OCR for mixed PDFs and consecutive runs of scanned pages.

Use a stratified first pass and follow evidence into adjacent pages. Never infer
that unvisited pages contain no data. ECOAUDIT_OCR_MODE=full opts into all
remaining text-poor pages. ECOAUDIT_OCR_PAGES controls the automatic budget.
"""

from __future__ import annotations

from collections import defaultdict
import os
from pathlib import Path
import re

from .ocr import ocr_index


def _score(text):
    """Prioritize calculation/operation details over repeated general mentions."""
    if re.search("装填|填装|填充|更换周期|更换量|更换频|废活性[炭碳]|危废产生", text):
        return 5
    if re.search("活性[炭碳]|吸附装置|工业固体废物|危险废物|主要设备|排放量核算", text):
        return 4
    if re.search(
        "有组织废气|环境影响和保护措施|污染防治措施|排气筒|治理设施|排放监测|设备清单|验收意见", text
    ):
        return 3
    return int(bool(re.search("废气|污染物|固废|环保设施|监测点位", text)))


def _first(poor, text, budget, n_pages):
    """Cover identity, sparse pages alongside searchable sections, then body."""
    if len(poor) <= budget:
        return sorted(poor)
    first = [n for n in sorted(poor) if n <= 3]
    adjacent = sorted(
        poor - set(first), key=lambda n: (-max(_score(text.get(k, "")) for k in (n - 1, n + 1)), n)
    )
    first.extend(
        n for n in adjacent[: budget // 4] if any(_score(text.get(k, "")) >= 3 for k in (n - 1, n + 1))
    )
    # Use physical page positions rather than a fixed percentage of the document.
    bins = max(1, budget // 2 - 1)
    for i in range(bins):
        center = max(1, round((i + 0.5) * n_pages / bins))
        if center in poor and center > 3 and center not in first and i:
            first.append(center)
    return sorted(first[:budget])


def _next(poor, text, budget):
    candidates = {}
    for n, page in text.items():
        strength = _score(page)
        if strength:
            # Follow continuations in either direction, preferring the next page.
            for offset in [1, -1, 2, -2]:
                p = n + offset
                if p in poor:
                    rank = (strength, -abs(offset), offset > 0)
                    candidates[p] = max(rank, candidates.get(p, ()))
    ranked = sorted(candidates, key=lambda p: (candidates[p], -p), reverse=True)
    selected = ranked[:budget]
    # No useful local clues? Bisect the remaining large gaps instead.
    remaining = poor.difference(selected)
    while remaining and len(selected) < budget:
        groups = []
        for n in sorted(remaining):
            if not groups or groups[-1][-1] + 1 != n:
                groups.append([])
            groups[-1].append(n)
        longest = max(groups, key=len)
        p = longest[len(longest) // 2]
        selected.append(p)
        remaining.remove(p)
    return sorted(selected)


def _ranges(pages):
    out, last = [], None
    for n in sorted(pages):
        if last is None or n > last + 1:
            out.append(str(n))
        else:
            out[-1] = out[-1].split("–")[0] + "–" + str(n)
        last = n
    return "、".join(out)


# OCR often drops a thin slash or a narrow mass unit. A malformed token is
# only a request to read the original crop, never a unit conversion.
_INCOMPLETE = re.compile(r"(?:\d(?:\.\d+)?|^)(?:[ktg]+a|/a)(?=[,，。；;、)\s]|$)", re.I)


def _reread(idx, path, rows, engine, *, limit=8):
    """Re-read suspicious units without editing digits or existing index assets."""
    from dataclasses import replace
    from .ocr import read_cell

    primary, originals = [], []
    for raw in rows:
        chosen = raw
        suspect = _INCOMPLETE.search(raw.text)
        if suspect and limit and raw.bbox:
            limit -= 1
            x, top, x1, bottom = raw.bbox
            if suspect.start() == 0 and raw.text[0].isalpha():
                # A wrapped unit at the beginning of a continuation line.
                height = max(6, round(bottom - top))
                y = round((top + bottom) / 2)
                box = [round(x) - 2, y - height // 2 - 2, min(x1, round(x) + height * 3), y + height // 2 + 2]
                readings = []
                for scale in (1.4, 1.8):

                    def stretch(im, **kwargs):
                        return engine(im.resize((int(im.width * scale), im.height)), **kwargs)

                    try:
                        crop, _ = read_cell(path, idx, raw.page, box, engine=stretch, min_score=0.90)
                    except ValueError:
                        break
                    if re.match(r"^(?:t|kg)/a[。；，,]", crop.text, re.I) and raw.text.startswith(
                        crop.text.replace("/", "", 1)
                    ):
                        readings.append(crop.text)
                if len(readings) == 2 and readings[0] == readings[1]:
                    prefix = readings[0]
                    chosen = replace(raw, text=prefix + raw.text[len(prefix) - 1 :])
            else:
                try:
                    crop, _ = read_cell(
                        path,
                        idx,
                        raw.page,
                        [x - 2, top - 1, x1 + 2, bottom + 1],
                        engine=engine,
                        min_score=0.95,
                    )
                except ValueError:
                    crop = None
                if crop and _same_quantity(raw.text, crop.text):
                    chosen = replace(raw, text=crop.text)
        if chosen is not raw:
            originals.append(replace(raw, asset_id=raw.asset_id + "_RAW", kind="OCR_RAW"))
        primary.append(chosen)
    return primary + originals


def _same_quantity(raw, second):
    """The only admitted delta is a unit becoming explicit in a new reading."""
    if raw == second:
        return False
    for m in re.finditer(r"(?<=\d)(t|kg)/a(?=[,，。；;、)\s]|$)", second, re.I):
        if raw in [second[: m.start()] + u + second[m.end() :] for u in (m[1] + "a", "/a")]:
            return True
    return False


def scan(idx, path, *, mode=None, budget=None, engine=None):
    """Add anchored transcriptions only, leaving the PDF and existing assets intact."""
    mode = mode or os.getenv("ECOAUDIT_OCR_MODE", "auto")
    if mode not in {"auto", "full"}:
        raise ValueError("OCR 模式需为 auto 或 full")
    lines = defaultdict(list)
    visited = set()
    for a in idx.assets:
        if a.kind in {"TXT", "OCR"}:
            lines[a.page].append(a.text.strip())
            if "_OCR_" in a.asset_id:
                visited.add(a.page)
    text = {n: "".join(t) for n, t in lines.items()}
    poor = {n for n in range(1, idx.n_pages + 1) if len(text.get(n, "")) < 14} - visited
    if not poor:
        return []
    path = Path(path)
    if mode == "full":
        budget = len(poor)
    elif budget is None:
        budget = int(os.getenv("ECOAUDIT_OCR_PAGES", "26"))
    if type(budget) is not int or budget < 1:
        raise ValueError("OCR 页数预算需为正整数")
    selected = _first(poor, text, budget, idx.n_pages)
    pending, unread, errors = [], set(), []
    try:
        if engine is None:
            from rapidocr_onnxruntime import RapidOCR

            engine = RapidOCR(intra_op_num_threads=3, inter_op_num_threads=1, det_limit_side_len=1280)
        while budget > 0 and poor:
            batch = selected or _next(poor, text, min(5, budget))
            selected = []
            # Preserve the established resolution on short, mixed documents.
            result = ocr_index(
                path, idx.project_code, pages=batch, engine=engine, scale=2.5 if idx.n_pages <= 8 else 1.85
            )
            if result.source_sha256 != idx.source_sha256 or result.n_pages != idx.n_pages:
                raise ValueError("OCR 期间原件发生变化")
            pending.extend(result.assets)
            for n in batch:
                snippet = "".join(a.text.strip() for a in result.page_assets(n))
                if len(snippet) < 14:
                    unread.add(n)
                text[n] = text.get(n, "") + snippet
            budget -= len(batch)
            poor.difference_update(batch)
    except (ImportError, RuntimeError, OSError):
        errors.append("本机 OCR 未完成，请补传可检索的版本或清晰单页。")
    if pending:
        pending = _reread(idx, path, sorted(pending, key=lambda a: a.page), engine)
    for asset in pending:
        idx.add(asset)
    if visited or pending:
        errors.append("扫描页文字为 OCR 转录，使用数值前请对照原页核实。")
    if unread:
        errors.append(f"第 {_ranges(unread)} 页识别后文字仍少，请核原图。")
    if poor:
        errors.append(f"另有 {len(poor)} 页文字稀少，未做识别（第 {_ranges(poor)} 页），不能视为已核完。")
    return errors
