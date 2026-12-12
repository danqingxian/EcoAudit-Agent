"""人工选证复算。只使用当前报告中由复核人明确指定的量，不补默认值。"""
from __future__ import annotations

from decimal import Decimal, localcontext
import re
import unicodedata

from ecoaudit.parser.assets import AssetIndex
from ecoaudit.reconcile import UNIT, conflicting_periods, period_sources

_REQUIRED = {"facility", "basis", "sets", "confirmed", "confirmation",
             "fill", "cycles", "removed", "waste"}
_FIELDS = {
    "fill": ("装填量", r"(?:填充|填装|装填|安装)量|装填活性炭"),
    "cycles": ("年报废批次", r"(?:年|全年|每年|一年)[^。；，,;]{0,12}(?:更换|报废)|(?:更换|报废)[^。；，,;]{0,10}(?:次|批)/年"),
    "removed": ("年吸附量", r"吸附量|吸附(?:有机)?废气的?量|年吸附有机废气|削减量|去除量|吸附有机物量"),
    "waste": ("年废炭量", r"废(?:活性)?炭(?:年|的)?产生量|废(?:活性)?炭量"),
    "set_evidence": ("设备套数", r"套[^。；，,;]{0,15}活性炭|活性炭[^。；，,;]{0,15}套"),
}
_MASS = {"吨": 1000, "t": 1000, "kg": 1, "千克": 1, "公斤": 1}
_YEAR = {f"{u}/{period}": factor for u, factor in _MASS.items() for period in ("a", "年")}
_FACTORS = {"fill": _MASS, "removed": _YEAR, "waste": _YEAR,
            "cycles": {"次": 1, "批": 1, "次/年": 1, "批/年": 1}, "set_evidence": {"套": 1}}
# 不合并两个独立数字，不用部分字符串把 13 套缩短为 3 套，或把 t/a 截断成 t。
_QUANTITY = re.compile(r"(?<![\d.+\-−])([0-9]+(?:\.[0-9]+)?)\s*"
                       r"((?:千克|公斤|kg|吨|t|次|批|套)(?:\s*/\s*(?:年|a))?)(?![a-zA-Z/])")


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(?<=\d)\s+(?=\d)", " ", text)
    return re.sub(r"(?<!\d)\s+|\s+(?!\d)", "", text)


def _nonempty_text(obj: object, field: str, limit: int) -> str:
    if not isinstance(obj, str) or not obj.strip() or len(obj) > limit:
        raise ValueError(f"{field} 需填写 1 到 {limit} 个字符。")
    return obj.strip()


def next_waste_line(idx, pos):
    """Allow one label split at a physical page break with only a page number and report heading in between."""
    first = idx.assets[pos]
    if (first.kind != "TXT" or not first.bbox or first.bbox[1] < 550
            or not re.search(r"废活性炭(?:年)?产生量(?:为|约为)?$", _clean(first.text))):
        return None
    # PDF extraction stores all table records after the page's text, even when the
    # table is printed above the final sentence. Skip only that earlier geometry.
    rows = []
    for j in range(pos + 1, len(idx.assets)):
        row = idx.assets[j]
        if (row.kind in {"TBL", "ROW", "CELL"} and row.page == first.page
                and row.bbox and len(row.bbox) == 4 and row.bbox[3] <= first.bbox[1]):
            continue
        rows.append(row)
        if len(rows) == 3:
            break
    if len(rows) != 3 or any(r.kind != "TXT" or not r.bbox for r in rows):
        return None
    foot, head, value = rows
    if (foot.page != first.page or head.page != value.page or value.page != first.page + 1
            or foot.bbox[1] <= first.bbox[1] or not 0 <= head.bbox[1] < value.bbox[1] <= 130
            or not re.fullmatch(r"[-—]?\d{1,4}[-—]?", _clean(foot.text))
            or not re.fullmatch(r".{1,120}环境影响报告[表书]", _clean(head.text))
            or not re.match(r"^(?:约为|约|为)?\d+(?:\.\d+)?(?:kg|t|吨|千克)/(?:a|年)[。,;]", _clean(value.text))):
        return None
    return value


