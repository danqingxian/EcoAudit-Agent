"""Park follow-up is a queue of evidence-backed issues, never a plant compliance score."""

from collections import Counter
from decimal import Decimal
import re

from ecoaudit.intake_identity import STAGES
from ecoaudit.review_gate import digest

LEVELS = ("优先核实排放记录", "核实治理能力", "核对原始记录", "书面确认", "暂无可排序事项")


def issue_id(row):
    # The same observation may move from F3 to F7 when an unrelated document is added.
    anchors = sorted({(e["code"], aid) for e in row["evidence"] for aid in e["ids"]})
    return "Q" + digest([row["category"], row.get("screen"), row.get("kind"), anchors])[:20]


def track(previous, project, rows):
    related = [p for p in previous if set(p["codes"]) & set(project["codes"])]
    # If a formerly joined project splits, never carry unrelated evidence across the split.
    old = {
        issue_id(r): r
        for p in related
        if set(p["codes"]) <= set(project["codes"])
        for r in p.get("audit", {}).get("findings", [])
    }
    new = {issue_id(r): r for r in rows}
    changes = []
    for key, row in new.items():
        before = old.get(key)
        state = (
            ("首次记录" if not related else "新增")
            if not before
            else (
                "依据或意见变化"
                if before["text"] != row["text"] or before.get("quote_digest") != row.get("quote_digest")
                else "仍保留"
            )
        )
        changes.append(
            dict(
                issue=key,
                state=state,
                id=row["id"],
                previous=before["id"] if before else "",
                before=before["text"] if before and state == "依据或意见变化" else "",
            )
        )
    for key, row in old.items():
        if key not in new:
            changes.append(
                dict(
                    issue=key,
                    state="本版未复现，需确认，不能自动销项",
                    previous=row["id"],
                    before=row["text"],
                    id="",
                )
            )
    return sorted(changes, key=lambda x: x["state"] == "仍保留")


