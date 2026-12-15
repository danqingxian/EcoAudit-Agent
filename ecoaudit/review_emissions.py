"""A narrow national-reference screen. Never declare statutory compliance."""

from collections import defaultdict
from decimal import Decimal
from pathlib import Path
import re
import yaml

from ecoaudit.intake_facts import clean
from ecoaudit.review_basis import denominator_conflicts, describe_basis
from ecoaudit.parser.evidence_grid import grids, numeric, clean as cell_text

CATALOG = Path(__file__).resolve().parents[1] / "domains/eco_eia/emission_review.yaml"
CONTEXT = "原报告编制时与本次复核分开。地方标准、审批条件、许可限值及监测工况须另核。"
N = r"\d+(?:\.\d+)?"
RUBBER = re.compile(r"炼胶|密炼|开炼|硫化")
OUTLET = re.compile(r"DA\d{3,5}\b", re.I)


def evidence(idx, *assets):
    return dict(
        code=idx.project_code, page=assets[-1].page, ids=list(dict.fromkeys(a.asset_id for a in assets))
    )


def _measurement_groups(idx, rubber):
    """Identify a numeric column by the header and its adjacent units.
    Never reuse a merged cell across an unrecognised table or a page break.
    """
    groups = defaultdict(list)
    for a in idx.assets:
        if a.kind == "ROW":
            groups[a.page, a.table].append(a)
    for rows in groups.values():
        head = point = process = None
        for a in rows:
            t = clean(a.text)
            if "浓度" in t and ("限值" in t or "标准" in t) and "mg/m3" in t.lower():
                head, point, process = a, None, None
                continue
            if "ρ基" in t and "标准限值" in t:
                head, point, process = a, None, None
                continue
            if not head:
                continue
            h = clean(head.text)
            if match := re.search(r"DA\d{3,5}(?!\d)", a.text, re.I):
                point, process = (match[0].upper(), a), None
            if RUBBER.search(t) and "装置故障" not in t:
                process = a
            if "非甲烷总烃" not in t or re.search("厂界|厂区内|无组织|进口|去除率", t):
                continue
            suffix = a.text.split("非甲烷总烃", 1)[1].strip()
            values = []
            if "浓度折算后" in h and point and re.search("工序|排放口", h):
                match = re.fullmatch(
                    rf"({N})\s+({N})\s+({N})\s+({N})\s+({N})(?:\s+/)?\s+(?:达标|不达标|超标)", suffix
                )
                if match:
                    values = [match[3], match[4]]
                    limit = match[5]
            elif "ρ基" in h and "ρ实" in h:
                vals = re.findall(r"(" + N + r")mg/m3", clean(suffix), re.I)
                if len(vals) == 3 and process:
                    values = [vals[1]]
                    limit = vals[2]
            elif point and "基" in h and "t胶" in h and "标准限值" in h:
                values0 = suffix.split()
                if len(values0) in (4, 7) and all(re.fullmatch(N, v) for v in values0):
                    values = [values0[-2]]
                    limit = values0[-1]
            if not values:
                continue
            refs = [head] + ([point[1]] if point else []) + ([process] if process else []) + [a]
            yield (point[0] if point else process.text.split()[0], refs, values, limit, process)