def _verify(idx, name, entry, positions):
    label, role = _FIELDS[name]
    if not isinstance(entry, dict) or set(entry) != {"asset_ids", "quote", "value", "unit"}:
        raise ValueError(f"{label} 须明确指定 asset_ids、quote、value、unit。")
    ids = entry["asset_ids"]
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 3
            or not all(isinstance(aid, str) and aid.startswith(idx.project_code + "_P")
                       and aid in positions for aid in ids)):
        raise ValueError(f"{label} 证据须为当前报告的 1 至 3 个原文编号。")
    assets = [idx.get(aid) for aid in ids]
    continuation = (name == "waste" and len(ids) == 2
                    and next_waste_line(idx, positions[ids[0]]) is assets[1])
    if len(ids) > 1 and not continuation and (any(a.kind != "TXT" or a.page != assets[0].page for a in assets)
                          or any(positions[aid] != positions[ids[0]] + j for j, aid in enumerate(ids))):
        raise ValueError(f"{label} 跨行时只允许同页、顺序连续的正文。")
    lines = [_clean(a.text) for a in assets]
    text = "".join(lines)
    excerpt = _nonempty_text(entry["quote"], "quote", 300)
    quote = _clean(excerpt)
    start = text.find(quote)
    stop = start + len(quote)
    if start < 0 or text.count(quote) != 1 or start >= len(lines[0]) or stop <= len(text) - len(lines[-1]):
        raise ValueError(f"{label} 引文须唯一、逐字对应全部指定行。")
    if not re.search(role, quote):
        raise ValueError(f"{label} 引文缺少字段名称或年度说明。")
    # 对原行做数字边界检查，以免从更长的数字、单位、区间中截取一个候选值。
    matches = [m for m in _QUANTITY.finditer(text) if start <= m.start() and m.end() <= stop]
    if len(matches) != 1:
        raise ValueError(f"{label} 请在引文中保留唯一一个完整的量值和单位。")
    match = matches[0]
    if re.search(r"(?:\d[,，]|[<≤>≥~～±]|[0-9][—至])$", text[:match.start()]):
        raise ValueError(f"{label} 不能使用范围或非完整数字。")
    relation = text[start:match.start()]
    if name in ("fill", "removed", "waste") and not re.search(
            f"(?:{role})[的为约合计共按取值预计达年是:=]*$", relation):
        raise ValueError(f"{label} 数字前需包含直接对应的原文字段。")
    raw, unit = match.groups()
    factors = _FACTORS[name]
    if name == "removed" and re.search(r"年吸附(?:有机废气|有机物量|量)[约为共计达]*$", relation):
        factors = {**factors, **_MASS}
    if (not isinstance(entry["value"], str) or entry["value"] != raw or
            entry["unit"] != unit or unit not in factors or len(raw) > 18):
        raise ValueError(f"{label} 数字或单位不匹配，请原样填写，勿预先换算。")
    value = Decimal(raw)
    if value < 0 or (name in ("cycles", "fill", "set_evidence") and value == 0):
        raise ValueError(f"{label} 数值超出允许范围。")
    if name in ("cycles", "set_evidence") and value != value.to_integral_value():
        raise ValueError(f"{label} 只能填写整数。")
    clause = re.split(r"[。,;!?]", text[:match.start()])[-1]
    if name == "fill" and re.search(r"单(?:个)?(?:级|箱|吸附室)|每(?:级|箱|个吸附室)|过滤棉|催化剂", clause):
        raise ValueError("装填量须为完整设备或全组总量，不可使用单级、单箱或其他耗材的量。")
    if name in ("waste", "removed") and re.search(r"单套|每套|每台|单台", clause):
        raise ValueError(f"{label} 必须是所选范围内的年度合计。")
    if name == "removed" and not re.search(r"VOCs?|有机|非甲烷总烃|活性炭|吸附", quote, re.I):
        raise ValueError("去除量需要明确有机废气或活性炭吸附语境。")
    if re.match(r"(?:至|到|以上|以下|每|[~±×—–-]|、\d)", text[match.end():]):
        raise ValueError(f"{label} 数值可能属于范围或分项，请先核对计量口径。")
    factor = factors[unit]
    normalized = value * factor
    return normalized, clause, {"field": name, "asset_id": ids[0], "asset_ids": list(ids), "page": assets[0].page,
                        "pages": sorted({a.page for a in assets}),
                        "quote": excerpt, "value": raw, "unit": unit, "normalized": float(normalized),
                        "normalized_unit": {"fill": "kg", "cycles": "批/年", "removed": "kg/a",
                                            "waste": "kg/a", "set_evidence": "套"}[name]}