def assessment(row):
    """Return a follow-up level and an action only for a concrete signal."""
    if not row.get("evidence"):
        return
    annual = row.get("annual")
    if annual and Decimal(annual["value"]) > Decimal(annual["limit"]):
        return (
            0,
            f"请环保负责人核对{annual['year']}年{annual['point']}许可副本、执行报告和实际排放量计算底表。",
        )
    periods = row.get("period_comparisons")
    if periods and row.get("priority") == 0:
        actual = periods[-1]
        if actual["over"]:
            return 0, "请监测负责人调取对应排口的采样记录、负荷和折算底表，优先核查实测值。"
        return 1, "请车间和监测负责人核对排口沿革、验收及近期满负荷监测记录，确认用料和风量是否与折算依据一致。"
    comp = row.get("comparison", {})
    if row.get("screen") == "reported_limit" and row.get("priority") == 0:
        return 0, "请监测负责人调取采样原表、同日负荷、折算底表和近期满负荷监测记录，核实适用标准。不能仅凭表列值定性。"
    if comp.get("over") is True:
        if "验收" in comp.get("period_kind", "") or "实测" in comp.get("period_kind", ""):
            return 0, "请监测负责人核原始采样记录、同日负荷及折算条件，必要时现场核实排口。"
        return 1, "请设计单位复核预测输入、收集效率和治理能力，不能用预测判断实际超标。"
    if comp and row.get("priority") == 0:
        if comp.get("reported_limit") and Decimal(comp["reported_limit"]) != Decimal(comp["limit"]):
            return 1, "请核实报告所引标准版本、执行条件和许可限值，先确认比较依据。"
        if "验收" in comp.get("period_kind", ""):
            return 1, "请核对采样时负荷与近期监测记录，确认高负荷下的排放余量。"
        return 1, "请复核设计工况，并索取满负荷时的监测和运行台账。预测不能替代现场实测。"
    kind = row.get("kind")
    screen = row.get("screen")
    if row.get("status") == "conflict" and kind in {"series_rate", "series_mean", "series_sum"}:
        if kind == "series_rate":
            return 0, "请监测单位核对同一时段的浓度、标干流量和排放速率换算，先查原始记录。"
        return 2, "请编制单位核对原始读数、分组范围、汇总方法和保留位数，勿直接改写测量值。"
    if row.get("status") == "conflict" and kind == "capacity":
        return 1, "请运维负责人核实本套装置的装填称重、允许运行上限和换炭台账，再比较整改方案。"
    if kind == "annual_note":
        return 2, "请编制单位对照表格和脚注，提供折算依据、原始台账和保留小数位的规则。"
    if kind == "period_discrepancy":
        return 2, "请编制单位核对正文、表注与月度台账的起止月份，先确认范围再核对数量。"
    if kind == "period_question":
        return 2, "请向固废负责人索取按月的转移记录与库存表，核对处置列的单位和统计期。"
    if kind == "wastewater_route" and row.get("status") != "consistent":
        return 2, "请核对废水管线图、分质收集方案和调节池运行记录，确认改接后的处理能力。"
    if kind == "equipment_volume" and row.get("status") != "consistent":
        return 2, "请设备负责人核对铭牌、技术协议和每批投料量，确认设备规格变化是否影响产能和废气收集。"
    if kind == "production_scope" and row.get("status") != "consistent":
        return 3, "请对照分期投产清单及本次验收范围，先核实未投产部分。"
    if kind in ("waste_stock", "waste_columns") and row.get("status") == "needs_evidence":
        return 3, "请危废或固废管理人员对照产生台账、转移记录及期初期末库存，解释两列差异。"
    if screen == "basis_conflict":
        basis = row.get("basis_replay", {})
        if basis.get("reported_over") is True or basis.get("trial_over") is True:
            return (
                0,
                "请监测负责人优先调取监测原始数据、同日用料和折算底表。结果涉及表列限值，须复核适用口径。",
            )
        return 2, "请车间和监测负责人核对采样当日分项用料、运行时间和折算底表。"
    if kind == "procurement" and row.get("status") == "conflict":
        return 2, "请采购和运维负责人对照同一设施的技术协议、到货单和首次装填记录，不能把订购量当作实装量。"
    if kind == "scope_review":
        return 2, "请运维负责人按设施编号核对各箱装填记录，分清单箱与整套后再算。"
    if row.get("status") == "conflict":
        return 2, "请编制单位对照原始台账解释计算差异，先核统计范围，再核修改依据。"
    if screen == "route":
        if "已说明" in row["text"]:
            return 3, "合并已有说明。查采样点位图确认监测覆盖，不按编号不同认定漏测。"
        return 2, "请编制单位核对工艺、治理设施和排口对应图，必要时现场核管路。"
    if row["category"] == "materials":
        if "相差" in row["text"] and "台" in row["text"]:
            return 2, "请设备负责人核本期投产清单与原备注，确认未解释的台数。"
        if "统计期不同" in row["text"]:
            return 3, "先看已有危废台账，向运维人员确认分批换炭的日期及报表统计月份。"


def _specificity(row):
    return (not row.get("period_comparisons"), row.get("screen") != "basis_conflict",
            not row.get("outside_range"), row.get("kind") == "ledger", not bool(row.get("formula")))


def emission_focus(question):
    return bool(
        re.search(r"废气|排气筒|排放浓度|排放量|排放限值|排放标准|超排|超标|达标|国标", question)
        and not re.search(r"废水|污水|噪声|设备|活性炭|换炭|危废|固废|通报|整改", question)
    )


def emission_row(row):
    return row.get("category") == "standards" or row.get("screen") == "reported_limit"


