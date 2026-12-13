"""Evidence-first extraction from a pair of entire documents, without a supplied facility ID."""
from __future__ import annotations

from collections import defaultdict
import re

from ecoaudit.equipment import _identity, _tables
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.reconcile import UNIT, _fingerprint, _text

NAMES = {"fill_kg": "装填量", "cycle_days": "换炭间隔", "times_per_year": "年更换次数",
         "cycle_hours": "使用时数", "waste_kg_y": "年废活性炭量"}
UNITS = {"fill_kg": "kg", "cycle_days": "天", "times_per_year": "次/年",
         "cycle_hours": "h", "waste_kg_y": "kg/年"}
NUM = r"(?P<n>\d{1,7}(?:\.\d{1,6})?)"
WEIGHT = r"(?P<u>kg|千克|公斤|吨|t)(?![a-z0-9³])"
LINK = r"(?:[约为是计共需按达总合:=]|大约|左右|设计){0,7}"
FILL = re.compile(r"(?<!年)(?:总|每次|一次|单次|初次)?(?:装填|填装|初装|填充|装载|装炭|更换|填料)"
                  r"(?:活性炭)?(?:质量|重量|用量|总量|量)?" + LINK + NUM + WEIGHT, re.I)
WASTE = re.compile(r"(?:年(?:产生|产)?废活性炭(?:产生量|量)?|废活性炭(?:\([a-z0-9-]+\))?(?:年)?"
                   r"(?:产生量|产生|量|年产生量)?|(?:折算|故|则)?年产生量)" + LINK + NUM + WEIGHT +
                   r"(?P<annual>/(?:a|年))?", re.I)
INTERVAL = re.compile(r"(?<![\d.~到至\-])(?:每隔|每|约每)?(?P<n>\d{1,5}(?:\.\d{1,2})?|半|一|两|二|三|四|五|六|八|十|十二)"
                      r"(?P<u>个月|月|年|日|天|周|季度|小时|h)(?:左右)?(?:对(?:箱体|吸附箱)?(?:内的?)?活性炭)?"
                      r"(?:进行|需|约|整体|统一|定期|全部|一次性|予以|应|就){0,4}(?:更换|换炭)(?:活性炭)?(?:一次|1次)?", re.I)
PERIOD = re.compile(r"(?:更换|换炭)(?:周期|间隔|频率|频次)" + LINK + r"(?:每)?"
                    r"(?P<n>\d{1,5}(?:\.\d{1,2})?|半|一|两|二|三|四|五|六|八|十|十二)"
                    r"(?P<u>个月|月|年|日|天|周|季度|小时|h)(?:/次)?", re.I)
TIMES = re.compile(r"(?:每年|年均|一年|全年|年)(?:对活性炭|活性炭)?(?:整体|全部)?(?:更换|换炭)(?:次数|活性炭)?"
                   + LINK + NUM + r"次|(?:更换|换炭)(?:次数|频次|频率|周期)?" + LINK +
                   r"(?P<per>\d{1,3})次/(?:年|a)", re.I)
OTHER = re.compile(r"过滤棉|催化剂|废水|过滤网|滤芯|水帘水|漆渣|液压油|机油|包装桶|过滤材料|喷淋水|废油|冷却水|溶剂|废气处理药剂")
HISTORICAL = re.compile(r"原(?:有)?(?:工程|项目|环评|审批|厂区)|现有(?:项目|工程)|技改前|迁建前|扩建前|引用环评|环评批复|他厂|类比|原设计")
UNSAFE = re.compile(r"不低于|不超过|小于|大于|至少|不得高于|最多|不多于|不限于|最少|不少于|最低|上限|参考值|参考表|示例|举例|未采用|不采用|无需|未设置|不涉及|取消|不得少于|[<>≤≥]")
BOX = re.compile(r"(?:每|单|各)(?:个|只|台)?(?:活性炭)?(?:箱|级|层|床|套|罐|台)|第[一二三四五\d]+(?:级|箱|层|床)")
VALUES = dict(zip("半一两二三四五六八十", (.5, 1, 2, 2, 3, 4, 5, 6, 8, 10)))
VALUES["十二"] = 12
FACTORS = {"年": 365, "个月": 30, "月": 30, "季度": 90, "日": 1, "天": 1, "周": 7, "h": 1, "小时": 1}
NOTE = ("只对照文件记载。设计估算、单箱与整套、实测及折算量应分开核实。缺少共同设施编号时仅提示项目层面的差异，"
        "不能认定为同一装置或合规结论。区间、下限、脱附频率与整套换炭间隔不混用。")


