"""Evidence-bound table recovery for a fresh upload. Original assets stay intact."""

from collections import defaultdict
from decimal import Decimal
import re
import unicodedata

from ecoaudit.carbon_compare import extract

UNITS = dict(
    fill_kg="kg",
    annual_kg="kg/年",
    removal_kg_y="kg/年",
    waste_kg_y="kg/年",
    trial_kg="kg",
    times_per_year="次/年",
    cycle_days="天",
    cycle_months="月",
    cycle_hours="小时",
)


def clean(s):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def fact(field, value, assets, role, scope, facility="", **extra):
    return dict(
        field=field,
        value=float(value),
        unit=UNITS[field],
        page=assets[-1].page,
        ids=list(dict.fromkeys(a.asset_id for a in assets)),
        scope=scope,
        role=role,
        facility=facility,
        **extra,
    )


def mass(s, unit):
    return Decimal(s) * (1000 if unit in ("吨", "t", "T") else 1)


def _split_edges(lines, role, grid=None):
    """Bind values to recovered column headers, never to a fixed position."""
    from ecoaudit.parser.table_recovery import metric, originals, recover
    from ecoaudit.parser.semantic_cells import _quantity

    view = recover(lines, grid)
    for (row, col), value in view.items():
        if row == 1 or col == 1:
            continue
        head = view[1, col]
        label = view[row, 1]
        field, qualifier = metric(head.text)
        if not field:
            continue
        amount = _quantity("cycles" if field == "times_per_year" else field, value.text, head.text)
        if amount is None:
            continue
        scope = label.text + (" · " + qualifier if qualifier else "")
        device = clean(label.text).upper()
        facility = device if re.fullmatch(r"(?:TA|DA)\d+", device) else ""
        anchors = [a for x in (head, label, value) for a in originals(x)]
        yield fact(
            field, amount, anchors, role, scope, facility, header=head.text, value_literal=value.text
        )


def _vertical(rows, role):
    device = tier = None
    for a in rows:
        text = clean(a.text)
        if re.search(r"(?:设备名称|设施编号|装置编号)", text):
            device, tier = a, None
        if "单级" in text:
            tier = a
        if not device or "活性炭" not in device.text:
            continue
        facility = re.search(r"(?:TA|DA)\d+", clean(device.text), re.I)
        fid = facility[0].upper() if facility else ""
        if m := re.fullmatch(
            r"(?:活性炭)?(一次|总|单级)?(?:填充|装填|填装|充填)量\((t|kg|吨)\)(\d+(?:\.\d+)?)", text
        ):
            single = m[1] == "单级" or (tier and tier.col == a.col and m[1] == "一次")
            scope = "整套" if m[1] == "总" else ("单级" if single else "一次装填")
            anchors = [device] + ([tier] if single and tier else []) + [a]
            yield fact("fill_kg", mass(m[3], m[2]), anchors, role, scope, fid)
        elif m := re.fullmatch(r"(?:活性炭)?更换频[率次]\(次/(?:年|a)\)(\d+(?:\.\d+)?)", text):
            yield fact("times_per_year", m[1], [device, a], role, "年频次", fid)
        elif m := re.fullmatch(r"(?:活性炭)?总使用量\((t|kg|吨)/(?:a|年)\)(\d+(?:\.\d+)?)", text):
            yield fact("annual_kg", mass(m[2], m[1]), [device, a], role, "年用量", fid)


def _matrix(rows, role):
    for i, cells in enumerate(rows):
        headers = {col: clean(a.text) for col, a in cells.items()}
        summary = "".join(headers.values())
        trial = "环评理论" in summary and "产生量" in summary
        sizing = "装填量" in summary and "废活性炭" in summary
        removal = "装置编号" in summary and "活性炭初装量" in summary and "活性炭处理" in summary
        if not (trial or sizing or removal):
            continue
        for row in rows[i + 1 :]:
            if trial and not any(re.fullmatch(r"废活性炭[①-⑳*]*", a.text.strip()) for a in row.values()):
                continue
            labels = [
                row[c]
                for c, h in headers.items()
                if c in row
                and re.fullmatch(r"(?:处理)?设施(?:名称|编号)?|装置编号|固(?:体废物|废)名称", h)
            ]
            if not labels:
                continue
            for c, h in headers.items():
                if c not in row:
                    continue
                a = row[c]
                number = re.fullmatch(r"(\d+(?:\.\d+)?)[①-⑳*]*", a.text.strip())
                if not number:
                    continue
                anchors = [cells[c], *labels, a]
                if sizing and re.search(r"更换频[率次]\(次/(年|a)\)", h):
                    yield fact("times_per_year", number[1], anchors, role, labels[0].text)
                    continue
                unit = re.search(r"(?:量|\()(kg|t|吨)(?:/年|/a|\)|$)", h)
                if not unit:
                    continue
                value = mass(number[1], unit[1])
                if removal and re.fullmatch(
                    r"活性炭处理(?:VOCs|有机废气)量\((?:t|kg|吨)/(?:a|年)\)", h, re.I
                ):
                    yield fact("removal_kg_y", value, anchors, role, "年吸附量", labels[0].text)
                elif trial:
                    if "环评理论" in h and re.search("/年|/a", h):
                        yield fact("waste_kg_y", value, anchors, "环评转引", h)
                    elif "达产" in h:
                        field = "waste_kg_y" if re.search("/年|/a|年产生量", h) else "trial_kg"
                        yield fact(field, value, anchors, "预计达产", h)
                    elif "调试" in h or "实际产生" in h:
                        yield fact("trial_kg", value, anchors, "调试记录", h)
                elif "装填量" in h and "/" not in h:
                    yield fact("fill_kg", value, anchors, role, labels[0].text + " · " + h)
                elif "废活性炭产生量" in h and re.search("/年|/a", h):
                    yield fact("waste_kg_y", value, anchors, role, labels[0].text + " · 表列年产生量")


