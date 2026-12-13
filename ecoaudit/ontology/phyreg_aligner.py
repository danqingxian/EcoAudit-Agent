"""PhyReg-Onto: rank associations, then diagnose anchored claims without erasing them."""
from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import math
import re

from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.reason.ledger import Ledger, ScopeBridgeAssumption


def score_alignment(identity: float, constraints: list[dict], *, q_min=.6, identity_min=.8,
                    beta=.15, eta=.25, delta=1., identity_sufficient=True) -> dict:
    """Each applicable constraint contributes its own tolerance-normalized Huber loss."""
    if not (0 <= identity <= 1 and 0 <= q_min <= 1 and 0 <= identity_min <= 1
            and beta >= 0 and eta >= 0 and delta > 0 and all(map(math.isfinite, (beta, eta, delta)))):
        raise ValueError("排序参数越界")
    total = observed = loss = 0.
    rows = []
    for item in constraints:
        if item.get("status") == "not_applicable":
            continue
        w, tol = item.get("weight", 1), item.get("tolerance", 1)
        if w < 0 or tol <= 0 or not math.isfinite(tol) or not math.isfinite(w):
            raise ValueError("约束权重须非负，容差须为正")
        total += w
        a, b = item.get("lhs"), item.get("rhs")
        row = {**item, "residual": None, "loss": None}
        rows.append(row)
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in (a, b)):
            row.update(lhs=None, rhs=None)
            continue
        diff = a-b
        raw = {"eq": abs(diff), "ge": max(0., -diff), "le": max(0., diff)}[item.get("op", "eq")]
        r = raw / tol
        rho = r*r/2 if r <= delta else delta*(r-delta/2)
        if not math.isfinite(rho):
            raise ValueError("约束残差越界")
        observed += w
        loss += w * rho
        row.update(residual=round(r, 7), loss=round(rho, 7))
    q = observed / total if total else 0.
    robust = loss / observed if observed else None
    score = identity - beta*q*robust - eta*(1-q) if observed else identity
    reason = []
    if not identity_sufficient or identity < identity_min:
        reason.append("需补设施身份或拓扑依据")
    if not observed or q < q_min:
        reason.append("无可算约束" if not observed else "可算约束覆盖不足")
    if any((r["residual"] or 0) > 1 for r in rows):
        reason.append("保留超差原件供复核")
    return dict(identity=round(identity, 6), q=round(q, 6), score=round(score, 6),
                robust_loss=round(robust, 6) if observed else None, residuals=rows,
                status="candidate" if reason else "auto", reason="，".join(reason) or "身份和数值证据充分")


def _route_checks(ledger):
    """Keep local consistency as a feature, never proof of cross-stage identity."""
    by_var = {r["var"]: r for r in ledger.lifecycle["observations"]}
    result = defaultdict(list)
    for check in ledger.checks():
        rows = [by_var[k] for k in check["variables"]]
        locations = {outlet for r in rows for outlet in
                     ([r["outlet_or_facility"]] if r["outlet_or_facility"] else r.get("candidate_outlets", []))}
        if len(locations) != 1:
            continue
        c = ledger.constraints[check["id"]]
        result[rows[0]["document"], next(iter(locations))].append(dict(
            id=c.id, op=c.kind, lhs=check["lhs"], rhs=check["rhs"], status=check["status"],
            tolerance=max(abs(check["rhs"] or 0)*max(c.rtol, .01), 1e-6), weight=.5,
            basis="within_stage", ids=list(dict.fromkeys(i for r in rows for i in r["ids"]))))
    return result


def _diagram(g, route):
    code = route["document"]
    src, dst = "process:"+code+":"+route["process"], "outlet:"+code+":"+route["outlet"]
    return any(e["relation"] == "diagram_route" for e in g.get_edge_data(src, dst, default={}).values())


def _aliases(g):
    """Only applied, directly attested synonyms in one of the paired documents."""
    synonyms = defaultdict(list)
    for a, b, edge in g.edges(data=True):
        if edge.get("relation") != "SYNONYM" or edge.get("decision") not in ("auto", "approved"):
            continue
        left, right = g.nodes[a], g.nodes[b]
        if left.get("document") == right.get("document") and left.get("label") and right.get("label"):
            key = (left["document"], frozenset((left["label"], right["label"])))
            synonyms[key].extend(edge.get("ids", []))
    return synonyms


