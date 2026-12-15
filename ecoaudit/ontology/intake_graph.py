"""Turn trusted, revision-bound intake observations into graph operators and replayable checks.

The caller supplies a single authorized project. No file paths, scenario parameters or
model candidates enter the graph through the question. A diagnostic comparison is
provisional and never licenses a change to the underlying observations.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from copy import deepcopy
from itertools import combinations

from ecoaudit.core.domain_registry import digest
from ecoaudit.core.units import number
from ecoaudit.ontology.graph_store import _materialize, compile_ledger, summary
from ecoaudit.ontology.phyreg_aligner import _ranks
from ecoaudit.parser.carbon_balance import carbon_balances
from ecoaudit.parser.relation_reader import observations as series_observations
from ecoaudit.parser.table_learning import observations as table_observations
from ecoaudit.reason import series_checks
from ecoaudit.reason.ledger import Ledger, ScopeBridgeAssumption
from ecoaudit.reason.lifecycle import LABEL, STAGES, _key, _links
from ecoaudit.reason.supported_scenario import engineering_inputs, simulate_bound
from ecoaudit.reason.topology import extract_topology
from ecoaudit.reconcile import period_sources, statistical_basis

_SINGLE = re.compile("单箱|单级|分级|第?[一二三]级活性炭箱|单装置|每箱|最小|下限|最少")
_FIELDS = {"removal_kg_y": "removed_kg_y", "cycles": "times_per_year"}
_LABELS = {
    **LABEL,
    "annual_kg": "年用炭量",
    "trial_kg": "调试期间产生量",
    "max_times_per_year": "年更换上限",
}


def _observation(doc, idx, fact, positions):
    row = deepcopy(fact)
    ids = list(dict.fromkeys(row["ids"]))
    if (
        not ids
        or any(not idx.exists(aid) for aid in ids)
        or not any(idx.get(aid).page == row["page"] for aid in ids)
    ):
        raise ValueError("项目核查引用了不属于本版原件的证据或页码")
    number(row["value"])
    stage, code = doc["stage"], idx.project_code
    role = row["role"]
    metric = _FIELDS.get(row["field"], row["field"])
    device = row.get("facility") or ""
    outlet = row.get("outlet") or ""
    if device.startswith("DA"):
        if outlet and device != outlet:
            raise ValueError("同条事实关联不同排口")
        device, outlet = "", device
    parts = period_sources(idx, ids, positions)
    period = statistical_basis(parts)
    period_ids = [a["asset_id"] for a in parts if a["asset_id"] not in ids]
    scope = row.get("scope", "")
    subject = device or outlet
    # Preserve the source scope verbatim. A single filter bed, the assembly and
    # the whole project are never made synonymous by a numeric match.
    process = (
        scope.split(" · ")[0]
        if (
            not device and "series_group" not in row
            and (row.get("outlet_ids") or re.search(r"厂房|工序|设施|生产线", scope))
        )
        else ""
    )
    nature = role
    address = dict(
        project=doc["project"] or code,
        document=code,
        sha256=idx.source_sha256,
        stage=stage,
        phase=doc.get("phase", ""),
        line=None,
        process=[process] if process else [],
        facility=device,
        outlet=outlet,
        subject=subject,
        metric=metric,
        unit=row["unit"],
        scope=scope,
        role=role,
        nature=nature,
        shared=False,
        period=period,
        derived=bool(row.get("derived")),
        passage=ids[-1],
    )
    if row.get("balance"):
        address["balance"] = row["balance"]
    if "series_group" in row:
        # One physical cell can participate in a mean and an instantaneous rate.
        # Keep each binding independent without manufacturing a second anchor.
        address.update(series_group=row["series_group"], series_index=row["series_index"])
    row.update(
        ids=ids,
        period=period,
        period_ids=period_ids,
        field=metric,
        document=code,
        stage=stage,
        address=address,
        var=_key(address),
        facility=device,
        outlet=outlet,
        association="explicit" if subject else ("project" if scope == "合计" else "unassigned"),
        candidate_outlets=[],
        nature=nature,
        outlet_or_facility=subject,
        derived=address["derived"],
        label=" ".join((subject or process or scope, _LABELS.get(metric, metric))),
    )
    return row


def _inputs(documents, indexes):
    from ecoaudit.intake import reason

    if (
        not documents
        or len(documents) != len({d["code"] for d in documents})
        or len(documents) != len({d["sha256"] for d in documents})
    ):
        raise ValueError("请提供不重复的项目原件")
    if any(reason(a, b) for a, b in combinations(documents, 2)):
        raise ValueError("项目主体、分期或项目代码不一致")
    parsed = dict(
        project=documents[0]["project"] or documents[0]["code"],
        project_evidence={},
        observations=[],
        topology=[],
        stages=[],
        links=[],
    )
    items = []
    stage_count = Counter("log" if d.get("kind") == "运行记录" else d["stage"] for d in documents)
    for doc in documents:
        code, stage = doc["code"], doc["stage"]
        idx = indexes[code]
        if (
            not re.fullmatch("[a-fA-F0-9]{64}", doc["sha256"] or "")
            or idx.project_code != code
            or idx.source_sha256 != doc["sha256"]
        ):
            raise ValueError("核查索引与授权版本不符")
        if stage not in STAGES and stage != "unknown":
            raise ValueError("未知项目阶段")
        items.append((stage, idx))
        parsed["project_evidence"][code] = doc.get("identity_ids", [])
        cover = dict(
            phase=doc.get("phase", ""),
            document_kind=doc.get("kind", ""),
            ids=doc.get("identity_ids", []),
        )
        parsed["stages"].append(dict(documents=[dict(code=code, cover=cover)]))
        positions = {a.asset_id: i for i, a in enumerate(idx.assets)}
        routes = [dict(edge, document=code, stage=stage) for edge in extract_topology(idx)]
        parsed["topology"].extend(routes)
        seen = set()
        facts = [f for f in doc["facts"] if "series_group" not in f]
        if stage == "eia":
            facts = carbon_balances(idx, facts)
            facts.extend(engineering_inputs(idx))
        facts.extend(table_observations(doc, idx))
        series = list(series_observations(doc, idx))
        series_checks.attach_limits(doc, idx, series)
        facts.extend(series)
        for f in facts:
            if "待核" in f["role"] and f["role"] != "验收记载待核":
                continue
            row = _observation(doc, idx, f, positions)
            if f.get("single_assembly"):
                bucket = "log" if doc.get("kind") == "运行记录" else stage
                row["assembly_stage"] = bucket if stage_count[bucket] == 1 else ""
                row["document_year"] = doc.get("year")
            parsed["observations"].append(row)
            addr = row["address"]
            key = (addr["facility"], addr["outlet"], tuple(addr["process"]))
            if not any(key) or key in seen:
                continue
            seen.add(key)
            parsed["topology"].append(
                dict(
                    document=code,
                    stage=stage,
                    facility=addr["facility"],
                    outlet=addr["outlet"],
                    process="".join(addr["process"]),
                    status="inferred",
                    ids=list(dict.fromkeys(row["ids"] + list(row.get("outlet_ids", [])))),
                )
            )
    parsed["links"] = list(_links(parsed["topology"]))
    return items, parsed


def _unique(rows):
    """Do not select an arbitrary reading when the claimed values disagree."""
    if len({(r["value"], r["unit"]) for r in rows}) == 1:
        return rows[0]


def _rule(name, label, lhs, bindings, op="eq"):
    rule = dict(
        id=name,
        type="SUM_BALANCE" if op == "eq" else "RATIO_CAPACITY_BOUND",
        lhs=lhs,
        rhs="target",
        label=label,
        op=op,
        rtol=0,
        atol=1e-8,
    )
    variables = {k: v["var"] for k, v in bindings.items()}
    if len(set(variables.values())) != len(variables):
        raise ValueError("算式两端不可引用同一条填报")
    return name + "_" + digest(variables)[:16], rule, variables


def _groups(rows):
    tagged = defaultdict(list)
    totals = defaultdict(list)
    for r in rows:
        addr = r["address"]
        if any(len(x) > 1 for x in addr["period"]):
            continue
        if r["field"] == "waste_kg_y" and r["scope"] == "合计" and not r["outlet_or_facility"]:
            totals[r["document"]].append(r)
        if r["nature"] != "环评设计" or r["stage"] != "eia":
            continue
        # Period and scope are separate from page number. Keep co-located
        # numbers from two different process rows on the same page apart.
        subject = r["outlet_or_facility"] or "".join(addr["process"])
        if not subject:
            continue
        k = (
            r["document"],
            subject,
            addr["outlet"],
            tuple(addr["process"]),
            r["period"],
            r.get("balance"),
        )
        tagged[k].append(r)
    return tagged, totals


def _registers(rows):
    # A single entry in each register may be compared as reported. The waste
    # code cannot identify an outlet, a treatment line or a particular batch.
    pairs = defaultdict(lambda: defaultdict(list))
    for row in rows:
        if row.get("register") and not any(len(x) > 1 for x in row["period"]):
            key = (row["document"], row["page"], row["period"], row["waste_code"])
            pairs[key][row["register"]].append(row)
    for (*_, code), registers in pairs.items():
        if len(registers["固废表"]) == len(registers["危废表"]) == 1:
            a, b = registers["固废表"][0], registers["危废表"][0]
            if a["table"] != b["table"]:
                yield _rule(
                    "register",
                    f"第{a['page']}页表{a['table']}与表{b['table']} 废活性炭（{code}）年产生量记载对照（未关联具体排口）",
                    "x",
                    dict(x=a, target=b),
                )


def _contracts(rows):
    """Report the difference between two claims. Do not grant operational status to a contract."""
    groups = defaultdict(lambda: defaultdict(list))
    for r in rows:
        stage = r.get("assembly_stage")
        if (
            not stage
            or r["field"] != "fill_kg"
            or r["unit"] != "kg"
            or r["derived"]
            or not r["facility"]
            or any(len(p) > 1 for p in r["period"])
        ):
            continue
        groups[r["facility"], r["address"]["phase"]][stage].append(r)
    for (facility, _), group in groups.items():
        for start, end in [("eia", "procurement"), ("procurement", "log")]:
            if len(group[start]) != 1 or len(group[end]) != 1:
                continue
            a, b = group[start][0], group[end][0]
            if a["outlet"] and b["outlet"] and a["outlet"] != b["outlet"]:
                continue
            later = int(b["scope"][:4]) if end == "log" else b["document_year"]
            if a["document_year"] and later and a["document_year"] > later:
                continue
            yield _rule("procurement", facility + " 整套单次装填量记载核对", "x", dict(x=a, target=b))


def _mapped(rows):
    by_row = defaultdict(dict)
    for r in rows:
        if not r.get("column_role"):
            continue
        group = r["document"], r["page"], *r["column_group"]
        by_row[group][r["column_role"]] = r
    for (_, page, table, line), b in by_row.items():
        first = next(iter(b.values()))
        label = f"第{page}页表{table}中 {first['column_subject']}"
        if set(b) == {"fill", "times", "annual"}:
            yield _rule(
                "box_fresh",
                label + " 单箱或单行年用炭量（不合并其他行）",
                "m*n",
                dict(m=b["fill"], n=b["times"], target=b["annual"]),
            )
        elif set(b) == {"batch_generated", "batch_handled", "stored"}:
            yield _rule(
                "waste_stock",
                label + f"（{first['column_note']}）",
                "x+z",
                dict(x=b["batch_handled"], z=b["stored"], target=b["batch_generated"]),
            )
        elif set(b) == {"batch_generated", "batch_handled"}:
            yield _rule(
                "waste_columns",
                label + f"（{first['column_note']}）表列产生量与处置量",
                "x",
                dict(x=b["batch_generated"], target=b["batch_handled"]),
            )
        elif set(b) == {"generated", "disposed"}:
            yield _rule(
                "waste_columns",
                label + " 表列产生量与处置量",
                "x",
                dict(x=b["generated"], target=b["disposed"]),
            )


def _bind(rows, domain, key_for):
    yield from series_checks.bindings(rows, _rule)
    rows = [r for r in rows if "series_group" not in r]
    yield from _mapped(rows)
    rows = [r for r in rows if not r.get("column_role")]
    yield from _registers(rows)
    yield from _contracts(rows)
    groups, totals = _groups(rows)
    parts = defaultdict(dict)
    for (code, subject, outlet, process, period, balance), group in groups.items():
        fields = defaultdict(list)
        for r in group:
            fields[r["field"]].append(r)
        n = _unique(fields["times_per_year"])
        fresh = _unique(fields["annual_kg"])
        removed = _unique(fields["removed_kg_y"])
        ratio = _unique(fields["ratio"])
        waste = _unique(fields["waste_kg_y"])
        mass_rows = [r for r in fields["fill_kg"] if not _SINGLE.search(r["scope"])]
        if len(mass_rows) < len(fields["fill_kg"]):
            mass_rows = [r for r in mass_rows if r["scope"] in ("整套", "合计", "总装填量")]
        mass = _unique(mass_rows)
        # Only two explicit descriptions of the same facility with matching
        # roles and periods support a hard within-document comparison.
        if not mass and re.fullmatch(r"(?:TA|AC|FA)\d+", subject):
            repeated = defaultdict(dict)
            for r in mass_rows:
                if r["scope"] in ("整套", "单次", "一次装填"):
                    repeated[r["scope"]].setdefault(r["value"], r)
            for measurements in repeated.values():
                if len(measurements) == 2:
                    a, b = measurements.values()
                    if a["page"] != b["page"] and a["unit"] == b["unit"] and a["var"] != b["var"]:
                        yield _rule("repeat", subject + " 同口径装填量", "x", dict(x=a, target=b))
        if waste and not balance:
            parts[code, waste["page"], period].setdefault(subject, []).append(waste)
        if balance and fresh and waste and removed and not mass:
            yield _rule(
                "waste_sum",
                f"第{waste['page']}页 废活性炭年产生量（本段所列年更换量加吸附量）",
                "x+y",
                dict(x=fresh, y=removed, target=waste),
            )
        if mass and n:
            if fresh:
                yield _rule("fresh", subject + " 年用炭量", "m*n", dict(m=mass, n=n, target=fresh))
            if removed and waste:
                yield _rule(
                    "spent",
                    (f"第{mass['page']}页" if balance else "")
                    + subject
                    + " 废活性炭年产生量"
                    + ("（仅复算本段，未关联排口）" if balance else ""),
                    "m*n+r",
                    dict(m=mass, n=n, r=removed, target=waste),
                )
            if ratio and removed and 0 < ratio["value"] <= 1 and re.fullmatch(r"(?:TA|DA|AC|FA)\d+", subject):
                yield _rule(
                    "capacity",
                    subject + " 设计年吸附容量",
                    "m*n*s",
                    dict(m=mass, n=n, s=ratio, target=removed),
                    "ge",
                )
        else:
            lower = _unique([r for r in fields["fill_kg"] if "最小装填量" in r["scope"]])
            if (
                lower
                and n
                and waste
                and "表列" in waste["scope"]
                and lower["page"] == n["page"] == waste["page"]
            ):
                yield _rule(
                    "minimum",
                    subject + " 最小装填量折算与表列量核对（非实测）",
                    "m*n",
                    dict(m=lower, n=n, target=waste),
                )
    for (code, page, period), values in parts.items():
        total = _unique([r for r in totals[code] if r["page"] == page and r["period"] == period])
        if not total or not 2 <= len(values) <= 24 or any(len(v) != 1 for v in values.values()):
            continue
        rows_by_scope = [v[0] for v in values.values()]
        # Require a common table or a single text breakdown, never a sum of
        # different tables sharing a physical page or of TA and DA aliases.
        kinds = {
            ("text" if "_TXT_" in r["ids"][-1] else r["ids"][-1].rsplit("_R", 1)[0])
            for r in [*rows_by_scope, total]
        }
        if len(kinds) != 1:
            continue
        fields = {f"x{i}": r for i, r in enumerate(rows_by_scope)}
        yield _rule("sum", "废活性炭分项合计", "+".join(fields), dict(fields, target=total))
    # Compare a quoted EIA total only. Trial, measured and projected annual
    # generation may refer to a different operating period.
    design_docs = {r["document"] for r in rows if r["stage"] == "eia"}
    if len(design_docs) == 1:
        total = _unique([r for r in totals[next(iter(design_docs))] if r["role"] == "环评设计"])
        for q in rows:
            if (
                total
                and q["stage"] == "acceptance"
                and q["role"] == "环评转引"
                and q["field"] == "waste_kg_y"
                and q["unit"] == total["unit"]
                and not q["outlet_or_facility"]
            ):
                yield _rule("quote", "验收中转引的环评废炭总量（非实测）", "x", dict(x=total, target=q))


def _evidence(row):
    return dict(
        code=row["document"],
        page=row["page"],
        ids=row["ids"],
        field=row["field"],
        value=row["value"],
        unit=row["unit"],
        role=row["role"],
        scope=row["scope"],
        facility=row["facility"],
        outlet=row.get("outlet", ""),
    )


def _result(ledger, by_var):
    for c in ledger.checks():
        spec = ledger.constraints[c["id"]].spec
        rule, bindings = spec["rule"], spec["bindings"]
        if rule["id"] in series_checks.KINDS:
            # Snapshot edge order may differ from arithmetic operand order.
            ordered = [bindings[f"x{i}"] for i in range(len(bindings) - 1)] + [bindings["target"]]
            rows = [by_var[vid] for vid in ordered]
            yield series_checks.finding(c, rows, _evidence)
            if "report_limit" in rows[-1] and c["status"] != "unknown":
                yield series_checks.limit_finding(c, rows, _evidence)
            continue
        names = re.findall("[a-z][a-z0-9]*", rule["lhs"])
        rows = [by_var[bindings[k]] for k in names + ["target"]]
        evidence = [_evidence(r) for r in rows]
        formula = re.sub("[a-z][a-z0-9]*", lambda m, names=names: f"e{names.index(m[0]) + 1}", rule["lhs"])
        caption = re.sub(
            "[a-z][a-z0-9]*",
            lambda m, bindings=bindings: f"{by_var[bindings[m[0]]]['value']:.12g}",
            rule["lhs"],
        )
        caption = caption.replace("*", " × ").replace("+", " + ")
        unit = rows[-1]["unit"]
        result = dict(
            id=c["id"],
            kind=rule["id"],
            status=c["status"],
            evidence=evidence,
            expected=c["rhs"],
            op=rule["op"],
        )
        if c["status"] == "unknown":
            result["text"] = c["label"] + "单位或数值存在歧义，需复核。"
        else:
            note = "一致" if c["status"] == "consistent" else "不一致"
            if rule["op"] == "ge":
                note = "达到目标" if c["status"] == "consistent" else "低于目标"
            result["text"] = (
                f"{c['label']}，{caption} = {c['lhs']:.12g} {unit}，"
                f"原件对照值 {c['rhs']:.12g} {unit}，{note}。"
            )
            if rule["id"] == "register":
                result["text"] = (
                    f"{c['label']}，两表分别为 {c['lhs']:.12g} 和 {c['rhs']:.12g} {unit}，{note}。"
                )
            if rule["id"] == "waste_stock":
                handled, stored, generated = rows
                result["text"] = (
                    f"{c['label']}，表列处置量 {handled['value']:.12g} kg 加暂存量 {stored['value']:.12g} kg，"
                    f"合计 {c['lhs']:.12g} kg，与产生量 {generated['value']:.12g} kg 数值{note}。"
                    "仅按表注复算，统计期须与正文核对。暂存量可能含期初存量，不能直接认定漏报。"
                )
                if c["status"] == "conflict":
                    result["status"] = "needs_evidence"
            if rule["id"] == "waste_columns":
                result["text"] = (
                    f"{c['label']}分别为 {c['lhs']:.12g}、{c['rhs']:.12g} {unit}，数值{note}。"
                    "仅核本行记载，需结合期初期末库存与转移联单核实实际去向。"
                )
                if c["status"] == "conflict":
                    result["status"] = "needs_evidence"
            if rule["id"] == "procurement":
                left, right = rows
                date = right["scope"] if right["role"] == "运行记录" else ""
                result["text"] = (
                    f"{c['label']}，{left['role']}第{left['page']}页 {c['lhs']:.12g} kg，"
                    f"{date}{right['role']}第{right['page']}页 {c['rhs']:.12g} kg，记载{note}。"
                    "采购要求不能证明到货或实际投用。请核对合同版本、到货清单与当次装填称重记录。"
                )
            result["formula"] = dict(expression=formula, result=c["lhs"], values=[r["value"] for r in rows])
        yield result


def _scope_leads(g, rows):
    """A missing location can warrant a question, never a hard equality."""
    groups = defaultdict(dict)
    identified = set()
    for r in rows:
        if r["field"] != "fill_kg" or r["stage"] != "eia" or r["role"] != "环评设计":
            continue
        if r["facility"] or r["outlet"] or r["address"]["process"]:
            identified.add(r["document"])
        if r["scope"] not in {"未注明", "单次", "一次装填"} or r["derived"]:
            continue
        if r["facility"] or r["outlet"] or r["address"]["process"] or r["unit"] != "kg":
            continue
        groups[r["document"], r["period"]].setdefault(r["value"], r)
    for (code, period), values in groups.items():
        if code in identified or len(values) != 2 or any(len(x) > 1 for x in period):
            continue
        left, right = sorted(values.values(), key=lambda r: r["page"])
        if left["page"] == right["page"] or set(left["ids"]) & set(right["ids"]):
            continue
        # Retain the proposal as a lead in the graph. No hard equation or
        # cross-stage scope relation is introduced into the production ledger.
        g.add_edge(
            left["var"],
            right["var"],
            relation="review_scope",
            status="candidate",
            prior=0.08,
            reason="尚未确认单箱、整套及设施对应关系",
        )


def _diagnostics(g, ledger, by_var):
    for a, b, edge in g.edges(data=True):
        if edge.get("relation") != "review_scope":
            continue
        x, y = by_var[a], by_var[b]
        # A separate, provisional two-claim view tests whether both statements
        # could describe one quantity. Never relax an existing hard constraint.
        hypothetical = Ledger("unconfirmed")
        hypothetical.vars = {k: ledger.vars[k] for k in (a, b)}
        hypothetical.claims = {k: c for k, c in ledger.claims.items() if c.var in (a, b)}
        tentative = ScopeBridgeAssumption(tuple(x["ids"] + y["ids"]), edge["reason"], edge["prior"])
        hypothetical.relate(
            "same_scope",
            "两处装填量暂按相同口径比较",
            "左值 = 右值",
            [a, b],
            "eq",
            lambda values, a=a, b=b: (values[a], values[b]),
            rtol=0,
            prior=tentative.prior,
            source=tentative.reason,
        )
        hypothetical.constraints["same_scope"].bridge = tentative
        report = hypothetical._diagnose_one()
        yield dict(
            kind="scope_review",
            status="needs_evidence",
            text=(
                f"第{x['page']}页 {x['value']:g} kg 与第{y['page']}页 {y['value']:g} kg "
                "仅在同一设施、同一装填口径下才构成矛盾。请先补逐箱台账，核对设施编号、总箱数、单箱质量和装填日期。"
            ),
            evidence=[_evidence(x), _evidence(y)],
            hypotheses=_ranks(hypothetical, report["diagnoses"]),
        )
    # Series checks compare already reported readings. Do not offer to infer
    # replacement measurements or expand a hitting-set tree per sample.
    for sub in series_checks.without_series(ledger).clusters():
        # A difference between generation and disposal can be a legitimate inventory movement.
        if all(
            c.spec and c.spec.get("rule", {}).get("id") in ("waste_columns", "waste_stock")
            for c in sub.constraints.values()
        ):
            continue
        if sub.evaluate(frozenset())[0]:
            continue
        report = sub._diagnose_one(max_nodes=300, max_diagnoses=8)
        implicated = {
            v
            for s in report["symptoms"]
            for v in (sub.constraints[s["id"]].vars if s["id"] in sub.constraints else [s["id"][4:]])
        }
        rows = [r for r in ledger.lifecycle["observations"] if r["var"] in implicated]
        yield dict(
            kind="ledger",
            status="conflict",
            text="；".join(s["label"] for s in report["symptoms"])
            + "存在差异。候选原因需复核，不据此更改原件。",
            evidence=[_evidence(r) for r in rows],
            hypotheses=_ranks(sub, report["diagnoses"]),
        )


def compile_review(documents, indexes):
    """Compile current intake bindings. Return an unpersisted graph and its JSON projection."""
    items, parsed = _inputs(documents, indexes)
    graph = _materialize(items, parsed, bind=_bind, pin_review=False)
    _scope_leads(graph, parsed["observations"])
    graph.add_node("intake_review", kind="ReviewPolicy", layer="L4", policy="intake-v1")
    graph.add_edge("project", "intake_review", relation="review", status="observed")
    return graph, review_snapshot(graph)


def review_snapshot(graph):
    """Recompile solely from graph-pinned operands. Never trust model-supplied arithmetic."""
    ledger = compile_ledger(graph)
    rows = ledger.lifecycle["observations"]
    by_var = {r["var"]: r for r in rows}
    from ecoaudit.parser.waste_period import warnings as period_warnings

    checks = list(_result(ledger, by_var)) + list(period_warnings(rows, _evidence))
    diagnostics = list(_diagnostics(graph, ledger, by_var))
    sandbox = simulate_bound(ledger, checks, by_var, _evidence)
    if any(d["kind"] == "scope_review" for d in diagnostics) and not sandbox["plans"]:
        sandbox["reason"] = next(d["text"] for d in diagnostics if d["kind"] == "scope_review")
        sandbox["status"] = "needs_evidence"
        sandbox["missing"].insert(0, "逐箱装填记录及设施对应关系")
    metrics = dict(
        observations=len(rows),
        claims=len(ledger.claims),
        checks=len(checks),
        conflicts=sum(c["status"] == "conflict" for c in checks),
        diagnostics=len(diagnostics),
        layers=summary(graph)["layers"],
        routes=len(ledger.lifecycle["topology"]),
    )
    return dict(metrics=metrics, checks=checks, diagnostics=diagnostics, sandbox=sandbox)
