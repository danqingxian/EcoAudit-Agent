"""Bind activated-carbon plans by named operands, keeping additions apart from totals."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re

from ecoaudit.intake_facts import clean, fact, mass

_N = r"\d{1,9}(?:\.\d{1,8})?"
_U = r"(?:kg|千克|吨|t)"
_FILL = re.compile(rf"(?:一次总装填量|总(?:装填量|填装量|炭重)|(?:活性炭总|活性总炭|总活性炭)(?:重量|质量|装填量))\(?({_U})\)?", re.I)
_TIMES = re.compile(r"年(新增)?更换(?:次数|频次)(?:\(次(?:/年|/a)?\))?")
_FRESH = re.compile(rf"(?:活性炭)?(?:年|新增|年新增)(?:更换量|用量|用炭量)\(?({_U})(?:/(?:a|年))?\)?", re.I)
_WASTE = re.compile(rf"废活性炭(?:年)?产生量\(?({_U})/(?:年|a)\)?", re.I)
_SUBJECT = re.compile(r"(?:废气)?治理设施|(?:废气)?排放口(?:编号)?|设施编号|排口编号")


def _one(header, pattern):
    hits = [(c, m) for c, a in header.items() if (m := pattern.fullmatch(clean(a.text)))]
    return hits[0] if len(hits) == 1 else (None, None)


def replacement_plans(idx):
    """Never infer total carbon weight from a single bed's volume or a density column."""
    grids = defaultdict(lambda: defaultdict(dict))
    captions = {}
    for a in idx.assets:
        key = (a.page, a.table)
        if a.kind == "CELL" and a.table:
            grids[key][a.row][a.col] = a
        elif a.asset_id.endswith("_CAP") and a.table:
            captions[key] = a
    for key, grid in grids.items():
        cap = captions.get(key)
        if not cap or "活性炭" not in cap.text or re.search("现有|原有|最低|上限|改造前",cap.text):
            continue
        header = grid[min(grid)]
        sub, _ = _one(header, _SUBJECT)
        fill, m = _one(header, _FILL)
        times, n = _one(header, _TIMES)
        fresh, y = _one(header, _FRESH)
        waste, w = _one(header, _WASTE)
        if not all((sub, fill, times, fresh)):
            continue
        extra = bool(n[1])
        if extra != ("新增" in header[fresh].text) or extra != ("新增" in cap.text):
            continue
        for row_no, row in grid.items():
            if sub not in row or row_no == min(grid):
                continue
            label = clean(row[sub].text)
            if label in {"合计","总计"}:
                if waste in row and re.fullmatch(_N,clean(row[waste].text)):
                    yield fact("waste_kg_y",mass(clean(row[waste].text),w[1].lower()),
                               [cap,header[waste],row[sub],row[waste]],"环评设计","合计")
                continue
            device = label.upper() if re.fullmatch(r"(?:TA|DA|FA|AC)\d+",label,re.I) else ""
            if not device and not label.endswith("治理设施"):
                continue
            if not all(c in row and re.fullmatch(_N,clean(row[c].text)) for c in (fill,times,fresh)):
                continue
            scope = label + ("（新增）" if extra else "")
            anchors = [cap,header[sub],row[sub],header[times],header[fresh]]
            for field, col, unit, meaning in (
                ("fill_kg",fill,m[1],"整套装填量"),
                ("times_per_year",times,None,"年新增频次" if extra else "年频次"),
                ("annual_kg",fresh,y[1],"年新增用量" if extra else "年用量"),
                ("waste_kg_y",waste,w[1] if w else None,"表列年产生量"),
            ):
                if col not in row or not re.fullmatch(_N,clean(row[col].text)):
                    continue
                literal = clean(row[col].text)
                value = mass(literal,unit.lower()) if unit else Decimal(literal)
                yield fact(field, value, [*anchors,header[col],row[col]], "环评设计",
                           scope + " · " + meaning, device)


# Each term carries its own label. A missing unit on the added mass needs
# independent confirmation in an adjacent same-page, same-subject statement.
_EQUATION = re.compile(
    rf"废活性炭(?:年)?产生量=(?P<m>{_N})(?P<u>{_U})\(活性炭(?:装填|填装)量\)"
    rf"[×*](?P<n>\d{{1,4}})\(活性炭(?:年)?更换次数\)\+(?P<r>{_N})(?P<ru>{_U})?(?:/(?:a|年))?"
    rf"\((?P<label>废气处理量|有机物吸附量|活性炭吸附量)\)=(?P<z>{_N})(?P<zu>{_U})/(?:a|年)(?=[。;,]|$)", re.I
)