def focus_rows(rows, question):
    """Keep a targeted question inside the requested evidence scope."""
    if emission_focus(question):
        return [r for r in rows if emission_row(r)]

    if (
        re.search(r"固废|固体废物|危废|危险废物", question)
        and re.search("产生量|处置量|去向|转移|库存|对账|对得上|多少", question)
        and not re.search("废气|废水|排口|设备|产能|活性炭|排放|整改|优先", question)
    ):
        kinds = {
            "period_repeat",
            "annual_note",
            "waste_stock",
            "waste_columns",
            "period_question",
            "period_discrepancy",
            "register",
            "spent",
            "waste_sum",
        }
        relevant = [r for r in rows if r.get("kind") in kinds]
        return sorted(
            relevant,
            key=lambda r: r.get("kind")
            not in ("period_discrepancy", "annual_note", "period_question", "waste_columns", "waste_stock"),
        )
    return rows


def first_check(project, question=""):
    """Attach one traceable check to a general package review; never invent an alert."""
    original = project["audit"]["findings"]
    rows = focus_rows(original, question)
    if rows is not original and not rows:
        if emission_focus(question):
            return dict(findings=[], focus="尚无可比的排放值和限值",
                        next_step="请核实排口、污染物、执行标准、许可限值和对应的监测原表。")
        return dict(
            findings=[],
            focus="尚未定位到能对账的固废产生与处置记录",
            next_step="请核实固废名称、统计期及产废和转移台账。",
        )
    ranked = [
        (match[0], _specificity(r), n, r, match[1]) for n, r in enumerate(rows) if (match := assessment(r))
    ]
    if ranked:
        rank, _, _, row, action = min(ranked)
        label = LEVELS[rank]
    else:
        row = min(
            (
                r
                for r in rows
                if (r["category"] == "graph" or r.get("kind") in ("period_repeat", "approval_reference"))
                and r["evidence"]
            ),
            key=lambda r: (
                r.get("kind") not in ("box_fresh", "waste_columns", "period_repeat"),
                "废活性炭" not in r["text"],
            ),
            default=None,
        )
        label = "本次已核的一项计算，不能据此排除其他风险" if row else "暂未定位到可复算的项目"
        action = project.get("action", "")
    findings = (
        []
        if not row
        else [dict(id=row["id"], text=row["text"], pages=sorted({a["page"] for a in row["evidence"]}))]
    )
    if row and row.get("kind") == "period_repeat":
        action = "请对照本项目与全厂的统计范围和同期产废台账，不要重复相加。"
    if row and row.get("kind") == "approval_reference":
        label = "批复引用核对，仅限文号"
        action = "请核对批复附件与工程实际落实情况。"
    if row and row.get("kind") == "waste_columns":
        action = "请对照同一统计期的固废台账、期初期末库存和转移记录，核实表列处置量。"
    return dict(findings=findings, focus=label, next_step=action)


def _review_key(row):
    """Priority and review topic. Never condition on which reader proposed an item."""
    evidence = row.get("evidence") or []
    code = evidence[-1].get("code", "") if evidence else ""
    kind = row.get("kind") or row.get("screen") or row["category"]
    match = assessment(row)
    if emission_row(row):
        pair = row.get("period_comparisons")
        cmp = pair[0] if pair else row.get("comparison", {})
        if cmp:
            # One outlet and pollutant get one slot. Prefer a verified pair over its components.
            topic = (row.get("standard") or kind, cmp.get("point", code), cmp.get("metric"), cmp.get("unit"))
            return ((match[0] if match else 4, -2 if pair else -1, False), topic)
        if match or row.get("screen") in {"unit_scope", "annual", "version"}:
            return ((match[0] if match else 4, -1 if match else 1, False), (code, kind))
    if match and len({e.get("code") for e in evidence}) > 1:
        return ((match[0], -1, False), (code, kind))
    if kind in {"series_mean", "series_sum", "series_rate"} and evidence:
        # Keep different instruments and scales visible. Multiple readings of one
        # measure never take every slot simply because it was sampled many times.
        label = row.get("series_label", "")
        unit = evidence[-1].get("unit", "").replace("³", "3")
        adjusted = any(t in label for t in ("折算", "折合", "修正", "基准含氧量"))
        cross_page = len({e["page"] for e in evidence}) > 1
        priority = (
            3 if adjusted or unit == "m3/h" else
            0 if unit in {"mg/m3", "mg/L"} else
            1 if cross_page or kind == "series_sum" else 2
        )
        topic = (code, kind, unit, adjusted, cross_page)
        rank = match[0] if match else 4
        if row.get("outside_range"):
            rank = 2  # A bad mean is a recording discrepancy, not an emission exceedance.
            priority = -1
        elif row.get("rounding_possible"):
            rank=3
        return ((rank, priority, not cross_page), topic)
    if match:
        return ((match[0], 1, True), (code, kind))
    return ((5, 0, True), (code, kind))


