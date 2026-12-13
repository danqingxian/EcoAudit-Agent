"""Traceable engineering changes, configurable triage and partial checklist review.

A report's conclusion is not independently verified emissions evidence. Never
promote a quoted design, a missing inventory row or an alert to a legal finding.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from itertools import product
import re

import yaml

from ecoaudit.core.domain_registry import ROOT, digest
from ecoaudit.equipment import compare_equipment
from ecoaudit.evidence_standards import _metadata, _cover_months
from ecoaudit.ontology.graph_store import add_anchor, compile_ledger, resolve_snapshot

_POLICY = ROOT / "eco_eia" / "major_change.yaml"
_NODE = "review:major_change"
_MET, _NO, _UNKNOWN = "已满足要件", "已排除", "缺证待核要件"


def _unique(items):
    return list(dict.fromkeys(items))


def _side(doc, stage, scope, unit, value, ids, nature=None, **data):
    return dict(document=doc.project_code, sha256=doc.source_sha256, stage=stage, scope=scope,
                unit=unit, value=value, ids=_unique(ids),
                nature=nature or ("环评设计" if stage == "eia" else "验收报告记载"), **data)


def _fact(category, subject, before, after, *, note="", comparable=True):
    comparable = bool(comparable and before["value"] is not None and after["value"] is not None
                      and before["unit"] == after["unit"] and before["scope"] == after["scope"])
    delta = None
    status = "needs_evidence"
    if comparable:
        if isinstance(before["value"], (int, float)):
            delta = after["value"] - before["value"]
        status = "changed" if before["value"] != after["value"] else "unchanged"
        if (after["stage"] != "acceptance" or after["nature"] in ("转引设计", "设备规格", "环评转引")
                or (category == "fill_kg" and after["nature"] != "实测")):
            status = "record_difference" if status == "changed" else "record_match"
    return dict(id=digest([category, subject, before, after])[:20], category=category, subject=subject,
                before=before, after=after, delta=delta, status=status, comparable=comparable, note=note)


def _equipment(a, b, inventory):
    for row in inventory["rows"]:
        left, right, name = row["eia"], row["spec"], row["name"]
        if not left and not right:
            continue  # duplicates are included in the coverage gaps
        kind = ("treatment_count" if re.search("除尘|治理|净化|废气处理|废水处理|活性炭吸附", name)
                else "equipment_count")
        if row["status"] != "consistent" or row.get("design_conflict"):
            sides = []
            for doc, stage, item in [(a, "eia", left), (b, "acceptance", right)]:
                item = item or {}
                sides.append(_side(doc, stage, item.get("scope") or "设备清单同名行",
                                   item.get("unit"), item.get("value"), item.get("ids", []),
                                   quantity_id=item.get("quantity_id")))
            # The acceptance document can quote a design count even when the
            # EIA table contains no matching row. It is not a substitute zero.
            if right and right.get("design") is not None:
                sides[1]["quoted_design"] = right["design"]
            if not left and right and right.get("value") is not None:
                extra = re.compile(r"新增" + str(right["value"]) + r"[台套个]" + re.escape(name))
                reported = [x.asset_id for x in b.assets if x.kind in ("CELL", "TXT")
                            and extra.search(re.sub(r"\s", "", x.text))]
                if reported:
                    sides[1]["reported_addition"] = right["value"]
                    sides[1]["ids"] = _unique(sides[1]["ids"] + reported)
            yield _fact(kind, name, *sides, note=row["reason"],
                        comparable=row["status"] != "insufficient" and not inventory.get("stage_evidence"))
        note = (right or {}).get("change_note")
        if not left or not note:
            continue
        change = re.search(r"喷枪(?:数量)?(?:减少|增加|变更|调整)?[至为](\d+)把",
                           re.sub(r"\s", "", note["excerpt"]))
        if not change:
            continue
        old = [(int(m[1]), x.asset_id) for x in a.assets if x.kind == "CELL" and
               (x.table, x.page, x.row) == (left["table"], left["page"], left["row"])
               and (m := re.search(r"(\d+)\s*把\s*喷枪", x.text))]
        if len(old) != 1:
            continue
        scope = name + "配套喷枪"
        yield _fact("ancillary_count", scope,
                    _side(a, "eia", scope, "把", old[0][0], [old[0][1], *left["ids"]]),
                    _side(b, "acceptance", scope, "把", int(change[1]), [note["id"], *right["ids"]],
                          "验收变更备注", excerpt=note["excerpt"], model=right.get("model")),
                    note="按变更备注单列配套设备，保留型号栏供复核。")


def _capacity(doc, stage):
    prefix = "建设项目名称|项目名称" if stage == "eia" else "实际生产能力|实际产能"
    rows = {x.kind: [] for x in doc.assets}
    for x in doc.assets:
        if x.kind not in ("ROW", "TXT"):
            continue
        m = re.match(rf"^(?:{prefix})[:：]?.*?年产(\d+(?:\.\d+)?)(万?)(台|件|套|吨|辆|只|个)([^，。/（(]+)",
                     re.sub(r"\s", "", x.text))
        if m:
            subject = re.split(r"生产线|技改|技术改造|项目|迁建|扩建|建设单位|环评单位", m[4])[0]
            if subject:
                rows[x.kind].append(_side(doc, stage, subject, m[3]+"/年", float(m[1]) * (10000 if m[2] else 1),
                                          [x.asset_id], "环评项目规模" if stage == "eia" else "验收填报生产能力"))
    # Prefer complete table fields to split title lines on a cover.
    yield from rows.get("ROW") or rows.get("TXT", [])


def _stacks(doc, stage):
    """Require a local outlet number. Lower bounds and nominal heights differ."""
    values = defaultdict(lambda: defaultdict(list))
    quoted_pages = set()
    for x in doc.assets:
        if x.kind not in ("ROW", "TXT"):
            continue
        s = re.sub(r"\s", "", x.text)
        if stage == "acceptance":
            # A line break need not terminate an EIA quotation in an acceptance report.
            if x.kind == "TXT":
                if re.search(r"环评阶段[:：]|环评要求[:：]|设计情况[:：]", s):
                    quoted_pages.add(x.page)
                if re.search(r"实际建设情况[:：]|实际情况[:：]|建成情况[:：]", s):
                    quoted_pages.discard(x.page)
                if x.page in quoted_pages:
                    continue
            if re.search(r"环评阶段|拟建|设计要求|环评要求", s):
                continue
        for m in re.finditer(r"(DA\d{3,})排气筒(?:高度)?[：:（(]?(\d+(?:\.\d+)?)m(?![g³²23])", s):
            values[m[1]][float(m[2])].append(x.asset_id)
        for m in re.finditer(r"(?<![≥><\d.于])(\d+(?:\.\d+)?)m高?排气筒[（(](DA\d+(?:、DA\d+)*)[）)]", s):
            for outlet in m[2].split("、"):
                values[outlet][float(m[1])].append(x.asset_id)
        if x.kind == "ROW" and (m := re.match(r"(DA\d+)\s+\S+\s+\d+\s+(\d+(?:\.\d+)?)m\b", x.text)):
            values[m[1]][float(m[2])].append(x.asset_id)
    for outlet, entries in values.items():
        yield outlet, _side(doc, stage, outlet, "m", next(iter(entries)) if len(entries) == 1 else None,
                            [i for ids in entries.values() for i in ids], reported=sorted(entries))


def _treatment_trains(a, b):
    """Resolve explicit actual-treatment text using its local process heading."""
    train = re.compile(r"(?:通过|采用|设置[一二三四五六七八九十两0-9]+套)"
                       r"([\u4e00-\u9fff]{2,8}(?:\+[\u4e00-\u9fff]{2,8}?){2,}?)(?=处理|工艺|设备|装置|$)")
    headings = {}
    for x in b.assets:
        if x.kind != "TXT":
            continue
        s = re.sub(r"\s", "", x.text)
        if label := re.fullmatch(r"G\d+([\u4e00-\u9fff]{2,8}废气)", s):
            headings[x.page] = (label[1], x.asset_id)
        if x.page not in headings or not re.match(r"实际建设情况[:：]", s):
            continue
        actual = train.search(s)
        if not actual:
            continue
        scope, heading = headings[x.page]
        designs = defaultdict(list)
        for y in a.assets:
            if y.kind not in ("TXT", "ROW"):
                continue
            text = re.sub(r"\s", "", y.text)
            if scope not in text:
                continue
            plan = train.search(text.split(scope, 1)[1])
            if plan:
                designs[plan[1]].append(y.asset_id)
        if len(designs) != 1:
            continue
        old, ids = next(iter(designs.items()))
        new = actual[1]
        if old.split("+")[0] != new.split("+")[0]:
            continue
        fact = _fact("treatment_process", scope+"处理工艺",
                     _side(a, "eia", scope, "工艺", old, ids),
                     _side(b, "acceptance", scope, "工艺", new, [heading, x.asset_id]),
                     note="处理链记载有差异，需核实各环节功能是否等效。")
        if fact["status"] == "changed":
            fact["status"] = "record_difference"
            yield fact


def _processes(a, b):
    """Pair explicit process statements with independent design passages."""
    transitions = [
        ("process", "水性漆干燥", r"水性漆喷涂晾干", "晾干", r"水性漆喷漆后进烘道烘干", "烘道烘干"),
        ("treatment_process", "注塑废气收集", r"注塑废气(?:G\d+)?经集气罩收集", "集气罩收集",
         r"注塑废气由[^。；]{0,30}变为(?:经)?车间整体抽风", "车间整体抽风"),
    ]
    for category, scope, pattern, old, changed, new in transitions:
        sides = []
        for d, stage, expr, value in ((a, "eia", pattern, old), (b, "acceptance", changed, new)):
            ids = [x.asset_id for x in d.assets if x.kind in ("CELL", "TXT")
                   and re.search(expr, re.sub(r"\s", "", x.text))]
            sides.append(_side(d, stage, scope, "工艺", value, ids))
        if all(s["ids"] for s in sides):
            yield _fact(category, scope, *sides)
    yield from _treatment_trains(a, b)
    # A labelled one-line specification works without a known process name.
    for label, category in [("产污工序", "process"), ("废气处理工艺", "treatment_process"),
                            ("废水处理工艺", "treatment_process"), ("治理设施数量", "treatment_count")]:
        sides = []
        for d, stage in ((a, "eia"), (b, "acceptance")):
            rows = [(x.asset_id, m[1]) for x in d.assets if x.kind in ("ROW", "TXT") and
                    (m := re.fullmatch(label+r"[：:]\s*([^。；]{1,80})[。]?", x.text.strip()))]
            if len({v for _, v in rows}) != 1:
                break
            value, unit = rows[0][1], "工艺"
            if category == "treatment_count":
                m = re.fullmatch(r"(\d+)\s*([台套])", value)
                if not m:
                    break
                value, unit = int(m[1]), m[2]
            sides.append(_side(d, stage, label, unit, value, [i for i, _ in rows]))
        if len(sides) == 2:
            yield _fact(category, label, *sides)


def _pair(a, b, life, gaps):
    inventory = compare_equipment(a, b)
    if not inventory["rows"]:
        gaps.append(inventory.get("reason", "缺少可核验设备表"))
    for row in inventory["rows"]:
        if row.get("candidates"):
            gaps.append(row["name"] + "同名设备行待对齐")
    if inventory.get("stage_evidence"):
        gaps.append("分期验收，需对齐验收范围")
    yield from _equipment(a, b, inventory)
    yield from _processes(a, b)
    caps = [list(_capacity(doc, stage)) for doc, stage in ((a, "eia"), (b, "acceptance"))]
    if all(len({(r["scope"], r["unit"], r["value"]) for r in rows}) == 1 for rows in caps):
        yield _fact("capacity", caps[0][0]["scope"], caps[0][0], caps[1][0],
                    comparable=not inventory.get("stage_evidence"))
    else:
        gaps.append("未唯一识别两侧生产能力")
    sides = []
    for doc, stage in ((a, "eia"), (b, "acceptance")):
        edges = [e for e in life["topology"] if e["document"] == doc.project_code
                 and e["status"] == "observed" and e["outlet"]]
        outlets = sorted({e["outlet"] for e in edges})
        sides.append(_side(doc, stage, "已识别排气筒编号", "编号集合", outlets or None,
                           [i for e in edges for i in e["ids"]]))
    if any(s["ids"] for s in sides):
        yield _fact("outlets", "排气筒设置", *sides, note="仅核对已识别编号，缺号或改号不能证明增减。")
    left, right = dict(_stacks(a, "eia")), dict(_stacks(b, "acceptance"))
    for key in sorted(left.keys() & right.keys()):
        yield _fact("stack_height", key, left[key], right[key], note="按同编号核对记载高度，需核实排口身份。")
    for key in sorted((set(sides[0]["value"] or []) | set(sides[1]["value"] or [])) -
                      (left.keys() & right.keys())):
        gaps.append(key + "缺可比排气筒高度")


def _fill(documents, life):
    # Deduplicate table/text occurrences by claim, never sum estimates.
    groups = {}
    for r in life["observations"]:
        if r["field"] != "fill_kg" or r["derived"] or r["document"] not in documents:
            continue
        key = (r["document"], r["scope"], r["outlet_or_facility"], r["nature"], r["value"])
        if key in groups:
            groups[key]["ids"] = _unique(groups[key]["ids"] + r["ids"])
        else:
            groups[key] = _side(documents[r["document"]], r["stage"], r["scope"], r["unit"],
                                r["value"], r["ids"], r["nature"], facility=r["outlet_or_facility"])
    entries = list(groups.values())
    for after in entries:
        if after["stage"] == "eia":
            continue
        for old in documents.values():
            plans = [s for s in entries if s["stage"] == "eia" and s["document"] == old.project_code]
            if not plans:
                continue
            matches = [s for s in plans if s["scope"] == after["scope"]
                       and s["facility"] == after["facility"] and (s["facility"] or s["scope"] == "合计")]
            for before in matches or plans:
                if after["facility"] and before["facility"] and before["facility"] != after["facility"]:
                    continue
                yield _fact("fill_kg", (before["facility"] or before["scope"]) + "活性炭装填量",
                            before, after, comparable=len(matches) == 1,
                            note=("仅核对原件记载，不推定实测装填变化。" if matches else
                                  "设施或统计范围未对齐，不以单箱值推断系统总量。"))


def _context(items):
    context, evidence, dates = {"medium": "废气"}, {}, []
    for stage, doc in items:
        regions, sectors, ids, cover = _metadata(doc)
        if stage == "eia":
            if len(regions) == 1:
                context["region"] = next(iter(regions))
            if len(sectors) == 1:
                context["industry"] = next(iter(sectors))
            if "污染影响类" in cover:
                context["pollution_impact"] = True
        if stage == "acceptance":
            dates.extend(_cover_months(cover))
        evidence[doc.project_code] = _unique(ids + [x.asset_id for x in doc.assets if x.page == 1
                                        and x.kind == "TXT" and ("污染影响" in x.text or "月" in x.text)])
    if dates:
        context["as_of"] = max(dates).isoformat()
    return context, evidence


def pin_major_change(g, documents):
    """Freeze the review inputs before snapshotting. Never rewrite a frozen view."""
    if _NODE in g:
        return g
    items = list(documents.items() if hasattr(documents, "items") else documents)
    docs = {doc.project_code: doc for _, doc in items}
    expected = {(n["stage"], n["document"], n["sha256"]) for _, n in g.nodes(data=True)
                if n["kind"] == "Document"}
    if expected != {(s, d.project_code, d.source_sha256) for s, d in items} or len(items) != len(docs):
        raise ValueError("重大变动原件与账图版本或阶段不符")
    policy = yaml.safe_load(_POLICY.read_text(encoding="utf-8"))
    life, gaps = compile_ledger(g).lifecycle, []
    plans = [d for s, d in items if s == "eia"]
    built = [d for s, d in items if s == "acceptance"]
    if not plans or not built:
        gaps.append("缺少环评或验收原件")
    facts = [f for a, b in product(plans, built) for f in _pair(a, b, life, gaps)]
    facts.extend(_fill(docs, life))
    context, evidence = _context(items)
    payload = dict(policy=policy, context=context, evidence=evidence, facts=facts, gaps=_unique(gaps))
    refs = [(doc, aid) for doc, ids in evidence.items() for aid in ids]
    refs.extend((side["document"], aid) for fact in facts for side in [fact["before"], fact["after"]]
                for aid in side["ids"])
    anchors = [add_anchor(g, docs[code], aid) for code, aid in _unique(refs)]
    g.add_node(_NODE, layer="L4", kind="MajorChangeReview", payload=payload, checksum=digest(payload))
    g.add_edge("project", _NODE, relation="review", status="observed")
    for key in anchors:
        g.add_edge(_NODE, key, relation="supported_by", status="observed")
    return g


def _screen(fact, policy):
    rule = policy["screening"][fact["category"]]
    threshold = rule.get("threshold")
    delta, base = fact["delta"], fact["before"]["value"]
    relative = delta / base if delta is not None and base > 0 else None
    if not fact["comparable"]:
        status, reason = "needs_evidence", "缺少对应行或同口径依据"
        if "reported_addition" in fact["after"]:
            reason = "验收报告明示新增，尚缺对应环评原始清单行"
    elif fact["status"] in ("unchanged", "record_match"):
        status, reason = "unchanged", "两侧记载一致"
    elif relative is None or threshold is None or abs(relative) >= threshold:
        status, reason = "alert", "达到工程预警线" if relative is not None else "核查新增或定性变化"
        if fact["category"] in ("treatment_count", "fill_kg", "stack_height") and delta and delta < 0:
            reason += "，复核治理能力或扩散条件"
    else:
        status, reason = "below_threshold", "未达到工程预警线"
    return dict(fact_id=fact["id"], status=status, reason=reason, threshold=threshold,
                relative_change=relative, basis=fact["status"],
                missing=rule["missing"] if status in ("needs_evidence", "alert") else [])


def _legal(g, payload, overrides):
    cfg, facts = payload["policy"]["checklist"], payload["facts"]
    context = dict(payload["context"])
    # A caller may report the outcome of its sector-list search. This is
    # recorded separately and cannot attest to emissions or replace the report.
    for key in ("sector_list", "as_of"):
        if key in overrides:
            context[key] = overrides[key]
    candidates = [dict(id=e["id"], source=e["source"], keyword=keyword)
                  for e in cfg["sector_catalog"] for keyword in e["keywords"]
                  if keyword in context.get("industry", "")]
    if candidates:
        # A negative user declaration cannot suppress an indexed industry match.
        context["sector_list"] = True
    resolved = resolve_snapshot(g, context, cfg["id"])
    candidate = next(iter(resolved["candidates"]), {})
    sector = context.get("sector_list")
    gate = ("industry_checklist_required" if sector is True else
            "needs_evidence" if sector is not False else resolved["status"])
    elements, missing = [], list(candidate.get("missing", []))
    if sector is True:
        missing.append("行业专项清单原文、有效版本及逐条核验")
    elif sector is not False:
        missing.append("行业专项清单检索记录及适用性依据")
    if gate == "applicable" and not {"第6条", "第8条"}.issubset(candidate.get("clauses", [])):
        gate = "needs_evidence"
        missing.append("当前快照未登记第6、8条")
    if (gate == "applicable" and "as_of" in overrides
            and str(overrides["as_of"]) < payload["context"].get("as_of", "")):
        gate = "needs_evidence"
        missing.append("核查日期早于验收封面月份，复核评价时点")

    def check(clause, requirement, proof, rows=(), result=None):
        status = _UNKNOWN if result is None else _MET if result else _NO
        if result is None:
            missing.append(proof)
        elements.append(dict(clause=clause, requirement=requirement, status=status,
                             fact_ids=[f["id"] for f in rows],
                             ids=_unique(i for f in rows for s in (f["before"], f["after"]) for i in s["ids"]),
                             missing=[proof] if result is None else []))

    def relevant(*categories):
        return [f for f in facts if f["category"] in categories]

    if gate not in ("industry_checklist_required", "excluded"):
        capacities = relevant("capacity")
        rows = [f for f in capacities if f["comparable"] and f["before"]["value"] > 0]
        increase = (rows[0]["delta"] >= rows[0]["before"]["value"] * .30
                    if len(capacities) == len(rows) == 1 else None)
        check("第2条", "所列产品生产能力增大至少30%", "同一产品与范围的批复及建成生产能力", capacities, increase)
        check("第2条", "其他产品、处置或储存能力增大至少30%", "其余生产、处置和储存能力清单")
        for clause, categories, requirement, proof in [
            ("第6条", ("equipment_count", "ancillary_count", "process"),
             "生产工艺或主要生产设备、配套设施变动", "生产装置、设备与工艺变动清单"),
            ("第8条", ("treatment_count", "treatment_process", "fill_kg"),
             "废气或废水污染防治措施变化", "污染防治设施变动对照、竣工图与运行台账"),
        ]:
            affected = relevant(*categories)
            check(clause, requirement, proof, affected,
                  True if any(f["status"] == "changed" for f in affected) else None)
            if clause == "第6条":
                check(clause, "新增产品品种或主要原辅材料、燃料变化", "产品方案及原辅材料、燃料变动表")
            for i, (outcome, supplement) in enumerate(cfg["outcomes"], 1):
                check(clause, f"变动导致第6条第（{i}）项情形 · {outcome}", supplement + "及变动因果说明")
        check("第8条", "引用第6条情形时排除无组织改有组织、措施强化或改进的例外",
              "收集方式对照及治理措施强化或改进论证")
        check("第8条", "措施变化导致大气污染物无组织排放量增加至少10%", "无组织排放量前后核算及变动因果说明")
        check("第10条", "新增废气主要排放口，排除无组织改有组织", "排污许可证、主次排口及排放方式对照",
              relevant("outlets"))
        for f in relevant("stack_height"):
            decreased = f["delta"] is not None and f["delta"] <= -.10 * f["before"]["value"]
            check("第10条", f"{f['subject']}主要排放口排气筒高度降低至少10%",
                  "排放口主次认定和高度实测记录", [f], False if f["comparable"] and not decreased else None)
        check("第10条", "其他主要排放口排气筒高度降低至少10%", "全部主要排放口身份及实测高度对照")
    return dict(status=gate, reference=cfg["id"], source=cfg["source"], guide=cfg["guide"],
                sector_check="专项优先" if sector is True else "外部声明无专项清单" if sector is False else "待核",
                context=context, context_ids=payload["evidence"], sector_candidates=candidates,
                as_of_basis="调用方" if "as_of" in overrides else "验收封面月份月初",
                applicability=resolved, elements=elements, missing=_unique(missing), determination=None,
                conditional=gate != "applicable", coverage="partial", reviewed=cfg["reviewed"] if elements else [],
                unreviewed=[n for n in range(1, 14) if not elements or n not in cfg["reviewed"]])


def assess_major_change(g, documents=None, *, context=None):
    """Return exactly the three review layers. Legacy snapshots remain immutable."""
    mode = "snapshot"
    if _NODE not in g:
        if documents is None:
            return dict(project=g.graph["project"], version=g.graph.get("snapshot_version"), policy_hash=None,
                        facts=[], screening=[], legal=dict(status="needs_evidence", determination=None,
                        elements=[], missing=["旧快照未冻结重大变动输入，需相同版本原件"]),
                        coverage=dict(mode="unavailable", complete=False))
        g = pin_major_change(g.copy(), documents)
        mode = "recomputed"
    payload = deepcopy(g.nodes[_NODE]["payload"])
    if digest(payload) != g.nodes[_NODE]["checksum"]:
        raise ValueError("重大变动快照内容不符")
    policy = payload["policy"]
    screening = [_screen(f, policy) for f in payload["facts"]]
    legal = _legal(g, payload, context or {})
    return dict(project=g.graph["project"], version=g.graph.get("snapshot_version"),
                policy_hash=digest(policy), facts=payload["facts"], screening=screening, legal=legal,
                coverage=dict(mode=mode, complete=False, gaps=payload["gaps"],
                              stages=compile_ledger(g).lifecycle["stages"], unreviewed=legal["unreviewed"]))