def labelled_equations(idx):
    """Recompute only what a printed balance claims, without guessing an outlet."""
    by_page = defaultdict(list)
    for a in idx.assets:
        if a.kind == "TXT":
            by_page[a.page].append(a)
    for lines in by_page.values():
        text = "".join(clean(a.text) for a in lines)
        hits = list(_EQUATION.finditer(text))
        if len(hits) != 1:
            continue
        e = hits[0]
        start = max(text.rfind("。",0,e.start())+1, e.start()-140)
        if re.search("举例|示例|假设|现有|原有|分期|新增|全厂|改造前",text[start:e.start()]):
            continue
        end = e.end()
        unit = e["ru"]
        if not unit:
            refs = list(re.finditer(
                rf"(?<![\d.])({_N})({_U})/(?:a|年)\({e['label']}\)",text[end:end+340],re.I))
            if len(refs)!=1 or Decimal(refs[0][1]) != Decimal(e["r"]):
                continue
            if re.search(r"废活性炭产生量=|(?:TA|DA)\d+|新增|原有|全厂",text[end:end+refs[0].start()]):
                continue
            unit = refs[0][2]
            end += refs[0].end()
        pos = 0
        refs = []
        for a in lines:
            following = pos+len(clean(a.text))
            if pos<end and following>e.start():
                refs.append(a)
            pos=following
        for field,value,scope in (
            ("fill_kg",mass(e["m"],e["u"].lower()),"单次装填量"),
            ("times_per_year",Decimal(e["n"]),"年更换次数"),
            ("removal_kg_y",mass(e["r"],unit.lower()),e["label"]),
            ("waste_kg_y",mass(e["z"],e["zu"].lower()),"年产生量"),
        ):
            yield fact(field,value,refs,"环评设计","活性炭处理工序 · "+scope,
                       balance=refs[0].asset_id+"@labelled")


_DEVICE = re.compile(
    rf"本(?:项目|工程)(?:所用|采用|选用|设置)?(?:[一二三四12]级)?活性炭吸附(?:装置|设施|系统)"
    rf"的?(?:总|一次)?(?:装填|填装|填充)量(?:为|约为|:)?({_N})({_U})(?=[,。;])",re.I
)
_SCHEDULE = re.compile(
    rf"本(?:项目|工程)(?:拟|计划)?每([12346])个月更换(?:一|1)次活性炭[,;]"
    rf"(?:全年|每年|年|共)?(?:需要|需用|需|使用|消耗)活性炭(?:约|为)?({_N})({_U})/(?:a|年)(?=[,。;]|$)",re.I
)


def calendar_plan(idx):
    """Require one explicit project system and a nearby adopted plan, never a generic cycle limit."""
    lines = [a for a in idx.assets if a.kind == "TXT" and "_OCR_" not in a.asset_id]
    fills = [(i,m) for i,a in enumerate(lines) for m in _DEVICE.finditer(clean(a.text))]
    if len(fills)!=1:
        return
    i,m = fills[0]
    page = lines[i].page
    refs = [lines[i]]
    text = clean(lines[i].text)[m.end():]
    for a in lines[i+1:i+9]:
        if a.page not in (page,page+1) or len(text)>320:
            return
        line = clean(a.text)
        if re.fullmatch(r"-?\d{1,4}-?",line) or (
            a.page != page and line.endswith(("环境影响报告表","环境影响报告书"))
            and any(prev.page==page and clean(prev.text)==line for prev in lines[:i])
        ):
            continue
        if text[-1:].isdigit() and line[:1].isdigit():
            return
        text+=line
        refs.append(a)
        n=_SCHEDULE.search(text)
        if not n:
            continue
        if re.search(r"装填量|填装量|现有|原有|新增|全厂|每箱|分批|分期|单级|单套|部分|(?:TA|DA|AC|FA)\d+|举例|假设|(?:工序|生产线)废气",text[:n.start()]):
            return
        balance=lines[i].asset_id+"@calendar"
        for field,amount,source,scope in (
            ("fill_kg",mass(m[1],m[2].lower()),[lines[i]],"装填量"),
            ("times_per_year",12//int(n[1]),refs,"全年折算频次"),
            ("annual_kg",mass(n[2],n[3].lower()),refs,"年用量"),
        ):
            yield fact(field,amount,source,"环评设计","活性炭吸附设施（本段） · "+scope,
                       balance=balance,derived=field=="times_per_year")
        return