def _num(value):
    return VALUES[value] if value in VALUES else float(value)


def _mass(n, unit):
    return round(float(n) * (1000 if unit.lower() in {"吨", "t"} else 1), 6)


def _nearby(asset_list):
    """Consecutive PDF lines only, retaining the exact IDs crossed by a match."""
    group = []
    for a in asset_list:
        if a.kind != "TXT" or (group and (group[-1].page != a.page or
                (a.bbox and group[-1].bbox and a.bbox[1] - group[-1].bbox[3] > 38))):
            if group:
                yield group
            group = []
        if a.kind == "TXT":
            group.append(a)
        elif a.kind in {"CELL", "TBL"} and len(a.text) >= 6 and "活性炭" in a.text:
            yield [a]
    if group:
        yield group


def _record(idx, field, value, excerpt, sources, scope, role, facility="", **extra):
    return dict(document=idx.project_code, field=field, value=round(value, 6), unit=UNITS[field],
                excerpt=excerpt[:95], page=sources[-1].page, ids=list(dict.fromkeys(a.asset_id for a in sources)),
                scope=scope, role=role, facility=facility, **extra)


def _prose(idx, acceptance):
    for lines in _nearby(idx.assets):
        spans, body = [], ""
        for line in lines:
            text = _text(line.text)
            if body[-1:].isdigit() and text[:1].isdigit():
                body += " "
            spans.append((len(body), len(body) + len(text), line))
            body += text
        if "活性炭" not in body:
            continue
        for field, pattern in (("fill_kg", FILL), ("cycle_days", INTERVAL), ("cycle_days", PERIOD),
                               ("times_per_year", TIMES), ("waste_kg_y", WASTE)):
            for m in pattern.finditer(body):
                start, end = m.span()
                before = body[max(0, start-95):start]
                tail = body[end:end+15]
                local = re.split(r"[。;!?]", before)[-1]
                if "活性炭" not in local + m[0] and re.match(r"^(?:本项目|按|则|其中|故|取|,|填装|装填)", local + m[0]):
                    prev = re.split(r"[。;!?]", before)
                    if len(prev) > 1 and re.search(r"活性炭(?:\d+(?:\.\d+)?(?:kg|t|吨))?$", prev[-2], re.I):
                        local = prev[-2] + "。" + local
                context = local + m[0]
                carbon = context.rfind("活性炭")
                if carbon < 0 or OTHER.search(context[carbon:]) or OTHER.match(tail):
                    continue
                lead = local.split(",")[-1]
                if (HISTORICAL.search(local) or UNSAFE.search(lead + m[0]) or
                        re.match(r"^(?:左右)?(?:[~±—\-到至]|或\d|以上|以下|以内|不等|[、,]\d|每年)", tail)):
                    continue
                if re.search(r"[\d~至到.\-]$", lead) and field == "cycle_days":
                    continue
                if field == "fill_kg":
                    if (re.match(r"/|每年|每月|每季", tail) or re.search(r"(?:年|月|日|全年|每年)(?:活性炭)?$", lead)
                            or "废活性炭" in lead or re.search(r"年(?:用|耗|消耗|更换)|最大|最小", lead)):
                        continue
                    if "更换" in m[0] and not re.search(r"每次|一次|单次", lead + m[0]):
                        continue
                    if "量" not in m[0] and "活性炭" not in lead + m[0]:
                        continue
                if field == "waste_kg_y":
                    if not (m["annual"] or "年" in m[0]):
                        continue
                    if "废活性炭" not in context and not re.search(r"活性炭总(?:装填|填装)", context):
                        continue
                    if re.search(r"每(?:半|[两二三\d]+)$", lead):
                        continue
                if field == "cycle_days" and (re.match(r"(?:[2-9]\d*|[两二三四])次", tail) or
                                               re.search(r"年(?:用量|产生量)", lead)):
                    continue
                if field == "times_per_year" and re.search(r"[两半二三四五\d]$", lead):
                    continue
                ids = set(UNIT.findall(local.upper()))
                if len(ids) > 1:
                    continue
                facility = next(iter(ids), "")
                scope = "未注明"
                if re.search(r"总装填|总填装|共计|合计|总量|整套|整体更换|总计", lead + m[0]):
                    scope = "合计"
                elif BOX.search(lead + m[0]) or (field == "cycle_days" and BOX.search(local)):
                    scope = "单箱或单级"
                elif field == "waste_kg_y":
                    scope = "年产生量"
                role = "验收记载" if acceptance else "环评记载"
                if acceptance and re.search(r"设计方案|根据设计|设计值|设计单位|预计|估算", local):
                    role = "设计估算"
                elif acceptance and re.search(r"环评(?:中|报告|值|要求|阶段|预测|设计)|参考环评", local):
                    role = "环评转引"
                meta = {}
                category = field
                if field == "cycle_days":
                    unit = m["u"].lower()
                    n = _num(m["n"])
                    value = n * FACTORS[unit]
                    if unit in {"小时", "h"}:
                        category = "cycle_hours"
                    elif unit in {"年", "个月", "月", "季度"}:
                        meta["months"] = n * {"年": 12, "月": 1, "个月": 1, "季度": 3}[unit]
                elif field == "times_per_year":
                    value = _num(m["n"] or m["per"])
                else:
                    value = _mass(m["n"], m["u"])
                if value <= 0 and field != "waste_kg_y":
                    continue
                used = [a for x, y, a in spans if y > start - len(local) and x < end]
                if not used:
                    continue
                # Retain a short field quotation, not an entire line with unrelated text.
                excerpt = (lead[-18:] + m[0]) if "活性炭" not in m[0] else m[0]
                yield _record(idx, category, value, excerpt, used, scope, role, facility, **meta)