def _outlet_columns(idx, cutoff, add):
    """Read a transposed outlet table. Spanning cells must cover the actual operands."""
    def covers(a, b, axis):
        return a.bbox[axis] <= b.bbox[axis] + 1 and a.bbox[axis + 2] >= b.bbox[axis + 2] - 1

    for grid in grids(idx):
        rows = grid.axes(False)
        header = []
        for n, row in sorted(rows.items()):
            if any(re.fullmatch(r"(监测|检测|采样)(点位|位置|断面|点)", cell_text(a.text)) for a in row.values()):
                header = list(row.values())
                continue
            labels = [a for a in row.values() if cell_text(a.text) in {"折算浓度", "折合浓度", "换算浓度"}]
            if not header or len(labels) != 1:
                continue
            label = labels[0]
            limits = list(rows.get(n + 1, {}).values())
            titles = [a for a in limits if a.col == label.col and
                      cell_text(a.text) in {"限值", "标准限值", "排放限值", "执行限值"}]
            if len(titles) != 1:
                continue
            # Both labels must fall inside one merged pollutant cell. Do not carry
            # a nearby mg/m³ unit into a rate, removal percentage or another pollutant.
            metrics = []
            for a in grid.cells:
                if a.col >= label.col or not covers(a, label, 1) or not covers(a, titles[0], 1):
                    continue
                match = re.fullmatch(r"([\u4e00-\u9fffA-Za-z0-9]{1,16})\((mg/(?:N\.?d\.?|N)?m3)\)(?:样品.*)?",
                                     cell_text(a.text))
                if match:
                    metrics.append((a, match[1], match[2].replace("3", "³")))
            if len(metrics) != 1:
                continue
            metric_cell, metric, unit = metrics[0]
            groups = defaultdict(list)
            for a in row.values():
                value = numeric(a.text)
                if a.col <= label.col or value is None or value < 0:
                    continue
                points = [b for b in header if covers(b, a, 0) and re.search(r"出口|排放口", cell_text(b.text))
                          and not re.search(r"进|入口|无组织|厂界", cell_text(b.text))]
                caps = [b for b in limits if covers(b, a, 0) and (numeric(b.text) or 0) > 0]
                if len(points) == len(caps) == 1:
                    groups[cell_text(points[0].text), caps[0].asset_id].append((value, a, points[0]))
            for (point, cap_id), observations in groups.items():
                cap = idx.get(cap_id)
                limit = numeric(cap.text)
                observations.sort(key=lambda r: r[0], reverse=True)
                peak = observations[0][0]
                margin = limit - peak
                near = peak >= cutoff * limit
                values = [str(v) for v, _, _ in observations]
                comp = dict(point=point, metric=metric, unit=unit, period_kind="验收表列折算浓度",
                            values=values, peak=str(peak), limit=str(limit), margin=str(margin), over=peak > limit)
                readings = [a for _, a, _ in observations]
                points = [b for _, _, b in observations]
                gap = f"高出 {abs(margin)}" if margin < 0 else f"相差 {margin}"
                add(
                    f"验收报告第{grid.page}页 {point} {metric}折算浓度最高 {peak} {unit}，"
                    f"与表列限值 {limit} {unit} 比较，{gap} {unit}。"
                    + ("请优先核实近期满负荷监测和折算底表。" if near else "")
                    + "仅按报告所列限值初筛，适用标准待核，不能据此判断当前排放。",
                    evidence(idx, readings[0], cap, metric_cell, label, titles[0], *points, *readings[1:]),
                    screen="reported_limit", priority=0 if near else 2, comparison=comp,
                )


def _remapping(idx):
    for a in idx.assets:
        if a.kind != "TXT":
            continue
        t = clean(a.text)
        if m := re.search(r"(DA\d+)(?:和|与|、)(DA\d+)合并(?:为|成)?(?:一|1)(?:根|个)", t):
            yield m[1], m[2], a


def _permit(idx):
    # A reported period total is comparable only to the same pollutant, unit,
    # outlet and year. No estimation from a short monitoring campaign.
    for a in idx.assets:
        if a.kind not in {"ROW", "TXT"}:
            continue
        t = clean(a.text)
        if m := re.fullmatch(
            r"(20\d\d)年(?:度)?(DA\d+)(非甲烷总烃|颗粒物|二氧化硫|氮氧化物)(许可排放量|实际排放量)[:为]?("
            + N
            + r")(kg|t|吨)(?:/年|/a)?[。]?",
            t,
        ):
            yield (m[1], m[2], m[3]), m[4], Decimal(m[5]) * (1 if m[6] == "kg" else 1000), a


# Use an industry declaration, not the presence of a standards table (which
# itself lists every resin type and all exceptions). A converter is not a
# resin producer merely because it buys resin.
PLASTICS = re.compile(
    r"行业类别[:为]?(?:C?292\d?|塑料制品业)|本项目(?:属于|为)(?:C?292\d?|塑料制品业)|(?:^|[、,;])C292\d(?!\d)"
)
PRODUCER = re.compile(
    r"行业类别[:为]?(?:C?2651|初级形态塑料及合成树脂制造)|本项目(?:属于|为)C?2651|(?:^|[、,;])C2651(?!\d)"
)
RESIN_SOURCE = re.compile(r"(?:树脂合成|聚合|缩聚)废气")
PLASTIC_SOURCE = re.compile(r"(?:注塑|挤塑|吸塑|吹塑|造粒|挤出)废气")
UNIT_EXCLUSION = "https://www.mee.gov.cn/ywgz/fgbz/bz/bzwb/dqhjbh/dqgdwrywrwpfbz/201505/W020240612354056402310.pdf#page=20"


