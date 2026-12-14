"""Complementary evidence for complete Chinese prose, including wrapped lines.

Read report claims only. The RHS of a published calculation is a claimed value,
not independent proof of the arithmetic or of the underlying equipment capacity.
"""
from __future__ import annotations

import re

from ecoaudit.carbon_compare import HISTORICAL, OTHER, UNSAFE, _mass
from ecoaudit.reason.lifecycle import infer_stage
from ecoaudit.reconcile import UNIT, _text

_MASS = r"(?P<n>\d{1,8}(?:\.\d{1,8})?)(?P<u>kg|千克|公斤|吨|t)(?![a-z\d])"
_YEAR = _MASS + r"/(?:a|年)(?![a-z\d])"
_LINK = r"(?:约为|为|约|共计|合计|计|:|=)?"
_FILL = re.compile(r"(?<![年月季废])(?:一次|单次|每次|总)?(?:装填|填装|充填|填充|装载|充装)"
                   r"(?:活性炭)?(?:质量|总量|量)(?:m)?" + _LINK + _MASS + r"(?![/·])", re.I)
_ANNUAL = re.compile(r"(?<!废)活性炭的?(?:年|总|年总)?(?:用量|使用量|更换量|消耗量)" + _LINK + _YEAR, re.I)
_WASTE = re.compile(r"废活性炭(?:\((?:含|包括)[^()。;]{1,24}\))?的?(?:年)?产生量"
                    r"(?:\((?:含|包括)[^()。;]{1,24}\))?(?:合计)?"
                    r"(?:[为=](?:[\u4e00-\u9fff+]{1,24},即)?[\d.×*+()/\-]{1,32}[=≈]|" + _LINK + r")"
                    + _YEAR, re.I)
_DAY = re.compile(r"(?:更换|换炭)(?:周期|间隔)" + _LINK + r"(?P<n>\d{1,4})[天日]"
                  r"(?:,?(?:本环评|本次评价|本项目|实际)?(?:采用|取|按)(?P<chosen>\d{1,4})[天日])?")
_CALENDAR = re.compile(r"每(?P<period>季度|季|半年|(?:[12346一二两三四六]个)?月)"
                       r"(?:对活性炭)?(?:整体)?(?:更换|换炭)(?:活性炭)?[1一]次(?:废?活性炭)?")
_TIMES = re.compile(r"(?:每年|全年|年均|(?<![半一二两三四五六七八九十\d])年)(?:整体)?(?:更换|换炭)(?:次数|活性炭)?"
                    + _LINK + r"(?P<n>\d{1,3})次(?:废?活性炭)?")
_PER_YEAR = {"季度": 4, "季": 4, "半年": 2, "月": 12,
             "一个月": 12, "二个月": 6, "两个月": 6, "三个月": 4, "四个月": 3, "六个月": 2}
_AMBIGUOUS = re.compile(r"^(?:以上|以下|以内|至|到|不等|或|[-~—–±+×*/])")
_NEGATIVE = re.compile(r"未采用|未经|不设|未设|无需|改造前|技改前|不再|取消|分批|部分更换|现有活性炭")


def _sentences(idx):
    """Keep an offset-to-asset map. Neither page nor modality is a join key."""
    text, spans, prev = "", [], None
    for asset in [*idx.assets, None]:
        if not asset or asset.kind not in ("TXT", "OCR") or (prev and (
                asset.page != prev.page or asset.kind != prev.kind or
                (asset.bbox and prev.bbox and asset.bbox[1] - prev.bbox[3] > 38))):
            if "活性炭" in text:
                for part in re.finditer(r"[^。;!?！？]+", text):
                    if "活性炭" in part[0]:
                        yield part[0], [(a, lo - part.start(), hi - part.start())
                                        for a, lo, hi in spans if lo < part.end() and hi > part.start()]
            text, spans, prev = "", [], None
            if not asset or asset.kind not in ("TXT", "OCR"):
                continue
        s = _text(asset.text)
        # A line repeating the same numeric label in parallel columns needs
        # table headers to disambiguate the stages. Do not read it as prose.
        if len(list(_FILL.finditer(s))) > 1 and not re.search("[。,;]", s):
            s = "。"
        if text[-1:].isdigit() and s[:1].isdigit():
            text += " "
        spans.append((asset, len(text), len(text) + len(s)))
        text += s
        prev = asset