def align_graph(g, *, q_min=.6, identity_min=.8) -> list[dict]:
    """One ranking per source route. Shared identifiers alone cannot promote a candidate."""
    ledger = compile_ledger(g)
    checks = _route_checks(ledger)
    aliases = _aliases(g)
    routes = [r for r in ledger.lifecycle["topology"] if r["status"] == "observed"]
    candidates = defaultdict(list)
    for a, b in combinations(routes, 2):
        if a["stage"] == b["stage"] or not a["process"] or not b["process"]:
            continue
        labels = frozenset((a["process"], b["process"]))
        alias_ids = [key for r in (a, b) for key in aliases.get((r["document"], labels), [])]
        process = a["process"] == b["process"] or bool(alias_ids)
        outlet = bool(a["outlet"] and a["outlet"] == b["outlet"])
        facility = bool(a["facility"] and a["facility"] == b["facility"])
        if not (process or facility):
            continue
        location = bool(a.get("location") and a["location"] == b.get("location"))
        diagram = _diagram(g, a) and _diagram(g, b)
        features = dict(process=process, synonym=bool(alias_ids), outlet=outlet, facility=facility,
                        location=location, diagram=diagram)
        identity = .35*process + .25*outlet + .30*facility + .05*location + .05*diagram
        flow_a, flow_b = a.get("airflow_m3_h"), b.get("airflow_m3_h")
        constraints = []
        if flow_a is not None or flow_b is not None:
            constraints.append(dict(id="airflow", unit="m³/h", lhs=flow_a, rhs=flow_b,
                                    tolerance=max(abs(flow_a or flow_b or 0)*.05, 1e-6),
                                    basis="cross_stage", weight=1.))
        for row in (a, b):
            constraints.extend(checks[row["document"], row["outlet"]])
        confirmed = process and outlet and facility and None not in (flow_a, flow_b)
        result = score_alignment(identity, constraints, q_min=q_min, identity_min=identity_min,
                                 identity_sufficient=confirmed)
        key = (a["document"], a["process"], a["outlet"], a["facility"], b["document"])
        candidates[key].append(dict(left=f"outlet:{a['document']}:{a['outlet']}",
                                    right=f"outlet:{b['document']}:{b['outlet']}",
                                    documents=[a["document"], b["document"]], process=a["process"],
                                    outlet=a["outlet"], target_outlet=b["outlet"], features=features,
                                    left_facility=a["facility"], right_facility=b["facility"],
                                    ids=list(dict.fromkeys(a["ids"] + b["ids"] + alias_ids)), **result))
    ranked = []
    for matches in candidates.values():
        matches.sort(key=lambda r: (r["status"] == "auto", r["score"]), reverse=True)
        multiple = sum(r["status"] == "auto" for r in matches) > 1
        for i, item in enumerate(matches, 1):
            if multiple and item["status"] == "auto":
                item.update(status="candidate", reason="多个设施并列待核")
            ranked.append(dict(item, rank=i))
    return ranked


def _ranks(ledger, diagnoses):
    items = []
    for rank, diagnosis in enumerate(diagnoses, 1):
        members = []
        for comp in diagnosis["faulty"]:
            h = ledger.hypothesis(comp)
            kind = type(h).__name__ if h else ("TableError" if comp.startswith("表") else "SoftConstraint")
            ids = list(h.evidence) if h else []
            members.append(dict(kind=kind, component=comp,
                                ids=[key.partition("#")[0] for key in ids],
                                prior=ledger.components()[comp], reason=ledger._comp_desc(comp)))
        items.append(dict(rank=rank, kind=members[0]["kind"] if len(members) == 1 else "Combined",
                          cost=diagnosis["cost"], members=members))
    return items


def diagnose_ledger(ledger, index=None):
    """No link relaxation for existing hard checks. Return review hypotheses, not verdicts."""
    conflicts = []
    for row in ledger.checks():
        if row["status"] != "conflict":
            continue
        citations = []
        for claim in ledger.claims.values():
            if claim.var not in row["variables"]:
                continue
            for citation in claim.citations:
                # Legacy builders append #<parameter> when a single line supplies multiple facts.
                aid = citation.asset_id.partition("#")[0]
                if index is not None:
                    asset = index.get(aid)
                    if not asset or asset.page != citation.page:
                        raise ValueError("诊断原件缺失或页码不同")
                citations.append(dict(asset_id=aid, page=citation.page, value=claim.value,
                                      var=claim.var, unit=ledger.vars[claim.var].unit))
        conflicts.append(dict(row, citations=citations))
    ranked = []
    for sub in ledger.clusters():
        report = sub._diagnose_one()
        if not report["consistent"]:
            ranked.extend(dict(item, cluster=sub.name(), symptoms=[s["id"] for s in report["symptoms"]])
                          for item in _ranks(sub, report["diagnoses"]))
    return dict(project=ledger.code, conflicts=conflicts, rankings=ranked,
                note="成本仅用于候选排序，算式冲突需回查口径和填报，不能据此认定原件错误。")


