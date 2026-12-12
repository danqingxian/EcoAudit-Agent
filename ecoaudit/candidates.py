"""离线定位可供人工补证的量值。按原文顺序返回，不选择、不换算、不确认。"""
from __future__ import annotations

from bisect import bisect_left
import re
import unicodedata

from ecoaudit.parser.assets import AssetIndex
from ecoaudit.reconcile import conflicting_periods, period_sources
from ecoaudit.supplement import _FACTORS, _FIELDS, _MASS, _QUANTITY, _verify, next_waste_line

# 只从紧邻数字的短语提取字段名称；不把同段落中最近的任意数字配给字段。
_LINK = r"[的为约合计共按取值预计达年是:=]*"
_CARBON = r"(?:活性炭(?:吸附装置|吸附设施|箱)?)?"
_SCOPE = r"(?:单个吸附室|每个吸附室|每套|单套|每台|单台|整套|合计|每级|单级|单箱|每箱|一次|单次|总|最少|最低|过滤棉|催化剂)?"
_PART = r"(?:单套|每套|每台|单台)?"
_PREFIX = {
    "fill": re.compile(_SCOPE + _CARBON + _SCOPE + r"(?:填充量|填装量|装填量|安装量|装填活性炭)" + _LINK + "$"),
    "cycles": re.compile(r"(?:废?活性炭(?:吸附装置|箱)?)?(?:每年|全年|一年|年)?"
                         r"(?:约|应|需|共|累计|整套){0,3}(?:更换|报废)(?:次数|批次)?" + _LINK + "$"),
    "removed": re.compile(_PART + _CARBON + r"(?:对)?(?:VOCs?|有机物|有机废气|非甲烷总烃)?(?:的)?(?:年)?"
                          r"(?:吸附量|吸附(?:有机)?废气的?量|年吸附有机废气|削减量|去除量|吸附有机物量)" + _LINK + "$", re.I),
    "waste": re.compile(_PART + r"(?:项目|全年|年)?废(?:活性)?炭(?:的|年)?(?:更换)?(?:产生量|量)" + _LINK + "$"),
}
_SETS_AFTER = re.compile(r"(?:二级|一级|三级|两级|串联|并联|颗粒|蜂窝|组合式|固定床){0,4}"
                         r"活性炭(?:吸附(?:装置|设施|设备|系统|塔|箱)?|设备|箱|塔)?")
_SETS_BEFORE = re.compile(r"活性炭(?:吸附)?(?:设备|装置|设施|系统|箱|塔)?(?:数量|共计|共|合计|为|设有|设){0,3}$")


def _mapped_line(raw: str) -> tuple[str, list[int]]:
    """给规范化字符保留源串下标，供引文回填原空格和标点。数字间空格不可丢失。"""
    parts, offsets = [], []
    space = None
    for i, char in enumerate(raw):
        for ch in unicodedata.normalize("NFKC", char):
            if ch.isspace():
                space = i
                continue
            if space is not None and parts and parts[-1].isdigit() and ch.isdigit():
                parts.append(" ")
                offsets.append(space)
            space = None
            parts.append(ch)
            offsets.append(i)
    return "".join(parts), offsets


def _matches(text, quantity):
    """一个短引文只保留一个量值，设备套数的名称可出现在数字前或后。"""
    left, right = quantity.span()
    begin = max(0, left - 64)
    prefix = text[begin:left]
    if quantity[2] == "套":
        after = _SETS_AFTER.match(text, right)
        before = _SETS_BEFORE.search(prefix)
        if after:
            yield "set_evidence", left, after.end()
        elif before:
            yield "set_evidence", begin + before.start(), right
        return
    for field, regex in _PREFIX.items():
        if quantity[2] not in _FACTORS[field] and not (field == "removed" and quantity[2] in _MASS
                and re.search(r"年吸附(?:有机废气|有机物量|量)[约为共计达]*$", prefix)):
            continue
        head = regex.search(prefix)
        if head:
            yield field, begin + head.start(), right


def candidates(idx: AssetIndex, page: int | None = None) -> list[dict]:
    """逐项列出装填量、年批数、年吸附量、年废炭量和套数的原文片段。

    selectable 仅表示该条证据能单独通过 supplement 的格式与原文核验。
    设施、计量边界、年度和组合是否适用仍由复核人逐项确认。
    只将每条的 asset_ids、quote、value、unit 传入 supplement。
    """
    if page is not None and (type(page) is not int or page < 1):
        raise ValueError("页码须为从 1 开始的整数。")
    positions = {a.asset_id: i for i, a in enumerate(idx.assets)}
    if len(positions) != len(idx.assets):
        raise ValueError("报告存在重复的原文编号，无法唯一选择证据。")
    mapped = {}
    seen = set()
    result = []
    for i, first in enumerate(idx.assets):
        if page is not None and first.page != page:
            continue
        if first.kind not in {"TXT", "TBL", "ROW", "CELL"} or not first.text.strip():
            continue
        # 引文可跨同一物理页上至多三行连续正文。表格只允许单条原文，避免跨列误配。
        rows = [first]
        continuation = next_waste_line(idx, i)
        if continuation:
            rows.append(continuation)
        elif first.kind == "TXT":
            for a in idx.assets[i+1:i+3]:
                if a.page != first.page or a.kind != "TXT" or not a.text.strip():
                    break
                rows.append(a)
        text, ends = "", []
        for row in rows:
            if row.asset_id not in mapped:
                mapped[row.asset_id] = _mapped_line(row.text)
            text += mapped[row.asset_id][0]
            ends.append(len(text))
        # 一个窗口内只产出从首行开始的候选，保留其他行的同值证据。
        for q in _QUANTITY.finditer(text):
            for field, start, stop in _matches(text, q):
                if start >= ends[0]:
                    continue
                # 下一窗口可能只看到“装填量”，漏掉上一行的“单个吸附室”等范围限制。
                # 用量值的物理结束位置去重，保留第一次看到的完整前缀，不合并异处同值。
                end_row = bisect_left(ends, q.end())
                key = (field, rows[end_row].asset_id, ends[end_row] - q.end())
                if key in seen:
                    continue
                seen.add(key)
                last = bisect_left(ends, stop)
                spans = rows[:last + 1]
                quotes = [row.text for row in spans]
                end_offset = stop - (ends[last - 1] if last else 0) - 1
                quotes[-1] = quotes[-1][:mapped[spans[-1].asset_id][1][end_offset] + 1]
                quotes[0] = quotes[0][mapped[first.asset_id][1][start]:]
                entry = {"asset_ids": [row.asset_id for row in spans], "quote": "".join(quotes),
                         "value": q[1], "unit": q[2]}
                context = period_sources(idx, entry["asset_ids"], positions)
                reason = ""
                try:
                    if any(q.start(1) < boundary < q.end(1) for boundary in ends):
                        raise ValueError("数字跨行断开，请核实原件，不能直接合并。")
                    _verify(idx, field, entry, positions)
                    if conflicting_periods(context):
                        raise ValueError("原文涉及不同年份或建设分期，请核对统计范围。")
                except ValueError as exc:
                    # 单级量、局部量或年度口径缺失等仍展示，防止复核人误以为原文没有其他数值。
                    reason = str(exc)
                result.append({**entry, "field": field, "label": _FIELDS[field][0], "page": first.page,
                               "pages": sorted({a.page for a in spans}), "text": "\n".join(p["quote"] for p in context),
                               "selectable": not reason, "reason": reason})
        mapped.pop(first.asset_id, None)
    return sorted(result, key=lambda item: item["page"])