def _scope(field, context):
    if field == "fill_kg":
        if re.search(r"总(?:填充|装填|填装|装载|充装)量|合计|总量", context):
            return "合计"
        if re.search(r"(?:单个|每个|单台|单套)(?:活性炭)?(?:吸附)?(?:箱|装置|罐)", context):
            return "单装置"
        if level := re.search(r"(第?[一二三四五\d]级)活性炭(?:吸附)?箱", context):
            # '二级活性炭箱' need not mean the second stage alone.
            return level[1] + "活性炭箱（分级范围待核）"
        if re.search(r"(?:一次|每次|单次)(?:填|装|充)", context):
            return "单次"
        return "未注明"
    if field == "waste_kg_y":
        return "合计" if "合计" in context else "年产生量"
    if field == "annual_kg":
        return "年用量"
    return "未注明"


def prose(idx, stage=None):
    """Extract conservative, local claims without changing the legacy parser."""
    stage = stage or infer_stage(idx)
    default = {"eia": "环评设计", "acceptance": "验收记载待核"}.get(stage, "原件记载待核")
    facts = []
    for sentence, spans in _sentences(idx):
        if HISTORICAL.search(sentence) or _NEGATIVE.search(sentence):
            continue
        for field, pattern, unit in (("fill_kg", _FILL, "kg"), ("annual_kg", _ANNUAL, "kg/年"),
                                     ("waste_kg_y", _WASTE, "kg/年"), ("cycle_days", _DAY, "天"),
                                     ("times_per_year", _CALENDAR, "次/年"),
                                     ("times_per_year", _TIMES, "次/年")):
            for m in pattern.finditer(sentence):
                start = max(0, m.start() - 76)
                prefix = sentence[start:m.start()]
                tail = sentence[m.end():]
                if (_AMBIGUOUS.match(tail) or UNSAFE.search(prefix.split(",")[-1] + m[0])
                        or re.match(r"\((?:最多|至少|上限|下限)", tail)):
                    continue
                # An explicit device claim can introduce carbon in the next
                # clause, e.g. TA...一次装填量...,要求活性炭每年更换...
                following = (field == "fill_kg" and UNIT.search(prefix.split(",")[-1]) and
                             re.match(r"(?:计算)?,(?:要求)?活性炭(?:每年|年)更换", tail))
                if "活性炭" not in m[0] and not following:
                    carbon = prefix.rfind("活性炭")
                    if carbon < 0 or OTHER.search(prefix[carbon:]) or "脱附" in prefix[carbon:]:
                        continue
                    if field == "fill_kg" and re.search(r"废活性炭|年活性炭", prefix[max(0, carbon-1):]):
                        continue
                if field == "times_per_year" and (OTHER.match(tail) or re.match(r"不能|无法|不足|不满足", tail)):
                    continue
                # Keep an explicit outlet only within this claim, never across sentences.
                start = max(start, sentence.rfind(",", 0, m.start()) + 1)
                if not following and "活性炭" not in sentence[start:m.end()]:
                    start = sentence.rfind(",", 0, sentence.rfind("活性炭", 0, m.start())) + 1
                if field == "times_per_year" and start and not UNIT.search(sentence[start:m.end()]):
                    prior = sentence.rfind(",", 0, start-1) + 1
                    lhs = sentence[prior:start-1]
                    if UNIT.search(lhs) and _FILL.search(lhs):
                        start = prior
                end = m.end() + (following.end() if following else 0)
                context = sentence[start:end]
                refs = [a for a, lo, hi in spans if lo < end and hi > start]
                facilities = set(UNIT.findall(context.upper()))
                if len(facilities) > 1:
                    continue
                role = default
                if stage == "acceptance" and re.search(r"设计|环评|估算|预计|拟每", context):
                    role = "预计达产" if "预计达产" in context else "转引设计"
                scope = _scope(field, context)
                extra = {}
                if pattern is _CALENDAR:
                    p = m["period"]
                    value = 12 // int(p[0]) if p[0].isdigit() else _PER_YEAR[p]
                    scope = f"每{p}一次（全年折算）"
                    extra["derived"] = True
                elif pattern is _DAY:
                    value = int(m["chosen"] or m["n"])
                    if m["chosen"]:
                        scope = "采用值"
                elif pattern is _TIMES:
                    value = int(m["n"])
                else:
                    value = _mass(m["n"], m["u"])
                if value > 0 or field == "waste_kg_y":
                    facts.append(dict(field=field, value=value, unit=unit, page=refs[-1].page,
                                      ids=[a.asset_id for a in refs], scope=scope, role=role,
                                      facility=next(iter(facilities)) if len(facilities) == 1 else "",
                                      excerpt=context, **extra))
    return facts