def tables(idx, role):
    groups = defaultdict(list)
    grids = defaultdict(lambda: defaultdict(dict))
    for a in idx.assets:
        if a.kind in ("TBL", "ROW"):
            groups[a.page, a.table, a.kind].append(a)
        elif a.kind == "CELL":
            grids[a.page, a.table][a.row][a.col] = a
    for (page, table, kind), rows in groups.items():
        if kind == "TBL":
            yield from _split_edges(rows, role, grids.get((page, table)))
        else:
            yield from _vertical(rows, role)
    for grid in grids.values():
        yield from _matrix([grid[i] for i in sorted(grid)], role)


def _narrative(idx, role):
    for a in idx.assets:
        if a.kind not in {"TXT", "OCR"} or "活性炭" not in a.text:
            continue
        text = clean(a.text)
        direct = re.fullmatch(
            r"((?:TA|DA)\d+)(?:装置)?活性炭(一次|单次|整套)?(?:装填|填充|充填|填装)量[:为]?(\d+(?:\.\d+)?)(kg|吨|t)(?:[,。]年更换\d+次)?[。]?",
            text,
        )
        if direct and role == "环评设计":
            yield fact(
                "fill_kg",
                mass(direct[3], direct[4]),
                [a],
                role,
                "整套" if direct[2] == "整套" else "一次装填",
                direct[1],
            )
        if "废活性炭" in text or "活性炭填装" in text:
            if re.search(r"(?:每|1个|一个)季度更换一次", text):
                yield fact(
                    "times_per_year",
                    4,
                    [a],
                    "转引设计" if "设计方案" in text else "折算频次",
                    "每季度更换一次，按全年折算",
                    derived=True,
                )
        for m in re.finditer(
            r"更换周期.{0,12}?(\d+)天[，,。]?(?:本环评|本次|实际)?(?:取|采用)(\d+)天", text
        ):
            yield fact("cycle_days", m[2], [a], role, "采用值")
        for m in re.finditer(r"一次(?:充填|填充|填装|装填)量约?为?(\d+(?:\.\d+)?)(吨|kg|t)(?!/)", text):
            if "TA" not in text:
                yield fact("fill_kg", mass(m[1], m[2]), [a], role, "一次装填")


def _placements(idx, role):
    """Design statements often put the mass after a verb across a line wrap."""
    from ecoaudit.intake_prose import _sentences

    if role != "环评设计":
        return
    placement = re.compile(
        r"(?:吸附(?:器|箱|罐|装置)|炭箱|炭床|过滤箱)(?:内|中)?(?:放置|放入|配置|装入|填入|填充|装填)"
        r"(?:的)?活性炭(?:约为|约|共计|为|:)?(\d{1,8}(?:\.\d{1,8})?)(kg|千克|公斤|吨|t)"
        r"(?=[,。;)]|$)", re.I
    )
    for sentence, spans in _sentences(idx):
        if re.search(r"现有|原有|改造前|旧|原设计|未|不|每台|每箱|单箱|单台|至少|至多|最大|上限", sentence):
            continue
        matches = list(placement.finditer(sentence))
        if len(matches) != 1:
            continue
        m = matches[0]
        refs = [a for a, start, end in spans if start < m.end() and end > m.start()]
        if refs and Decimal(m[1]) > 0:
            yield fact("fill_kg", mass(m[1], m[2].lower()), refs, role, "一次装填")


