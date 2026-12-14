"""Bind official letters and standalone opinions to the project in their heading."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re
from ecoaudit.intake_facts import clean


_KIND = r"(?:环境影响(?:报告[书表]|登记表|评价文件))"
_DECISION = re.compile(
    r"关于(?:对)?[《〈]?(?P<project>[^。:;《》〈〉|!?]{4,120}?项目)"
    + _KIND
    + r"(?:\(报批稿\))?[》〉]?(?:的)?(?:审查意见|审批意见|批复|审批决定)(?:的函)?"
)
_TITLE = re.compile(
    r"(?:《)?(?P<project>[^。:;《》|!?]{4,120}?项目)(?:》)?"
    r"(?:\((?P<phase>先行|部分|阶段性|分期|第?[一二三四五六七八九十\d]+(?:期|阶段))\))?"
    r"(?P<kind>(?:[竣峻]工)?(?:环境保护|环保)?(?:设施)?验收(?:意见|(?:监测|调查)?报告[表书]?)|"
    + _KIND
    + r")$"
)
_NUMBER = re.compile(r"([\u4e00-\u9fff]{1,14})(?:〔|\[|【|\()(20\d\d)(?:〕|\]|】|\))(?:第)?(\d{1,7})号")


def official_cover(cover, org):
    """Recognise only a leading heading. A quotation in the body is never an approval."""
    text, ids = "", []
    for a in cover[:10]:
        part = clean(a.text)
        if not text and re.fullmatch(r"(?:\d{1,3}(?:/\d{1,3})?|附件\d*|第[一二三]部分)", part):
            continue
        text += part
        ids.append(a.asset_id)
        if len(text) > 340:
            break
        match = _DECISION.search(text)
        if match:
            pre = text[: match.start()]
            suffix = text[match.end() :]
            if suffix and not re.fullmatch(org + r":", suffix):
                continue
            if pre and (
                re.search(r"。|;|:|依据|参见|收到|原环评|附件|根据|引自|摘自|引用|拟对|公示", pre)
                or not (pre.endswith(("局", "文件", "号", "厅", "委员会")))
            ):
                continue
            title = match["project"]
            if re.match(r"受理|拟对|撤销|取消|变更|重新审核|不予|公示|转发|印发|要求|申请", title):
                continue
            letter = next((m for b in cover[:6] if (m := _NUMBER.fullmatch(clean(b.text)))), None)
            addressed = {m[1] for b in cover[:12] if (m := re.fullmatch(r"(" + org + r"):", clean(b.text)))}
            if suffix:
                addressed.add(suffix[:-1])
            return dict(
                project=title,
                stage="eia",
                kind="环评批复",
                phase="",
                ids=list(ids),
                recipients=sorted(addressed),
                number=letter[0] if letter else "",
            )
        if text.startswith(
            (
                "本项目",
                "项目名称",
                "关于",
                "参见",
                "摘自",
                "附表",
                "建设单位",
                "根据",
                "依据",
                "引用",
                "原环评",
                "详见",
                "按照",
                "建设项目环境影响",
            )
        ):
            continue
        if m := _TITLE.fullmatch(text):
            stage = "acceptance" if "验收" in m["kind"] else "eia"
            role = (
                "环评报告" if stage == "eia" else "验收意见" if m["kind"].endswith("意见") else "验收报告"
            )
            return dict(project=m["project"], stage=stage, kind=role, phase=m["phase"] or "", ids=list(ids))


def corroborated_owner(idx, org):
    """Look only for an explicit declaration of the owner, not a contractor or citation."""
    owners = {}
    declare = re.compile(r"^(" + org + r")\((?:以下)?简称[“\"']?建设单位[”\"']?\)")
    for a in idx.assets:
        if a.page > 50 or a.kind != "TXT" or "_OCR_" in a.asset_id:
            continue
        if m := declare.match(clean(a.text)):
            owners.setdefault(m[1], []).append(a.asset_id)
    if len(owners) == 1:
        owner, ids = next(iter(owners.items()))
        return owner, ids[:1]
    return "", []


def owner_from_declarations(idx, org, title):
    """Recover a missing scan only if both printed project text and early declarations agree."""
    if not title or not title.endswith("项目"):
        return "", []
    lines = [a for a in idx.assets if a.kind == "TXT" and "_OCR_" not in a.asset_id]
    header = re.compile(
        r"^(" + org + r")\(以下简称[“\"']建设单位[”\"']\)(?:拟|计划)?(?:投资|建设|改建|扩建)"
    )
    body = {}
    for i, a in enumerate(lines):
        if not (m := header.match(clean(a.text))):
            continue
        block = [b for b in lines[i : i + 4] if b.page == a.page]
        if re.search(
            r"(?:建设|扩建|改建)[“\"']" + re.escape(clean(title)) + r"[”\"']",
            "".join(clean(b.text) for b in block),
        ):
            body[m[1]] = [b.asset_id for b in block]
    if len(body) != 1:
        return "", []
    owner, proof = next(iter(body.items()))
    cover = [a for a in idx.assets if a.kind == "TXT" and a.page <= 20]
    unit = next((a for a in cover if "我单位" + owner + "(统一社会信用代码" in clean(a.text)), None)
    confirm = next(
        (
            a
            for a in cover
            if re.search(
                r"我单位(?:受"
                + re.escape(owner)
                + r"(?:\(建设单位\))?的委托|\("
                + re.escape(owner)
                + r"\)委托)",
                clean(a.text),
            )
        ),
        None,
    )
    if unit and confirm and unit.page != confirm.page:
        return owner, [*proof, unit.asset_id, confirm.asset_id]
    return "", []


def opinion_owner(cover, org):
    # Require the unit that actually organised the acceptance and a separate site line.
    lines = [clean(a.text) for a in cover[:40]]
    intro = re.compile(r"^(20\d{2})年\d{1,2}月\d{1,2}日,(" + org + r")(?:根据|依据|按照|组织)")
    for i, line in enumerate(lines[:8]):
        m = intro.match(line)
        if not m:
            continue
        for j, other in enumerate(lines):
            if other.startswith((m[2] + "选址", m[2] + "位于", m[2] + "厂址", m[2] + "建设的")):
                return m[2], int(m[1]), [cover[i].asset_id, cover[j].asset_id]
    return "", None, []


_VOLUME = r"([1-9]\d{0,7}(?:\.\d{1,5})?|0\.\d{1,5})(mL|ml|毫升|L|l|公升|升|m3|立方米)"
_NAME = r"[\u4e00-\u9fffA-Za-z0-9]{2,24}(?:机|槽|罐|釜|缸|箱|桶|柜|器|装置)"
_L = {
    "L": 1,
    "l": 1,
    "公升": 1,
    "升": 1,
    "毫升": Decimal("0.001"),
    "mL": Decimal("0.001"),
    "ml": Decimal("0.001"),
    "m3": 1000,
    "立方米": 1000,
}


def _litres(value):
    m = re.fullmatch(_VOLUME, clean(value))
    if m and Decimal(m[1]) > 0:
        return Decimal(m[1]) * _L[m[2]]


def _reference(doc, anchors, value, unit, scope, role):
    return doc, dict(
        page=anchors[-1].page,
        ids=list(dict.fromkeys(a.asset_id for a in anchors)),
        value=value,
        unit=unit,
        scope=scope,
        role=role,
        facility="",
    )


def _cells(idx):
    tables = defaultdict(lambda: defaultdict(dict))
    for a in idx.assets:
        if a.kind == "CELL" and a.table and a.col and a.row and "_OCR_" not in a.asset_id:
            tables[a.page, a.table][a.row][a.col] = a
    return tables.values()


def _column(row, pattern):
    matches = [c for c, a in row.items() if re.fullmatch(pattern, clean(a.text))]
    return matches[0] if len(matches) == 1 else None


def _machines(idx, acceptance):
    """Require one named unit in each equipment schedule, with explicit headers."""
    by_name = defaultdict(list)
    for rows in _cells(idx):
        top = min(rows)
        head = rows[top]
        nc = _column(head, "(?:主要)?(?:设备)?名称")
        if not nc:
            continue
        if acceptance:
            sub = rows.get(top + 1, {})
            plan = _column(head, "环评(?:/批复)?|环评设计|设计")
            built = _column(head, "实际建设|实际建成|实建|本次验收")
            if not plan or not built or abs(plan - built) < 2:
                continue
            if not all(
                c in sub
                and c + 1 in sub
                and clean(sub[c].text) in ("型号", "规格", "规格型号", "型号规格")
                and re.fullmatch(r"数量(?:\(?台\)?|/台)?", clean(sub[c + 1].text))
                for c in (plan, built)
            ):
                continue
            spec, qty = built, built + 1
            headers = [
                head[nc],
                head[plan],
                sub[plan],
                sub[plan + 1],
                head[built],
                sub[built],
                sub[built + 1],
            ]
        else:
            spec = _column(head, "规格型号|型号规格|型号|规格|设备规格")
            qty = _column(head, r"数量(?:\(台\)|/台)?|台数")
            if not spec or not qty:
                continue
            headers = [head[nc], head[spec], head[qty]]
        for n, row in sorted(rows.items()):
            if n <= top + int(acceptance) or nc not in row:
                continue
            original = clean(row[nc].text)
            prefix = re.match(_VOLUME, original)
            name = original[prefix.end() :] if prefix else original
            if not re.fullmatch(_NAME, name):
                continue
            by_name[name].append(None)  # unrelated or ambiguous rows must still block a join
            required = [plan, plan + 1, spec, qty] if acceptance else [spec, qty]
            if not all(c in row for c in required) or not re.fullmatch("1台?", clean(row[qty].text)):
                continue
            if acceptance and not re.fullmatch("1台?", clean(row[plan + 1].text)):
                continue
            if any(
                re.search("备用|取消|暂未|未建|拟建|原项目|分期|待建|合并|停用", clean(cell.text))
                for cell in row.values()
            ):
                continue
            value = clean(row[spec].text)
            amount = _litres(value)
            quote = _litres(row[plan].text) if acceptance else None
            if not amount or (acceptance and not quote) or (prefix and _litres(prefix[0]) != amount):
                continue
            by_name[name][-1] = (
                amount,
                quote,
                value,
                [row[nc], row[spec], *headers, *(row[c] for c in required)],
            )
    return {k: v[0] for k, v in by_name.items() if len(v) == 1 and v[0]}


def _corroborate(docs, load, name, before, after):
    """A supporting letter must name the same device and explicitly support the figures."""
    out = []
    for doc in docs:
        idx = load(doc["code"])
        rows = [a for a in idx.assets if a.kind in ("TXT", "OCR")]
        if doc["kind"] == "环评批复":
            found = []
            for a in rows:
                for m in re.finditer(
                    r"(?<![\d.])" + _VOLUME + re.escape(name) + r"(?=[、,。;]|$)", clean(a.text)
                ):
                    found.append((a, m[1] + m[2]))
            if len(found) == 1 and _litres(found[0][1]) == before:
                out.append(_reference(doc, [found[0][0]], float(before), "L", name, "批复列明规格"))
        elif doc["kind"] == "验收意见":
            pattern = re.compile(
                r"原环评中"
                + re.escape(name)
                + r"(?:设备)?(?:参数|规格)为"
                + _VOLUME
                + r";实际建设时,设置的"
                + re.escape(name)
                + r"(?:设备)?(?:参数|规格)为"
                + _VOLUME
                + r"。"
            )
            for i, a in enumerate(rows):
                pair = [a]
                if i + 1 < len(rows) and rows[i + 1].page == a.page and rows[i + 1].kind == a.kind:
                    pair.append(rows[i + 1])
                if m := pattern.search("".join(clean(x.text) for x in pair)):
                    if _litres(m[1] + m[2]) == before and _litres(m[3] + m[4]) == after:
                        out.append(_reference(doc, pair, float(after), "L", name, "验收意见列明规格"))
                    break
    return out


def volume_changes(plan, report, left, right, others, load):
    if plan["phase"] != report["phase"]:
        return
    old = _machines(left, False)
    actual = _machines(right, True)
    for name, (before, _, design, aa) in old.items():
        if name not in actual:
            continue
        after, quoted, value, bb = actual[name]
        if quoted != before or after == before:
            continue
        anchors = [
            _reference(plan, aa, float(before), "L", name, "环评设备规格"),
            _reference(report, bb, float(after), "L", name, "验收记载建成规格"),
        ]
        anchors.extend(_corroborate(others, load, name, before, after))
        linked = "、".join(d["kind"] + f"第{e['page']}页" for d, e in anchors[2:])
        text = (
            f"{name}的规格有变化。环评第{aa[0].page}页列 {design}，验收第{bb[0].page}页"
            f"在环评列记载 {clean(bb[-4].text)}，实际建设列为 {value}。"
            + (f"另见{linked}。" if linked else "")
            + "请设备负责人核对铭牌、单批投料与废气收集能力。设备容积变化不能直接推断产能或排放增幅。"
        )
        yield text, anchors, dict(
            kind="equipment_volume",
            volume_replay=dict(raw=[design, clean(bb[-4].text), value], litres=[str(before), str(after)]),
        )


_PRODUCT = re.compile(
    r"年产(\d{1,8}(?:\.\d{1,5})?)(万?(?:只|件|吨|套|台|个|双|米))([\u4e00-\u9fff]{2,24}?)(?=[、,;。]|(?:技改|新建|改建|扩建)?项目|$)"
)


def production_changes(plan, report, left, right):
    """Match an explicit EIA title to both cells in one as-built annual capacity row."""
    if not (m := _PRODUCT.search(plan["project"])):
        return
    design, unit, name = m.groups()
    if not Decimal(design):
        return
    first = [
        a
        for a in left.assets
        if a.asset_id in plan["identity_ids"]
        and a.page == 1
        and a.kind == "TXT"
        and "_OCR_" not in a.asset_id
    ]
    if m[0] not in "".join(clean(a.text) for a in first):
        return
    hits = []
    for rows in _cells(right):
        for row in rows.values():
            lc = _column(row, "设计生产能力|设计产能")
            rc = _column(row, "实际生产能力|实际产能")
            if not lc or not rc:
                continue
            columns = sorted(row)
            if max(lc, rc) == columns[-1]:
                continue
            fields = [row[columns[columns.index(c) + 1]] for c in (lc, rc)]
            a, b = (_PRODUCT.match(clean(c.text)) for c in fields)
            if a and b and a.groups()[1:] == b.groups()[1:] == (unit, name):
                hits.append((a[1], b[1], [row[lc], fields[0], row[rc], fields[1]]))
    if len(hits) != 1:
        return
    quoted, built, anchors = hits[0]
    if Decimal(quoted) != Decimal(design) or Decimal(built) == Decimal(design):
        return
    phase = report.get("phase", "")
    refs = [
        _reference(plan, first, float(design), unit + "/年", name, "环评项目名称所列规模"),
        _reference(report, anchors, float(built), unit + "/年", name, "验收表列实际生产能力"),
    ]
    text = (
        f"{name}在环评第1页项目名称中为年产 {design} {unit}，"
        f"{phase}验收第{anchors[0].page}页表列设计能力 {quoted} {unit}/年，实际生产能力 {built} {unit}/年。"
        "请对照分期投产清单核实本次验收范围。表列能力不代表全年实际产量。"
    )
    yield text, refs, dict(
        kind="production_scope",
        capacity_replay=dict(design=design, quoted=quoted, built=built, unit=unit + "/年"),
    )


def letter_matches(letters, reports, load):
    """Locate an exact approval citation; no implied completeness or substitution for an EIA."""
    if len(letters) != 1:
        return
    letter = letters[0]
    idx = load(letter["code"])
    candidates = [
        (a, m)
        for a in idx.assets
        if a.page == 1 and a.kind == "TXT" and (m := _NUMBER.fullmatch(clean(a.text)))
    ]
    if len(candidates) != 1:
        return
    anchor, m = candidates[0]
    citation = re.compile(re.escape(m[1]) + r"[\[〔【(]" + m[2] + r"[\]〕】)](?:第)?" + m[3] + "号")
    for report in reports:
        if report.get("year") and int(m[2]) > report["year"]:
            continue
        for a in load(report["code"]).assets:
            if a.kind not in ("TXT", "ROW", "OCR") or not citation.search(clean(a.text)):
                continue
            text = (
                f"批复第1页的文号 {m[0]} 也见于{report['kind']}第{a.page}页。"
                "文号核对一致，仍需核实本次建设范围与批复要求。"
            )
            refs = [
                _reference(doc, [ref], m[0], "文号", "审批文号", role)
                for doc, ref, role in ((letter, anchor, "批复原文"), (report, a, "验收引用"))
            ]
            yield text, refs, dict(kind="approval_reference")
            break


# A route is a statement about the first treatment unit, not ultimate discharge.
_STREAM = r"[\u4e00-\u9fffA-Za-z0-9]{1,12}?(?:废水|污水)"
_ROUTE = re.compile(
    r"(?:^|[。,;:])(?P<streams>" + _STREAM + r"(?:[、和及]" + _STREAM + r"){0,8})"
    r"(?:通过管道|经管道|经管线)?(?:进入|送入|排至|接入|引入)"
    r"(?P<target>[\u4e00-\u9fffA-Za-z0-9/]{1,22}?(?:池|处理站|处理系统|处理设施))"
    r"(?=[(,。;]|预处理|处理|$)"
)
_NEW_ROUTE = re.compile(r"^(?:本?项目)?废水(?:污染)?(?:防治|处理|治理)措施(?:调整|变更|改)为")


def _routes(index, source):
    found = defaultdict(dict)
    for rows in _cells(index):
        head = rows[min(rows)]
        quoted = _column(head, r"环评(?:建设内容|设计|要求|内容)")
        built = _column(head, r"(?:实际|本次)(?:建设内容|建成情况|建设情况)")
        if source == "quote" and not (quoted and built):
            continue
        for row in rows.values():
            for c, cell in row.items():
                text = clean(cell.text)
                if source == "quote" and c != quoted:
                    continue
                if source == "actual":
                    change = _NEW_ROUTE.match(text)
                    if not change:
                        continue
                    text = text[change.end() :]
                if re.search(
                    r"拟|计划|建议|可能|现有工程|原项目|原有工程|若|假设|尚未|并非|未按|不得|不再|暂未",
                    text,
                ):
                    continue
                for m in _ROUTE.finditer(text):
                    for stream in re.split("[、和及]", m["streams"]):
                        if not re.fullmatch(_STREAM, stream):
                            continue
                        proof = [head[quoted], cell] if source == "quote" else [cell]
                        found[stream].setdefault(m["target"], proof)
    return {stream: next(iter(values.items())) for stream, values in found.items() if len(values) == 1}


def wastewater_changes(plan, report, left, right):
    """Match the same stream across the EIA, quoted EIA column and an explicit change."""
    if plan["phase"] != report["phase"]:
        return
    changed = _routes(right, "actual")
    if not changed:
        return
    design, quoted = _routes(left, "design"), _routes(right, "quote")
    for stream, (new, actual) in changed.items():
        if stream not in design or stream not in quoted:
            continue
        old, source = design[stream]
        repeated, earlier = quoted[stream]
        if old != repeated or old == new:
            continue
        refs = [
            _reference(plan, source, old, "去向", stream, "环评设计去向"),
            _reference(report, earlier, old, "去向", stream, "验收引用环评"),
            _reference(report, actual, new, "去向", stream, "验收记载变更"),
        ]
        text = (
            f"{stream}的处理去向有调整。环评第{source[-1].page}页及验收第{earlier[-1].page}页的环评列均写明进入{old}，"
            f"验收第{actual[-1].page}页记载改为进入{new}。请对照竣工管线图、分流记录和接收设施负荷核实。"
            "仅凭去向变化无法判断排放是否增加。"
        )
        yield text, refs, dict(kind="wastewater_route")


# Only a dated, explicitly actual mass may enter this comparison. Annual rates
# and estimates in adjacent columns have a different meaning and dimension.
_PERIOD = re.compile(
    r"(?P<year>(?:19|20)\d{2})年(?P<start>0?[1-9]|1[0-2])"
    r"(?:月?[-—~至](?P<end>0?[1-9]|1[0-2]))?月"
    r"实际产生量\((?P<unit>kg|千克|公斤|t|吨)\)"
)


def period_discrepancies(doc, idx):
    from ecoaudit.parser.waste_period import interval_note, stated_period
    for page, table in sorted({(a.page,a.table) for a in idx.assets if a.table and "注" in a.text and "*" in a.text}):
        note=interval_note(idx,page,table)
        if not note:
            continue
        conflict=stated_period(idx,note)
        if not conflict:
            continue
        anchors,before,after=conflict
        text=(f"表{table}的统计期有两种写法。第{anchors[0].page}页正文说是{before}，"
              f"第{page}页表下注明{after}。请核对分月产生、转移和库存记录，确认统计期后再对账。")
        refs=[_reference(doc,anchors,before,"年月",table,"正文统计期"),_reference(doc,[note],after,"年月",table,"表注统计期")]
        yield text,refs,dict(kind="period_discrepancy")


def period_repeats(doc, idx):
    """Check repeated waste lines in one acceptance report, never sum between scopes."""
    captions = {
        (a.page, a.table): a
        for a in idx.assets
        if a.kind == "TBL"
        and a.table
        and "_OCR_" not in a.asset_id
        and (a.asset_id.endswith("_CAP") or clean(a.text).startswith("表" + str(a.table)))
    }
    groups = defaultdict(list)
    annual_rows = []
    for rows in _cells(idx):
        header = rows[min(rows)]
        name = _column(header, "固废名称|固体废物名称|危险废物名称|废物名称")
        process = _column(header, "产生工序|产废工序|产生环节")
        amount = _column(header, _PERIOD)
        if not (name and process and amount):
            continue
        h = header[amount]
        period = _PERIOD.fullmatch(clean(h.text))
        start, end = int(period["start"]), int(period["end"] or period["start"])
        if end < start:
            continue
        label = f"{period['year']}年{start}" + (f"-{end}" if end != start else "") + "月"
        unit = period["unit"]
        caption = captions.get((h.page, h.table))
        match = re.search(r"本项目|本工程|全厂|全公司", clean(caption.text)) if caption else None
        scope = match[0] if match else "范围待核"
        annual_col = (
            _column(header, _ANNUAL)
            if match and len(re.findall(r"本项目|本工程|全厂|全公司", clean(caption.text))) == 1
            else None
        )
        for number, row in rows.items():
            if number == min(rows) or name not in row or process not in row:
                continue
            material, step = clean(row[name].text), clean(row[process].text)
            if not all(
                re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9、()/-]{2,40}", t)
                and not re.search("合计|小计|总计|不详", t)
                and re.search(r"[\u4e00-\u9fff]", t)
                for t in [material, step]
            ):
                continue
            key = label, material, step
            # A duplicate even with a blank value makes attribution ambiguous.
            groups[key].append(None)
            if amount not in row:
                continue
            raw = clean(row[amount].text)
            if not re.fullmatch(r"\d{1,10}(?:\.\d{1,8})?", raw):
                continue
            kg = Decimal(raw) * (1000 if unit in ("t", "吨") else 1)
            proof = ([caption] if caption else []) + [
                h,
                row[name],
                row[process],
                row[amount],
                header[name],
                header[process],
            ]
            ref = _reference(
                doc, proof, raw, unit, scope + "·" + label + "·" + step + "·" + material, "期间实际产生量"
            )
            groups[key][-1] = (h.table, h.page, scope, raw, unit, kg, ref)
            if (
                annual_col in row
                and re.fullmatch(r"\d{1,10}(?:\.\d{1,8})?", clean(row[annual_col].text))
                and sum(1 for x in rows.values() if name in x and clean(x[name].text) == material) == 1
            ):
                annual_rows.append(
                    (
                        caption,
                        label,
                        scope,
                        material,
                        step,
                        raw,
                        unit,
                        header[annual_col],
                        row[annual_col],
                        proof,
                    )
                )
    for (label, material, step), examples in groups.items():
        if len(examples) != 2 or not all(examples):
            continue
        a, b = examples
        if a[0] == b[0]:
            continue
        same = a[5] == b[5]

        def printed(item):
            table, page, scope, raw, unit, kg, _ = item
            return f"第{page}页表{table}（{scope}）为 {raw} {unit}" + (
                f"（{kg.normalize():f} kg）" if unit in ("t", "吨") else ""
            )

        text = (
            f"{label}，{step}的{material}实际产生量，{printed(a)}，{printed(b)}。"
            + ("换算后的填报量相同。" if same else "换算后的填报量不同。")
            + "两表不能直接相加，请按各自范围核对同期产废台账，勿与全年预测量混用。"
        )
        yield text, [a[-1], b[-1]], dict(
            kind="period_repeat",
            period_replay=dict(
                period=label, material=material, process=step, kg=[str(a[5]), str(b[5])], same=same
            ),
        )

    yield from _annual_notes(doc, idx, captions, annual_rows)


_ANNUAL = re.compile(r"(?:预计|折算)?达产(?:时|后)?年产生量\((t|吨|kg|千克|公斤)/(a|年)\)")
_MASS_NAME = {"t": "吨", "吨": "吨", "千克": "千克", "公斤": "千克", "kg": "千克"}


def _annual_notes(doc, idx, captions, rows):
    """Compare two explicit annual statements. Never extrapolate from a partial period."""
    if not rows:
        return
    # Match only a note following this caption, up to the next table. A table
    # may continue on the adjacent page before the printed note begins.
    notes = defaultdict(list)
    current = block = None
    caption_ids = {a.asset_id for a in captions.values()}
    for a in idx.assets:
        if a.asset_id in caption_ids:
            current, block = a, None
        elif current and a.kind == "TXT" and current.page <= a.page <= current.page + 1:
            if "_OCR_" in a.asset_id:
                block = None
                continue
            if re.match(r"^注[:：]", clean(a.text)):
                block = []
                notes[current.asset_id].append(block)
            if block is not None and len(block) < 10 and (not block or block[0].page == a.page):
                block.append(a)
    for caption, label, scope, material, step, actual, unit, head, annual, proof in rows:
        blocks = notes[caption.asset_id]
        if len(blocks) != 1:
            continue
        lines = blocks[0]
        text = "".join(clean(a.text) for a in lines)
        prefix = "注:" + re.escape(label) + r"(?:期间)?[,、]?" + re.escape(scope)
        if not re.match(prefix, text):
            continue
        # Require the line-item label AND an explicit repeat of material and
        # period quantity immediately followed by the annual estimate.
        month = re.escape(label.split("年", 1)[1])
        item = re.escape(material)
        pattern = (
            r"(?:^|[。;])(?:\d{1,2}[、.]?)?"
            + item
            + r":[^;。]{0,100}?"
            + r"(?<![年\d-])"
            + month
            + r"(?:期间)?(?:企业|"
            + re.escape(scope)
            + r")?(?:实际)?产生"
            + item
            + r"(\d+(?:\.\d+)?)(吨|t|千克|kg|公斤),折算达产(?:时|后)?年产生量为"
            + r"(\d+(?:\.\d+)?)(吨|t|千克|kg|公斤)(?=[;。]|$)"
        )
        matches = list(re.finditer(pattern, text))
        if len(matches) != 1:
            continue
        match = matches[0]
        printed = clean(annual.text)
        annual_unit = _ANNUAL.fullmatch(clean(head.text))[1]
        if (
            Decimal(match[1]) != Decimal(actual)
            or _MASS_NAME[unit] != _MASS_NAME[match[2]]
            or _MASS_NAME[annual_unit] != _MASS_NAME[match[4]]
            or Decimal(match[3]) == Decimal(printed)
            or re.search(
                r"原环评|假设|拟|不含|本项目|全厂|全公司|本工程|\d{4}年", match[0].replace(scope, "")
            )
        ):
            continue
        refs = []
        seen = 0
        for line in lines:
            refs.append(line)
            seen += len(clean(line.text))
            if seen >= match.end():
                break
        basis = f"{scope}·{label}·{step}·{material}·达产年产生量"
        evidence = [
            _reference(
                doc,
                [caption, head, annual, *proof[1:]],
                printed,
                annual_unit + "/年",
                basis,
                "表列达产年量",
            ),
            _reference(doc, refs, match[3], match[4] + "/年", basis, "注释折算达产年量"),
        ]
        message = (
            f"{scope}{material}的达产年产生量待核。第{annual.page}页表{annual.table}列 {printed} {annual_unit}/年，"
            f"第{refs[0].page}页注释写的是 {match[3]} {match[4]}/年。两处所引{label}实际产生量均为 {actual} {unit}。"
            "请核对达产折算依据和产废台账，确认应采用哪个年量。"
        )
        yield message, evidence, dict(kind="annual_note")