def review_order(rows):
    """Promote independent topics while retaining every other row for pagination."""
    first, remaining, topics = [], [], set()
    for row in sorted(rows, key=lambda r: _review_key(r)[0]):
        _, topic = _review_key(row)
        if topic in topics:
            remaining.append(row)
        else:
            first.append(row)
            topics.add(topic)
    return first, remaining


def review_plan(project, docs, question=""):
    """Return grounded choices and independent follow-up scopes to the team."""
    rows = focus_rows(project["audit"]["findings"], question)
    plan = first_check(project, question)
    candidates = [
        r for r in rows if r.get("evidence")
        and (assessment(r) or emission_row(r) or r["category"] == "graph" or r.get("kind") == "period_repeat")
        and r.get("status") != "unknown"
    ]
    # A bare citation is a fallback. It cannot displace an evidence-backed comparison.
    concrete = [r for r in candidates if r.get("screen") != "version"]
    selected, _ = review_order(concrete or candidates)
    substantive = [r for r in selected if assessment(r)]
    if substantive and any(emission_row(r) for r in selected):
        # Pair a disputed mean with its own measurement block, not an unrelated outlet.
        disputed = {(e["code"], e["ids"][-1]) for r in substantive
                    if r.get("kind") == "series_mean" for e in r["evidence"] if e.get("ids")}
        linked = [r for r in candidates if r.get("screen") == "reported_limit" and not assessment(r)
                  and any((e["code"], e["ids"][-1]) in disputed for e in r["evidence"] if e.get("ids"))]
        selected = substantive + linked[:1]
    elif any(r["category"] == "materials" for r in substantive):
        # Do not fill spare slots with ordinary arithmetic when a concrete risk is known.
        selected = substantive
    elif any(emission_row(r) for r in selected):
        selected = [r for r in selected if assessment(r) or emission_row(r)]
    version_only = bool(selected) and all(r.get("screen") == "version" for r in selected)
    if selected:
        chosen = selected[:3]
        plan["findings"] = [
            dict(
                id=r["id"], text=r["text"], pages=sorted({e["page"] for e in r["evidence"]}),
                focus="待核疑点" if assessment(r) else "抽查依据",
            )
            for r in chosen
        ]
        lead = assessment(chosen[0])
        if version_only:
            plan.update(focus="只确认材料中引用的标准，适用版本待核",
                        next_step="请提供适用时点、标准原文与修改单，暂不能判断是否达标。")
        elif lead:
            plan.update(focus=LEVELS[lead[0]], next_step=lead[1])
        elif emission_row(chosen[0]):
            plan.update(focus="仅限所列排口和时段，不能据此判断当前排放",
                        next_step="请核实适用标准、许可要求和近期满负荷监测资料。")
        else:
            plan.update(focus="仅核对所列数据，不能据此排除其他风险", next_step=project.get("action", ""))
    work = []
    if len(docs) > 1:
        work.append("逐份核对同项目原档与变更")
    if not selected or any(r["category"] == "graph" for r in rows):
        work.append("工程核算专家复查图谱和计算依据")
    if version_only:
        work.append("标准专家核对引用版本、实施时间与修改单")
    elif emission_focus(question) or any(emission_row(r) for r in rows):
        work.append("标准专家核对限值适用范围和监测条件")
    plan.update(follow_up=work, reviewable_topics=len(selected))
    return plan


