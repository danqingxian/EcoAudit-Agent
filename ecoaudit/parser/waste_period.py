"""Time-basis checks. A footnoted batch mass stays a mass, never kg/year."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re
import unicodedata


def _norm(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def interval_note(idx, page, table):
    notes = []
    for a in idx.page_assets(page):
        if a.table != table or a.kind not in ("ROW", "TXT", "TBL"):
            continue
        txt = _norm(a.text)
        pattern = r"注\*[:]?((?:19|20)\d\d[.年/-]\d{1,2}月?)[~至\-—]((?:19|20)\d\d[.年/-]\d{1,2}月?)(?:的)?(?:统计量|统计期|统计数据)"
        if m := re.fullmatch(pattern, txt):
            dates = [tuple(map(int, re.findall(r"\d+", s))) for s in m.groups()]
            if dates[0] <= dates[1] and all(1 <= d[1] <= 12 for d in dates):
                notes.append(a)
    return notes[0] if len(notes) == 1 else None


def stated_period(idx, note):
    """Require an explicit reference to this table. Never borrow a neighbouring date."""
    year_month = r"((?:19|20)\d\d)[.年/-](0?[1-9]|1[0-2])月?份?"
    span = re.compile(year_month + r"[~至\-—]" + year_month + r"(?!\d)")

    def describe(m):
        a, b, c, d = map(int, m.groups())
        if (a, b) <= (c, d):
            return f"{a}年{b}月至{c}年{d}月"

    match = span.search(_norm(note.text))
    printed = describe(match) if match else None
    if not printed:
        return
    prefix = (
        r"表"
        + re.escape(_norm(note.table))
        + r"(?![.\d-])[^。；表]{0,16}[。；，,]?(?:本项目)?(?:固废|固体废物)?(?:处置量(?:及|和|与)产生量|产生量(?:及|和|与)处置量|统计期|统计时间|统计范围)(?:为|自|:)?"
    )
    candidates = []
    for page in range(max(1, note.page - 1), note.page + 1):
        lines = [a for a in idx.page_assets(page) if a.kind == "TXT"]
        for i, first in enumerate(lines):
            if "表" not in first.text:
                continue
            for n in range(1, min(3, len(lines) - i) + 1):
                anchors = lines[i : i + n]
                txt = "".join(_norm(a.text) for a in anchors)
                m = re.search(prefix + span.pattern + r"(?:的|统计|[。，；,]|$)", txt)
                if m:
                    if describe(m):
                        candidates.append((anchors, describe(m), printed))
                    break
    if len(candidates) == 1 and candidates[0][1] != printed:
        return candidates[0]


def scale(role, text):
    t = _norm(text)
    head = {
        "monthly": r"(?:当月|月度?|监测月|本月|实测月)(?:实际)?产生量",
        "projected": r"(?:折算|推算|换算|折合)(?:全年|年)产生量",
        "year_handled": r"(?:实际|处理|委托)?处置量",
        "batch_generated": r"(?:实际|本期|当期)产生量\*",
        "batch_handled": r"(?:实际|本期|当期)(?:处理)?处置量\*",
    }
    if role not in head:
        return None
    period = "" if role.startswith("batch") else "/月" if role == "monthly" else "/(?:a|年)"
    m = re.fullmatch(head[role] + r"\(?(kg|千克|公斤|吨|t)" + period + r"\)?", t)
    return (1000 if m[1] in ("吨", "t") else 1) if m else None


def warnings(rows, evidence):
    grouped = defaultdict(dict)
    for r in rows:
        if r.get("column_kind") == "annualized":
            grouped[r["document"], r["page"], *r["column_group"]][r["column_role"]] = r
    for (_, page, table, row), b in grouped.items():
        if set(b) != {"monthly", "projected", "year_handled"}:
            continue
        m, y, z = [b[k] for k in ("monthly", "projected", "year_handled")]
        month, projected, handled = [Decimal(str(r["value"])) for r in (m, y, z)]
        if month <= 0 or projected != month * 12 or handled != month:
            continue
        yield dict(
            kind="period_question",
            status="needs_evidence",
            evidence=[evidence(x) for x in (m, y, z)],
            text=(
                f"第{page}页表{table}中{m['column_subject']}，月产生量 {float(month):.12g} kg/月，"
                f"乘 12 与表内折算年量 {float(projected):.12g} kg/年相符。处置列标为年量，"
                f"填了 {float(handled):.12g} kg/年，数值恰好与月量相同。请确认填的是当月还是全年，"
                "并核对统计期和转移记录。不能按两列差额推断去向或排放。"
            ),
        )