def _tabular(idx, acceptance):
    """Require a unique value with its own header or cell unit and row identity."""
    for table in _tables(idx).values():
        rows = [table[k] for k in sorted(table)]
        if len(rows) < 2:
            continue
        head = rows[0]
        labels = {c: _text(cell.text) for c, cell in head.items()}
        for row in rows[1:]:
            # A circled footnote must never turn 6.591③ into 6.5913 via NFKC.
            text = {c: _text(re.sub(r"[①-⑳]", "#", a.text)) for c, a in row.items()}
            waste = [row[c] for c, t in text.items() if re.fullmatch(r"废活性炭(?:\([a-z0-9-]+\))?", t, re.I)]
            facility = [row[c] for c, t in text.items() if UNIT.fullmatch(t)]
            if len(facility) > 1:
                continue
            for c, name in labels.items():
                if c not in text or HISTORICAL.search(name) or UNSAFE.search(name):
                    continue
                if len(waste) == 1 and re.search(r"产生量|产生总量|产生数量|年产量", name):
                    field = "waste_kg_y"
                    if not re.search(r"/(?:a|年)|年产|年(?:度)?产生|折算年", name + text[c], re.I):
                        continue
                elif re.search(r"活性炭(?:总|一次|单次)?(?:装填|填装|初装|填充)量", name) and "年" not in name:
                    field = "fill_kg"
                else:
                    continue
                if re.search(r"统计期|验收期|暂存|贮存", name) or (acceptance and re.search(r"环评|批复|审批", name)):
                    continue
                amount = re.fullmatch(r"(\d{1,7}(?:\.\d+)?)(kg|千克|公斤|t|吨)?(?:/a|/年)?[#*①②③④]?", text[c], re.I)
                if not amount:
                    continue
                units = re.findall(r"kg|千克|公斤|吨|t", name, re.I)
                if amount[2]:
                    units.append(amount[2])
                factors = {_mass(1, u) for u in units}
                if len(factors) != 1:
                    continue
                role = "验收记载" if acceptance else "环评记载"
                if re.search(r"折算|预估|估算", name) or re.search(r"[#*①②③④]", text[c]):
                    role = "折算或脚注值"
                scope = "年产生量" if waste else "单箱或单级" if BOX.search(name) else "合计" if "总" in name else "未注明"
                sources = [head[c], *waste, *facility, row[c]]
                yield _record(idx, field, float(amount[1])*factors.pop(), ("废活性炭 " if waste else "") +
                              name + " " + row[c].text.strip(), sources, scope, role, _text(facility[0].text).upper() if facility else "")