def _comparison_view(project, pair, support):
    """Two numeric anchors plus a *hypothetical* same-basis equation. No writes to the source graph."""
    ledger = Ledger(project)
    for name, row in zip(("left", "right"), pair):
        ledger.var(name, row["document"]+" 合计", row["unit"])
        ledger.vars[name].address = dict(project=project, stage=row["stage"], document=row["document"],
                                         metric=row["field"], scope=row["scope"])
        ledger.observe(name, row["value"], row["asset_id"], row["page"], "text")
    # Distinct stages justify a low-prior alternative. Context must be an additional
    # source anchor, not the numerical difference or a residual-dependent cost.
    reason = "文件阶段不同，需核实设计版本及统计口径"
    if support:
        reason = "转引设计方案支持口径或版本差异，尚缺实测或运行台账"
    hypothesis = ScopeBridgeAssumption(tuple([r["asset_id"] for r in pair] + support),
                                       reason, .18 if support else .015)
    ledger.relate_scope("scope_bridge", "left", "right", hypothesis)
    return _ranks(ledger, ledger._diagnose_one()["diagnoses"])


def _context(g, row, index):
    """Withhold the preceding source line until replay. This is not independent validation."""
    if index is None:
        return []
    key = row["asset_id"]
    code = row["document"]
    match = re.fullmatch(r"(.+_TXT_L)(\d+)", key)
    if not match or index.project_code != code or index.source_sha256 != g.nodes["doc:"+code]["sha256"]:
        return []
    prev = match[1] + str(int(match[2])-1).zfill(len(match[2]))
    line = index.get(prev)
    source = index.get(key)
    marker = f"anchor:{code}:{prev}"
    if (not line or not source or line.page != source.page or marker not in g
            or prev not in row["ids"] or g.nodes[marker]["text"] != line.text
            or source.text != g.nodes[f"anchor:{code}:{key}"]["text"]):
        return []
    tail = re.split(r"[。；;！!?？]", line.text)[-1]
    if re.search(r"(?:根据|转引|引用|按|参照).{0,50}(?:设计方案|设计文件|设计参数|环评设计)", tail):
        return [prev]
    return []


def diagnose_graph(g, indexes):
    """Compare only supported project totals; surface incompatible anchors without binding them."""
    ledger = compile_ledger(g)
    project = g.graph["project"]
    records = {}
    for record in ledger.lifecycle["observations"]:
        if record.get("derived", False) or record["field"] != "fill_kg":
            continue
        key = (record["document"], record["value"], record["scope"], record["outlet_or_facility"])
        row = dict(record, asset_id=record["ids"][-1])
        priority = (record["association"] == "project", "_TXT_" in row["asset_id"])
        if key not in records or priority > records[key][0]:
            records[key] = (priority, row)
    comparisons = []
    for (_, a), (_, b) in combinations(records.values(), 2):
        if a["stage"] == b["stage"] or a["unit"] != b["unit"]:
            continue
        order = {"eia": 0, "procurement": 1, "permit": 2, "acceptance": 3}
        pair = sorted((a, b), key=lambda r: order.get(r["stage"], 4))
        if not all(r["association"] == "project" and r["scope"] == "合计" for r in pair):
            if not (any(r["outlet_or_facility"] for r in pair)
                    and any(r["scope"] == "单箱或单级" for r in pair)):
                continue
            reason = "排口列示量与单箱规格缺少共同设施及箱数，不建立等式"
        elif a.get("period") != b.get("period"):
            reason = "统计期间不同，不建立等式"
        else:
            reason = ""
        left, right = [{k: r[k] for k in ("asset_id", "document", "stage", "value", "unit",
                                           "scope", "outlet_or_facility")} for r in pair]
        result = dict(left=left, right=right, before=[], after=[], supplementary_ids=[])
        if reason:
            result.update(status="incomparable", reason=reason)
        elif left["value"] == right["value"]:
            result.update(status="consistent", reason="两份项目合计记载相同")
        else:
            before = _comparison_view(project, pair, [])
            support = [k for r in pair for k in _context(g, r, indexes.get(r["document"]))]
            after = _comparison_view(project, pair, support) if support else before
            result.update(status="review", before=before, after=after, supplementary_ids=support,
                          reason="跨阶段项目合计仅作待核对照，不认定同设施或实际变动")
        comparisons.append(result)
    return dict(project=project, comparisons=comparisons, checks=ledger.checks(),
                preserved_claims=len(ledger.claims), preserved_ids=sorted({
                    x.asset_id for c in ledger.claims.values() for x in c.citations}))