def queue(projects, validate, offset=0, limit=5):
    if type(offset) is not int or offset < 0:
        raise ValueError("分页起点无效")
    pending = []
    unconfirmed = []
    for p in projects:
        audit = p["audit"]
        key = audit["key"]
        if not p["company"] or not p["project"]:
            unconfirmed.append(key)
            continue
        candidates = [
            (match[0], i, r, match[1]) for i, r in enumerate(audit["findings"]) if (match := assessment(r))
        ]
        candidates.sort(key=lambda entry: (entry[0], _specificity(entry[2]), entry[1]))
        pending.append((candidates[0][0] if candidates else 4, p, candidates))
    # A tie is not broken by number of alerts. Priority attaches to a project and issue.
    pending.sort(key=lambda x: (x[0], x[1]["company"], x[1]["project"]))
    rows = []
    for rank, p, choices in pending[offset : offset + limit]:
        key = p["audit"]["key"]
        record = dict(
            key=key,
            company=p["company"],
            project=p["project"],
            level=LEVELS[rank],
            action="仅核过所列资料，仍需确认未读页和检查范围。",
            reason="暂未检出可排序的具体差异。",
            pages=[],
        )
        if choices:
            _, _, row, action = choices[0]
            proof = validate(key, row["id"])
            if (
                proof.get("status") in ("拒绝", None)
                or proof.get("text") != row["text"]
                or any(proof.get("checks", {}).get(k) is not True for k in ("version", "quote", "scope"))
                or False in proof["checks"].values()
            ):
                raise ValueError("待办依据发生变化，请先重建核查结果")
            record.update(
                id=row["id"],
                issue=issue_id(row),
                reason=row["text"],
                action=action,
                pages=[
                    dict(code=c, page=n) for c, n in sorted({(e["code"], e["page"]) for e in row["evidence"]})
                ],
                verification=proof["status"],
            )
        rows.append(record)
    return dict(
        projects=len(projects),
        companies=len({p["company"] for _, p, _ in pending}),
        unassigned=len(unconfirmed),
        levels=dict(Counter(LEVELS[i] for i, _, _ in pending)),
        items=rows,
        next_offset=offset + limit if offset + limit < len(pending) else None,
        boundary="只排授权项目各自最需跟进的一项。同级不分先后。缺件、未读不升级为高风险。不得认定企业违规或全面达标。",
    )


def history(project, docs, offset=0):
    if type(offset) is not int or offset < 0:
        raise ValueError("分页起点无效")
    audit = project["audit"]
    changes = audit.get("tracking", [])
    stages = {k: [] for k in STAGES}
    stages["unknown"] = []
    for d in sorted(docs, key=lambda d: (str(d.get("year") or "9999"), d.get("added", 0))):
        stages[d["stage"]].append(
            dict(
                code=d["code"],
                kind=d["kind"],
                year=d["year"],
                phase=d["phase"],
                received=d.get("added"),
                anchors=d.get("identity_ids", [])[:2],
            )
        )
    rows = []
    primary, more = review_order(audit["findings"])
    for r in primary + more:
        links = {e["code"] for e in r["evidence"]}
        if len(links) > 1 or assessment(r):
            rows.append(
                dict(
                    id=r["id"],
                    issue=issue_id(r),
                    text=r["text"],
                    sources=[
                        dict(code=e["code"], page=e["page"], role=e.get("role", ""))
                        for e in r["evidence"][:5]
                    ],
                )
            )
    rows.sort(key=lambda r: len({e["code"] for e in r["sources"]}) < 2)
    return dict(
        key=audit["key"],
        timeline={STAGES.get(k, "待归属"): values for k, values in stages.items()},
        findings=rows[offset : offset + 5],
        total=len(rows),
        next_offset=offset + 5 if offset + 5 < len(rows) else None,
        changes=dict(Counter(c["state"] for c in changes)),
        boundary="按独立文件列阶段，附件须另核。采购不代表已投用，转引不代表实测。变化需再查审批，账差不说明主观意图。",
    )