def extract(idx, acceptance):
    unique = {}
    for r in [*_prose(idx, acceptance), *_tabular(idx, acceptance)]:
        key = (r["field"], r["page"], r["value"], r["facility"], r["role"], r["scope"])
        unique.setdefault(key, r)
    return list(unique.values())


def _choose(records, field):
    rows = [r for r in records if r["field"] == field and r["role"] != "环评转引" and r["scope"] != "单箱或单级"]
    if field == "fill_kg" and any(r["scope"] == "合计" for r in rows):
        rows = [r for r in rows if r["scope"] == "合计"]
    if len({(r["value"], r.get("months"), r["facility"]) for r in rows}) == 1:
        return rows[0]
    return None


def compare_carbon(eia: AssetIndex, acceptance: AssetIndex):
    """No guessed facility binding. Unnumbered values only support a document-level review."""
    result = dict(status="insufficient", comparisons=[], evidence=[], note=NOTE,
                  documents=[dict(code=i.project_code, sha256=i.source_sha256) for i in (eia, acceptance)])
    if (not eia.source_sha256 or not acceptance.source_sha256 or eia.source_sha256 == acceptance.source_sha256
            or eia.project_code == acceptance.project_code or _fingerprint(eia) == _fingerprint(acceptance)):
        return dict(result, reason="需要两份不同的原始文件。")
    names = [_identity(i) for i in (eia, acceptance)]
    if len(names[0]) != 1 or names[0].keys() != names[1].keys():
        return dict(result, reason="项目名缺失、多义或不一致，已停止比对。")
    project = next(iter(names[0]))
    result.update(project=project, project_evidence=[n[project] for n in names])
    left, right = extract(eia, False), extract(acceptance, True)
    result["evidence"] = left + right
    for field, label in NAMES.items():
        a, b = _choose(left, field), _choose(right, field)
        item = dict(field=field, label=label, eia=a, acceptance=b, status="insufficient", delta=None,
                    reason="缺证、仅有单箱值、仅转引环评或有多种口径，不能唯一比对。")
        if a and b:
            if a["facility"] and b["facility"] and a["facility"] != b["facility"]:
                item.update(reason="两份文件标明的设施编号不一致。")
            elif field == "cycle_days" and ("months" in a) != ("months" in b):
                item.update(reason="日历月与天数口径不同，不能直接相减。")
            else:
                months = field == "cycle_days" and "months" in a
                key = "months" if months else "value"
                delta = round(b[key] - a[key], 6)
                same_id = bool(a["facility"] and b["facility"])
                item.update(delta=delta, delta_unit="月" if months else a["unit"],
                            status="different" if delta else "same_value",
                            basis="共同编号" if same_id else "项目层面",
                            reason="文件记载值对照，需核实设施范围、设计版本和实际运行条件。")
        result["comparisons"].append(item)
    if any(x["status"] != "insufficient" for x in result["comparisons"]):
        result["status"] = "review"
    return result