def _unit_scope(rows, basis):
    """GB 31572 §5.6 and tables 4/5. Only enable kg/t for a bound resin-production line."""
    industry = {}
    for a in rows:
        t = clean(a.text)
        if re.search("原有工程|其他项目|历史项目|原项目", t):
            continue
        if PLASTICS.search(t):
            industry.setdefault("plastics", a)
        if PRODUCER.search(t):
            industry.setdefault("resin", a)
    t = clean(basis.text)
    if industry.keys() == {"plastics"} and PLASTIC_SOURCE.search(t) and not RESIN_SOURCE.search(t):
        return "excluded_plastics", list(industry.values())
    if industry.keys() == {"resin"} and RESIN_SOURCE.search(t) and not PLASTIC_SOURCE.search(t):
        if "有机硅树脂" in t:
            return "excluded_silicone", list(industry.values())
        if re.search(r"(?:聚丙烯|聚乙烯|聚苯乙烯|ABS)树脂", t, re.I):
            return "resin_production", list(industry.values())
    return "unconfirmed", list(industry.values())


def _resin_screen(idx, rows, standard, add, cutoff):
    """Use the report's declared table for a conditional check, not a jurisdiction decision."""
    routes = {}
    for a in rows:
        t = clean(a.text)
        unit = re.search(r"(注塑|挤塑|吸塑|吹塑|造粒|挤出|树脂合成|聚合|缩聚)废气", t)
        outlets = set(re.findall(r"DA\d{3,5}", t))
        tables = set(re.findall(r"31572[-—−]2015.{0,25}?表([45])", t))
        if (
            unit
            and len(outlets) == len(tables) == 1
            and "非甲烷总烃" in t
            and ("活性炭" in t or RESIN_SOURCE.search(t))
            and not re.search("无组织|厂界|原有|故障|事故|焚烧", t)
        ):
            routes.setdefault((unit[1], outlets.pop(), tables.pop()), a)
    if len(routes) != 1:
        return
    (process, point, table), basis = next(iter(routes.items()))
    alt = "regular" if table == "4" else "special"
    for a in rows:
        t = clean(a.text)
        other = re.search(r"本项目([^，。；]{1,7})废气(?:拟|采用|使用|由|经)", t)
        if (
            other
            and "活性炭" in t
            and "活性炭" in basis.text
            and process not in other[1]
            and other[1] in {"喷涂", "喷漆", "烘干", "涂装", "印刷", "调漆", "涂布", "粘合"}
        ):
            add(
                f"第{a.page}页写{other[1]}废气由活性炭处理，第{basis.page}页措施表则将{point}列为{process}废气。请确认是否有两种工序、共用设施或引用错误，核实前不把两处数据合并。",
                evidence(idx, a),
                evidence(idx, basis),
                screen="route",
                priority=0,
            )

    def numeric(v, unit, limit, proof, metric, extra=""):
        peak, cap = Decimal(v), Decimal(str(limit))
        words = (
            f"超过 {cap} {unit}，需优先复查"
            if peak > cap
            else (
                f"距 {cap} {unit} 仅 {cap-peak} {unit}，请核实满负荷工况"
                if peak >= cutoff * cap
                else f"低于 {cap} {unit}"
            )
        )
        add(
            f"第{proof['page']}页{metric}为 {peak} {unit}。暂按第{basis.page}页所引表{table}筛查，{words}。{extra}预测不能代替实测。",
            proof,
            evidence(idx, basis),
            screen="resin_reference",
            standard="resin",
            priority=0 if peak >= cutoff * cap else 1,
            comparison=dict(
                metric=metric,
                values=[v],
                limit=str(cap),
                unit=unit,
                peak=str(peak),
                margin=str(cap - peak),
                over=peak > cap,
            ),
        )

    cells = defaultdict(lambda: defaultdict(dict))
    for a in idx.assets:
        if a.kind == "CELL" and a.table and a.row and a.col:
            cells[(a.page, a.table)][a.row][a.col] = a
    for key, block in cells.items():
        header = None
        hits = []
        for _, cols in sorted(block.items()):
            vals = {col: clean(a.text).lower() for col, a in cols.items()}
            head = [
                c
                for c, t in vals.items()
                if "排放浓度" in t and "mg/m3" in t and not re.search("限值|标准|进口|异常", t)
            ]
            if head:
                header = cols[head[0]] if len(head) == 1 else None
                continue
            if not header or header.col not in cols:
                continue
            value = vals[header.col]
            if (
                not re.fullmatch(N, value)
                or "非甲烷总烃" not in vals.values()
                or not any(re.fullmatch(point.lower() + "(?:排气筒|排放口)?", v) for v in vals.values())
                or re.search("非正常|故障|事故|进口|无组织|原有", "".join(vals.values()))
            ):
                continue
            hits.append((value, evidence(idx, header, *cols.values())))
        if len(hits) != 1:
            continue
        v, proof = hits[0]
        numeric(v, "mg/m³", standard[alt + "_mg_m3"], proof, point + " 非甲烷总烃核算排放浓度")
        # A unit product row may be shared by several outlets. It must not
        # inherit a single stack ID. Check the pollutant in the limit table too.
        limits = [
            a
            for a in rows
            if a.kind == "ROW" and re.search(r"单位产品非甲烷总烃排放量.*kg/t", clean(a.text), re.I)
        ]
        for a in rows:
            if a.kind != "ROW" or (a.page, a.table) != key:
                continue
            if m := re.fullmatch(
                r"单位产品(?:非甲烷总烃)?有组织排放量[:为]?(" + N + r")kg/t", clean(a.text), re.I
            ):
                scope, identities = _unit_scope(rows, basis)
                if scope != "resin_production":
                    why = {
                        "excluded_plastics": "按现行 GB 31572 第5.6条，塑料制品工业不适用表4、表5的单位产品非甲烷总烃排放量指标。",
                        "excluded_silicone": "表4、表5的单位产品非甲烷总烃排放量指标排除有机硅树脂，需另查氯化氢要求。",
                        "unconfirmed": "单位产品指标涉及的行业、树脂种类或生产设施范围未核清。请先区分树脂生产和塑料制品加工。",
                    }[scope]
                    add(
                        f"第{a.page}页记载单位产品有组织排放量 {m[1]} kg/t。{why}保留原值，不作该项限值比较。排放浓度和无组织要求另核。",
                        evidence(idx, a),
                        evidence(idx, *identities, basis),
                        standard="resin",
                        screen="unit_scope",
                        unit_scope=scope,
                    )
                    continue
                cap = standard[alt + "_kg_t"]
                if len(limits) != 1 or not re.search(
                    r"(?<![\d.])" + re.escape(cap) + r"(?![\d.])", clean(limits[0].text)
                ):
                    continue
                numeric(
                    m[1],
                    "kg/t",
                    cap,
                    evidence(idx, *identities, limits[0], a),
                    "表列单位产品有组织排放量",
                    "请确认污染物归属、产量分母、树脂种类及表注等效条件。",
                )