def supplement(idx: AssetIndex, selection: dict) -> dict:
    """校验证据后按复核人确认的完整设备、全年报废批次和年度合计复算。

    confirmed 必须由复核人确认同一项目和设施组、无再生回用、无跨年库存变化，
    整批报废次数的口径已核实，吸附物全部进入废炭。绝不代替复核人推断这些条件。
    """
    if not isinstance(selection, dict) or not _REQUIRED.issubset(selection):
        raise ValueError("缺少必填参数，请给出设施、口径、套数、确认说明以及四份原文证据。")
    if selection["confirmed"] is not True:
        raise ValueError("须由复核人明确确认本次核算前提。")
    facility = _nonempty_text(selection["facility"], "facility", 120)
    confirmation = _nonempty_text(selection["confirmation"], "confirmation", 800)
    basis, sets = selection["basis"], selection["sets"]
    if basis not in ("per_set", "total") or type(sets) is not int or not 1 <= sets <= 1_000_000:
        raise ValueError("basis 限 per_set 或 total，sets 须为正整数。")
    if basis == "total" and sets != 1:
        raise ValueError("总装填量已包含全部设备，sets 须填 1，不能再次乘套数。")
    expected_keys = _REQUIRED | ({"set_evidence"} if basis == "per_set" else set())
    if set(selection) != expected_keys:
        raise ValueError("per_set 必须提供 set_evidence。total 不可另附套数证据，请勿添加其他字段。")
    positions = {a.asset_id: i for i, a in enumerate(idx.assets)}
    if len(positions) != len(idx.assets):
        raise ValueError("报告存在重复的原文编号。")
    values, evidence, refs, fill_clause = {}, [], set(), ""
    for field in _FIELDS:
        if field not in expected_keys:
            continue
        values[field], clause, record = _verify(idx, field, selection[field], positions)
        if field == "fill":
            fill_clause = clause
        # A verified excerpt can omit a year or project stage from the same line.
        # Re-read the source assets; never take scope metadata from the caller.
        record["source_parts"] = period_sources(idx, record["asset_ids"], positions)
        evidence.append(record)
        refs.update(record["asset_ids"])
    if conflicting_periods(evidence):
        raise ValueError("证据涉及不同年份或建设分期，已停止核算。请按同一统计期重新选证。")
    if basis == "per_set" and values["set_evidence"] != sets:
        raise ValueError("填写的套数与设备套数证据不一致。")
    if basis == "per_set" and re.search(r"合计|总装填量|总填充量|全部设备", fill_clause):
        raise ValueError("不可把总装填量当作单套用量。")
    if basis == "total" and re.search(r"每套|单套|每台|单台", fill_clause):
        raise ValueError("不可把单套装填量当作总量。")
    equipment = {m[0].upper() for line in [facility, *(idx.get(ref).text for ref in refs)]
                 for m in UNIT.finditer(line)}
    if len(equipment) > 1:
        raise ValueError("证据出现多个设施标识，请分别复核。")
    with localcontext() as ctx:
        ctx.prec = 72
        fresh = values["fill"] * sets * values["cycles"]
        expected = fresh + values["removed"]
        reported = values["waste"]
        delta = reported - expected
        tolerance = max(Decimal("0.1"), max(expected, reported) / 100)
    return {"status": "consistent" if abs(delta) <= tolerance else "review",
            "mode": "manual_evidence", "project_code": idx.project_code,
            "facility": facility, "basis": basis, "sets": sets, "confirmation": confirmation,
            "formula": "年废炭量（kg）= 装填量（kg）× 设备组数 × 年整批报废次数 + 年实际吸附量（kg）",
            "annual_carbon_kg": float(fresh), "expected_kg": float(expected),
            "reported_kg": float(reported), "delta_kg": float(delta), "tolerance_kg": float(tolerance),
            "tolerance": "取绝对 0.1 kg 与两数较大值的 1% 中的较大者，仅供筛查",
            "evidence": evidence,
            "note": "仅验证所选原文与已确认假设下的质量关系。装置归属、运行前提和实际报废次数仍由复核人负责。"}