def observations(idx, stage):
    from ecoaudit.intake_prose import prose
    from ecoaudit.intake_wide import wide, context_role

    role = "环评设计" if stage == "eia" else "验收记载待核"
    items = [*tables(idx, role), *_narrative(idx, role), *prose(idx, stage), *wide(idx, stage),
             *_placements(idx, role)]
    if stage == "eia":
        from ecoaudit.intake_plans import replacement_plans, labelled_equations, calendar_plan

        items.extend(replacement_plans(idx))
        items.extend(labelled_equations(idx))
        items.extend(calendar_plan(idx))
    for row in extract(idx, stage == "acceptance", preserve_sources=True):
        if row["field"] not in UNITS:
            continue
        f = {
            key: row.get(key, "")
            for key in ("field", "unit", "value", "scope", "facility", "page", "ids", "derived")
        }
        f["role"] = role
        # Multiple readers can anchor the same annualized interval to the
        # same line. Keep the explanation of its calendar basis once.
        if (f["field"] == "times_per_year" and f["scope"] == "未注明" and f["derived"]
                and any(r["field"] == f["field"] and r["value"] == f["value"]
                        and r.get("derived") and r["facility"] == f["facility"]
                        and "折算" in r["scope"] and set(r["ids"]) <= set(f["ids"])
                        for r in items)):
            continue
        if f["scope"] in ("合计", "总计", "全厂"):
            f["facility"] = ""
        items.append(f)
    seen = set()
    for f in items:
        if not f["ids"] or not all(idx.exists(aid) for aid in f["ids"]):
            continue
        evidence = " | ".join(idx.get(aid).text for aid in f["ids"])
        text = clean(evidence)
        if stage == "acceptance" and "设计方案" in text and f["role"] not in ("环评转引", "预计达产"):
            f["role"] = "转引设计"
        if (
            f["field"] == "cycle_days"
            and re.search(r"周期.{0,10}天.*?取\d+天", text)
            and "采用" not in f["scope"]
        ):
            f["scope"] = "计算周期"
        if f["field"] == "waste_kg_y" and re.search(r"综上,?本项目废活性炭产生量为", text):
            if re.search(r"综上,?本项目废活性炭产生量为" + re.escape(str(f["value"] / 1000)) + "t", text):
                f["scope"], f["facility"] = "合计", ""
        if (
            f["field"] == "waste_kg_y"
            and not f["value"]
            and not re.search("废活性炭.{0,8}为0(?:t|kg|吨)", text)
        ):
            f["role"] = "零值列待核"
        if (
            f["field"] == "times_per_year"
            and f["facility"]
            and (len(set(re.findall(r"TA\d+", text))) > 1 or "至少" in text and "次" in text)
        ):
            # A footnote may list several devices before a single frequency.
            # Do not attach it to the last device by proximity.
            f["role"] = "多设施注释待核"
        if f["field"] == "cycle_days" and "月" in text and "天" not in text:
            month = re.search(r"每([一二三四六12346])个月更换", text)
            if not month:
                continue
            f.update(
                field="cycle_months",
                unit="月",
                scope="原文间隔",
                value=int(month[1].translate(str.maketrans("一二三四六", "12346"))),
            )
        if f["field"] == "cycle_hours" and re.search(r"不[应得宜]|上限|不超过|原则上", text):
            f["role"] = "规范上限"
        origin, extra = context_role(idx, f)
        if origin:
            f["role"] = origin
            f["ids"] = list(dict.fromkeys(f["ids"] + extra))
        key = tuple(f.get(k) for k in ("field", "value", "page", "scope", "facility", "role"))
        if key not in seen:
            seen.add(key)
            f["excerpt"] = evidence[:310]
            yield f


def attach_outlets(idx, rows):
    """Join only explicit TA-to-DA evidence or unique workshop + process descriptions."""
    mapping = defaultdict(dict)
    paragraphs = []
    by_page = defaultdict(list)
    for a in idx.assets:
        if a.kind == "CELL":
            t = clean(a.text)
            facilities = set(re.findall(r"TA\d+", t))
            outlets = set(re.findall(r"DA\d+", t))
            if len(facilities) == len(outlets) == 1 and "活性炭" in t and "排气筒" in t:
                mapping[next(iter(facilities))][next(iter(outlets))] = [a.asset_id]
        if a.kind == "TXT":
            by_page[a.page].append(a)
    for lines in by_page.values():
        for i, a in enumerate(lines):
            if not re.search(r"排气筒[（(]?DA\d+", clean(a.text)):
                continue
            refs = lines[max(i - 4, 0) : i + 1]
            s = clean("".join(x.text for x in refs))
            for m in re.finditer(r"(\d+#厂房)([^。]{0,140}活性炭[^。]{0,150}排气筒\(?)(DA\d+)", s):
                if len(set(re.findall(r"DA\d+|\d+#厂房", m[2]))) == 0:
                    paragraphs.append((m[1], m[2], m[3], [b.asset_id for b in refs]))
    for f in rows:
        hits = dict(mapping.get(f["facility"], {}))
        if not f["facility"] and paragraphs:
            label = clean(f["scope"].split(" · ")[0])
            terms = re.split(r"[、(),]", re.sub(r"^\d+#厂房", "", label))
            building = re.match(r"\d+#厂房", label)
            for name, s, outlet, ids in paragraphs:
                if (
                    (not building or name == building[0])
                    and len(terms) >= 2
                    and all(t in s for t in terms if t)
                ):
                    hits[outlet] = ids
        if len(hits) == 1:
            f["outlet"], f["outlet_ids"] = next(iter(hits.items()))