def assess(documents, indexes):
    cfg = yaml.safe_load(CATALOG.read_text("utf8"))
    refs = {}
    issues = []
    totals = defaultdict(lambda: defaultdict(list))

    def add(text, *proofs, standard=None, priority=2, **attrs):
        issues.append(
            dict(text=text, evidence=list(proofs), standard=standard, priority=priority, **attrs)
        )

    for doc in documents:
        idx = indexes[doc["code"]]
        for key, role, val, a in _permit(idx):
            if (role == "许可排放量") == (doc["stage"] == "permit") and doc["stage"] in (
                "permit",
                "acceptance",
            ):
                totals[key][role].append((val, evidence(idx, a)))
        if doc["stage"] not in ("eia", "acceptance"):
            continue
        if doc["stage"] == "acceptance":
            _outlet_columns(idx, Decimal(str(cfg["review_margin"])), add)
        text = [a for a in idx.assets if a.kind in ("ROW", "TXT") and len(a.text) < 550]

        def anchor(pattern):
            return next((a for a in text if re.search(pattern, clean(a.text), re.I)), None)

        rubber = anchor(r"GB27632[-—−]2011")
        resin = anchor(r"GB31572[-—−]2015")
        if not rubber and not resin:
            continue
        if resin and (not rubber or anchor(r"31572[-—−]2015.{0,20}(?:表[45]|修改单|限值)")):
            code = "resin"
            standard = refs[code] = {**cfg[code], "scope_5_6": UNIT_EXCLUSION}
            if doc["stage"] == "eia":
                _resin_screen(idx, text, standard, add, Decimal(str(cfg["review_margin"])))
            explicit = anchor(r"31572[-—−]2015.{0,15}表[45]")
            updated = anchor(r"31572[-—−]2015.{0,12}2024年修改单")
            part = (
                "已定位2024年修改单的引用。"
                if updated
                else "尚未定位修改单的明确引用，需核对当前版本，不能据此倒推原文件有错。"
            )
            a = updated or explicit or resin
            add(
                f"第{a.page}页引用合成树脂标准。{part}现行复核应先确认塑料制品工序和执行区域。非甲烷总烃有组织排放表4为{standard['regular_mg_m3']}、表5为{standard['special_mg_m3']} mg/m³，须有特别限值实施依据才能选表5。",
                evidence(idx, a),
                standard=code,
                priority=2,
                screen="version",
            )
        if not rubber:
            continue
        code = "rubber"
        standard = refs[code] = cfg[code]
        target = Decimal(standard["limit_mg_m3"])
        threshold = Decimal(str(cfg["review_margin"]))
        outlet_proc = {}
        for a in text:
            t = clean(a.text)
            points = set(re.findall(r"DA\d+", t))
            if (
                len(points) == 1
                and RUBBER.search(t)
                and "非甲烷总烃" in t
                and "排" in t
                and not re.search("合并|无组织", t)
            ):
                outlet_proc.setdefault(next(iter(points)), a)
        merges = list(_remapping(idx))
        found = False
        for point, anchors, values, declared, process in _measurement_groups(idx, rubber):
            a = anchors[-1]
            if doc["stage"] == "acceptance":
                for replay, records in denominator_conflicts(idx, point, anchors):
                    add(
                        describe_basis(a.page, replay),
                        evidence(idx, *records),
                        screen="basis_conflict",
                        priority=0,
                        basis_replay=replay,
                    )
            candidates = [
                (p, b)
                for p, b in outlet_proc.items()
                if p != point and any({p, point} == {x, y} for x, y, _ in merges)
            ]
            if candidates and point not in outlet_proc:
                other, desc = candidates[0]
                merge = next(m for x, y, m in merges if {x, y} == {point, other})
                heading = next(
                    (
                        b
                        for b in text
                        if b.page == desc.page and re.search("环评报告.*主要结论", clean(b.text))
                    ),
                    None,
                )
                role = "转引环评" if heading else "材料"
                add(
                    f"第{desc.page}页{role}将炼胶或硫化废气列在{other}，第{a.page}页评价表写{point}。第{merge.page}页已说明两排口合并，可解释编号差异。仍需采样点位图确认监测覆盖，不能据编号差异判为漏测。",
                    evidence(idx, *([heading] if heading else []), desc),
                    evidence(idx, merge),
                    evidence(idx, a),
                    screen="route",
                    priority=0,
                )
                process = desc
            process = process or outlet_proc.get(point)
            if not process or re.search("乳胶|胶浆制备|无组织", clean(process.text)):
                continue
            peak = max(Decimal(x) for x in values)
            actual = doc["stage"] == "acceptance"
            kind = "验收表列折算浓度" if actual else "环评预测折算浓度"
            risk = (
                f"比表5参考值 {target} mg/m³ 高 {peak-target} mg/m³，优先复核"
                if peak > target
                else (
                    f"距表5参考值 {target} mg/m³ 仅 {target-peak} mg/m³，优先核实工况"
                    if peak >= threshold * target
                    else f"低于表5参考值 {target} mg/m³"
                )
            )
            if Decimal(declared) != target:
                risk += f"。报告列限值 {declared}，与参考值不同，需查明依据"
            tail = "仅限列示监测周期。" if actual else "预测不能代替运行实测。"
            if point not in outlet_proc and candidates:
                tail += "排口合并前后对应关系待核。"
            ref = clean(process.text)
            if len(set(re.findall("挤出|硫化|开炼|密炼|压延", ref))) > 1:
                tail += "多工序基准排气量取值待核。"
            add(
                f"第{a.page}页 {point} 非甲烷总烃{kind}最高 {peak} mg/m³，{risk}。{tail}",
                evidence(idx, *anchors[:-1], process, a),
                evidence(idx, rubber),
                standard=code,
                priority=0 if peak >= threshold * target or Decimal(declared) != target else 1,
                screen="concentration",
                comparison=dict(
                    metric="非甲烷总烃",
                    values=values,
                    reported_limit=declared,
                    point=point,
                    limit=str(target),
                    period_kind=kind,
                    peak=str(peak),
                    margin=str(target - peak),
                    over=peak > target,
                ),
            )
            found = True
        if not found:
            add(
                f"第{rubber.page}页引用橡胶制品标准。需核对具体工序和排气筒，尚不能确认国标限值适用性。",
                evidence(idx, rubber),
                standard=code,
                screen="version",
            )
    periods = defaultdict(lambda: defaultdict(list))
    for issue in issues:
        if issue.get("screen") == "concentration":
            cmp = issue["comparison"]
            if re.fullmatch("DA[0-9]+", cmp["point"]):
                periods[cmp["point"]][cmp["period_kind"]].append(issue)
    for point, pair in periods.items():
        future, monitored = pair["环评预测折算浓度"], pair["验收表列折算浓度"]
        if len(future) == len(monitored) == 1:
            x, y = future[0], monitored[0]
            high = x["priority"] == 0 or y["priority"] == 0
            reference = refs["rubber"]
            pair_values = [x["comparison"], y["comparison"]]
            if any(Decimal(c["reported_limit"]) != Decimal(c["limit"]) for c in pair_values):
                # A different declared basis needs its own warning, not a combined verdict.
                continue

            def distance(c):
                margin = Decimal(c["margin"])
                if margin == 0:
                    return "与参考值相同"
                direction = "低于" if margin > 0 else "高于"
                return f"{direction}参考值 {abs(margin)} mg/m³"

            add(
                f"{point} 非甲烷总烃折算浓度，按 {reference['id']} 表5的 {reference['limit_mg_m3']} mg/m³ 初筛。"
                f"环评第{x['evidence'][0]['page']}页预测最高 {pair_values[0]['peak']} mg/m³，{distance(pair_values[0])}。"
                f"验收第{y['evidence'][0]['page']}页列示最高 {pair_values[1]['peak']} mg/m³，{distance(pair_values[1])}。"
                "仅按排口编号对照，预测和验收记录都不能证明现在达标。请核对排口沿革、同日用胶量、排气量和近期满负荷监测记录。",
                *x["evidence"],
                *y["evidence"],
                standard="rubber",
                priority=0 if high else 2,
                screen="periods",
                period_comparisons=pair_values,
            )
    for (year, point, pollutant), entries in totals.items():
        if len(entries["实际排放量"]) != 1 or len(entries["许可排放量"]) != 1:
            continue
        value, observed = entries["实际排放量"][0]
        limit, permit = entries["许可排放量"][0]
        flag = (
            "超过所列许可量，须复核执行报告和许可证有效期"
            if value > limit
            else "未超出所列许可量，仅限本项"
        )
        add(
            f"{year}年 {point} {pollutant} 记载排放 {value} kg，许可量 {limit} kg，{flag}。",
            observed,
            permit,
            screen="annual",
            priority=0,
            annual=dict(year=year, point=point, value=str(value), limit=str(limit)),
        )
    coverage = ["仅筛查有明确原件依据的项目。" + CONTEXT]
    if "resin" in refs:
        coverage.append(
            "修改单自2024年7月1日实施。"
            + refs["resin"]["transition"]
            + "请查项目审批日期、建设性质及所涉条款。"
        )
        coverage.append(
            "GB 31572—2015（含2024年修改单）5.6、表4/5仅按原件所引表初筛。塑料制品工业排除单位产品非甲烷总烃指标。合成树脂生产另排除有机硅树脂，另查表注c、d去除效率及火焰区处理等效条件。"
        )
    if "rubber" in refs:
        coverage.append(
            "GB 27632—2011 表5的10 mg/m³只用于轮胎及其他制品的炼胶、硫化装置非甲烷总烃。按4.2.8核对同一工作日胶料量和排气量，超过单位胶料基准排气量须换算。"
        )
    if not any(x["screen"] == "annual" for x in issues):
        coverage.append("缺少同污染物、同排口、同年度的完整许可量与实排量，不能判定年总量。")
    coverage.append("排放速率、无组织排放仍需对应限值及监测记录，不能用有组织浓度或用炭量代替。")
    if not refs:
        coverage.insert(
            0, "本次未匹配到已核实的行业标准条款，请补充行业、排放工序、执行标准与监测原表。"
        )
    return sorted(issues, key=lambda r: r["priority"]), refs, coverage
