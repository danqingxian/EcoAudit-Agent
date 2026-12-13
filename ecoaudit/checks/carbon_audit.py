"""核查：活性炭“削减量—用炭量—废炭量”对账 + 参数一致性（策划书 5.1 第 3 跳）。

流程：抽取全部候选参数 → 一致性比对（找出前后矛盾）→ 对每种取值口径分别调用
确定性核算引擎 → 用报告中其他独立数字（废炭量、风险表最大存在量）判断哪个口径自洽
→ 生成疑点卡片 → 过溯源门禁。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ecoaudit.calc.carbon import CarbonScenario, audit_activated_carbon, implied_operating_days, replacement_cycle_days
from ecoaudit.extract.carbon import extract_carbon_params, group, Mention, llm_extract_carbon, merge_dual
from ecoaudit.parser.assets import AssetIndex

KG = json.loads((Path(__file__).parent.parent / "knowledge" / "carbon_params.json").read_text(encoding="utf-8"))


def _distinct(ms: list[Mention], rel_tol=0.01):
    vals: list[tuple[object, list[Mention]]] = []
    for m in ms:
        for i, (v, lst) in enumerate(vals):
            same = (m.value == v) if not isinstance(v, float) else abs(m.value - v) <= rel_tol * max(abs(v), 1e-9)
            if same:
                lst.append(m)
                break
        else:
            vals.append((m.value, [m]))
    return vals


def _consensus(g, key):
    d = _distinct(g.get(key, []))
    if not d:
        return None, []
    d.sort(key=lambda x: -len(x[1]))
    return d[0][0], d[0][1]


def run(idx: AssetIndex, project_code: str | None = None, llm=None) -> dict:
    project_code = project_code or idx.project_code
    mentions = extract_carbon_params(idx)
    dual = None
    if llm is not None:
        llm_ms, st = llm_extract_carbon(idx, llm)
        mentions, agree = merge_dual(mentions, llm_ms)
        dual = {**st, **agree}
    g = group(mentions)

    # 单装置核算不能将两个排气筒的参数拼接。存在显式多对象时交给分设施复核。
    scope_ids = {token.upper() for m in mentions if m.param not in {"days_per_a", "max_storage_t"}
                 for token in re.findall(r"(?<![A-Za-z])DA\d{2,5}(?!\d)", idx.get(m.asset_id).text, re.I)}
    if len(scope_ids) > 1:
        return {"status": "insufficient", "missing": ["分设施参数（涉及 " + "、".join(sorted(scope_ids)) + "）"],
                "dual_extraction": dual, "mentions": [m.to_dict() for m in mentions], "conflicts": {},
                "finding": None}
    conflicts = {}
    for k in ("m_fill_kg", "carbon_type", "s", "n_per_a", "waste_t_per_a", "Q_m3_h", "c_mg_m3", "t_h_d"):
        d = _distinct(g.get(k, []))
        if len(d) > 1:
            conflicts[k] = [{"value": v, "asset_ids": [m.asset_id for m in lst],
                             "contexts": sorted({m.context for m in lst})} for v, lst in d]

    # 排放总表可能还含无组织废气。优先采用明确标注为活性炭吸附量的正文。
    amounts = [m for m in g.get("R_t_per_a", []) if m.value > 0]
    g["R_t_per_a"] = [m for m in amounts if m.context == "text"] or amounts
    R_t, R_ev = _consensus(g, "R_t_per_a")
    s_rep, s_ev = _consensus(g, "s")
    n, n_ev = _consensus(g, "n_per_a")
    c, c_ev = _consensus(g, "c_mg_m3")
    Q, Q_ev = _consensus(g, "Q_m3_h")
    t, t_ev = _consensus(g, "t_h_d")
    waste_t, waste_ev = _consensus(g, "waste_t_per_a")
    days, days_ev = _consensus(g, "days_per_a")
    storage_t, storage_ev = _consensus(g, "max_storage_t")
    fills = _distinct(g.get("m_fill_kg", []))
    missing = [k for k, v in {"削减量R": R_t, "吸附比例s": s_rep, "更换次数n": n,
                               "一次装填量m": fills}.items() if not v]
    if s_rep and not 0 < s_rep <= 1:
        missing.append("有效吸附比例")
    if any(v <= 0 for v, _ in fills):
        missing.append("正的装填量")
    keys = {"n_per_a": "年更换次数", "s": "吸附比例", "R_t_per_a": "削减量"}
    ambiguous = [label for key, label in keys.items() if len(_distinct(g.get(key, []))) > 1]
    if ambiguous or missing:
        return {"status": "insufficient", "missing": missing + [f"{k} 存在多种口径" for k in ambiguous],
                "dual_extraction": dual, "mentions": [m.to_dict() for m in mentions], "conflicts": conflicts,
                "finding": _parameter_review(project_code, idx, g, fills)}
    if any(k in conflicts for k in ("c_mg_m3", "Q_m3_h", "t_h_d")) or not (
            c and Q and t and c > 0 and Q > 0 and 0 < t <= 24):
        c = Q = t = None
    if len(_distinct(g.get("days_per_a", []))) != 1 or not days or not 0 < days <= 366:
        days = None
    if "waste_t_per_a" in conflicts:
        waste_t, waste_ev = None, []
    R = R_t * 1000
    types = [v for v, _ in _distinct(g.get("carbon_type", []))]
    upper = KG["replacement_cycle_upper_bound"]["days"]

    results = []

    def add(label, m_fill, s, s_src):
        sc = CarbonScenario(label, m_fill, s, s_src, n, R, c, Q, t,
                            None if waste_t is None else waste_t * 1000, upper, days)
        results.append(audit_activated_carbon(sc))

    for m_fill, ms in fills:
        ctx = "、".join(sorted({f"第{m.page}页" + {"formula": "公式", "param_table": "参数表", "text": "正文"}.get(m.context, m.context) for m in ms}))
        add(f"按{ctx}取值", m_fill, s_rep, "报告自取值")
    # 对有疑问的口径追加参考情景，不用参考值替代报告填报值。
    for (m_fill, ms), res in list(zip(fills, results)):
        if res.passed:
            continue
        for ct in types:
            kg = KG["adsorption_ratio"].get(ct)
            if kg and kg["s"] > s_rep:
                add(f"{m_fill:g} kg，按{ct}参考值", m_fill, kg["s"], kg["source"])

    # 独立旁证：哪个装填量与报告其他数字自洽
    corroboration = []
    for m_fill, _ in fills:
        per_fill_waste = m_fill + min(R / n, m_fill * s_rep)  # 一次更换产生的废炭（含吸附物）
        row = {"m_fill_kg": m_fill, "annual_waste_kg": round(m_fill * n + min(R, m_fill * n * s_rep), 1)}
        if waste_t:
            row["vs_reported_waste"] = f"{row['annual_waste_kg'] / (waste_t * 1000):.0%}（报告 {waste_t} t/a）"
        if storage_t:
            row["per_change_waste_kg"] = round(per_fill_waste, 1)
            row["vs_risk_table_max_storage"] = f"{per_fill_waste / (storage_t * 1000):.0%}（风险表最大存在量 {storage_t} t）"
        corroboration.append(row)

    two_stage = None
    if len(fills) > 1 and None not in (c, Q, t) and any(re.search(r"二级活性炭|两级活性炭", a.text) for a in idx.assets):
        lo = min(v for v, _ in fills)
        two_stage = {"interpretation": f"若把 {lo:g} kg 理解为每级装填量（二级共 {2 * lo:g} kg）",
                     "cycle_days": round(replacement_cycle_days(2 * lo, s_rep, c, Q, t), 1)}

    consistency_checks = []
    if (g.get("G_t_per_a") and g.get("E_t_per_a") and g["G_t_per_a"][0].asset_id == R_ev[0].asset_id
            and g["E_t_per_a"][0].asset_id == R_ev[0].asset_id and g["G_t_per_a"][0].value > 0):
        G, E = g["G_t_per_a"][0].value, g["E_t_per_a"][0].value
        consistency_checks.append({"check": "产生量 − 削减量 = 排放量", "values": [G, R_t, E],
                                   "pass": abs(G - R_t - E) <= 0.02 * G,
                                   "efficiency": round(R_t / G, 4)})
    if days and None not in (c, Q, t):
        d_impl = implied_operating_days(R, c, Q, t)
        consistency_checks.append({"check": "由 c·Q·t 反推年运行天数 vs 报告年工作天数",
                                   "implied_days": round(d_impl, 1), "reported_days": days,
                                   "pass": abs(d_impl - days) / days < 0.03,
                                   "meaning": "以削减量、浓度、风量与日运行时间交叉核对年运行天数"})

    base = [r for r in results if r.inputs["s_source"] == "报告自取值"]
    if len(base) == 1:
        r = base[0]
        consistency_checks.append({"check": "按报告吸附比例复算年吸附能力",
                                   "max_adsorbed_kg": r.max_adsorbed_kg, "reported_kg": R,
                                   "asset_ids": [m.asset_id for k in ("R_t_per_a", "m_fill_kg", "s", "n_per_a")
                                                 for m in g.get(k, [])], "pass": r.supports_reduction})
    # 仅在明确的全年同一装置、按换下整批炭计量的假设下对照废炭量，允许 3% 舍入偏差。
    waste_differs = False
    if len(base) == 1 and waste_t is not None and base[0].supports_reduction:
        waste_differs = abs(base[0].waste_expected_kg - waste_t * 1000) > 0.03 * base[0].waste_expected_kg
        consistency_checks.append({"check": "按年用炭量与年吸附量复算废炭产生量（3% 容差）",
                                   "computed_kg": base[0].waste_expected_kg, "reported_kg": waste_t * 1000,
                                   "asset_ids": [m.asset_id for k in ("R_t_per_a", "m_fill_kg", "waste_t_per_a", "n_per_a")
                                                 for m in g.get(k, [])], "pass": not waste_differs})
    failed = [r for r in base if not r.passed]
    has_conflict = "m_fill_kg" in conflicts or "carbon_type" in conflicts
    severity = "HIGH" if failed else ("MEDIUM" if has_conflict or waste_differs else None)

    finding = None
    if severity:
        finding = _build_card(project_code, severity, conflicts, results, fills, types, R_t, R_ev, n,
                              two_stage, corroboration, idx, g, s_rep, waste_ev, storage_ev)

    return {
        "status": "ok",
        "check": "activated_carbon_audit",
        "dual_extraction": dual,
        "kg_version": KG["version"],
        "mentions": [m.to_dict() for m in mentions],
        "conflicts": conflicts,
        "scenarios": [r.to_dict() for r in results],
        "corroboration": corroboration,
        "two_stage_interpretation": two_stage,
        "consistency_checks": consistency_checks,
        "finding": finding,
    }


def _ev(m: Mention, idx: AssetIndex, summary: str) -> dict:
    return {"asset_id": m.asset_id, "page": m.page, "quote": idx.get(m.asset_id).text, "summary": summary}


def _evidence(idx, mentions):
    """取齐跨行的证据；长句只按原始资产引用，不拼造引文。"""
    positions = {a.asset_id: i for i, a in enumerate(idx.assets)}
    selected = {}
    for m in mentions:
        a = idx.get(m.asset_id)
        if not a:
            continue
        selected.setdefault(a.asset_id, _ev(m, idx, f"{m.param} = {m.value}"))
        j = positions[m.asset_id] + 1
        if m.snippet.replace(" ", "") not in a.text.replace(" ", "") and j < len(idx.assets):
            nxt = idx.assets[j]
            if nxt.page == a.page and nxt.kind == a.kind == "TXT":
                selected.setdefault(nxt.asset_id, {"asset_id": nxt.asset_id, "page": nxt.page,
                                                    "quote": nxt.text, "summary": "参数续行"})
    return list(selected.values())


def _parameter_review(code, idx, g, fills):
    """缺关键参数时仍可比较原文，单独检查频次/装填量，绝不补默认吸附率。"""
    from ecoaudit.checks.common import finding
    labels = {"n_per_a": ("更换频次", "次/年"), "m_fill_kg": ("装填量", "kg"),
              "s": ("吸附比例", ""), "R_t_per_a": ("削减量", "t/a")}
    fields = [k for k in labels if len(_distinct(g.get(k, []))) > 1]
    if not fields:
        return None
    notes = []
    for k in fields:
        label, unit = labels[k]
        notes.append(label + "存在不同口径（" + "、".join(f"{v:g} {unit}" for v, _ in _distinct(g[k])) + "）")
    scenarios = []
    r, _ = _consensus(g, "R_t_per_a")
    waste, _ = _consensus(g, "waste_t_per_a")
    if ("n_per_a" in fields and len(fills) == 1 and len(_distinct(g.get("R_t_per_a", []))) == 1
            and r and len(_distinct(g.get("waste_t_per_a", []))) == 1):
        for n, _ in _distinct(g["n_per_a"]):
            expected = round(fills[0][0] * n + r * 1000, 3)
            scenarios.append({"n_per_a": n, "waste_expected_kg": expected})
        notes.append(f"若每次整批替换，且全年吸附量为 {r:g} t，按每批 {fills[0][0]:g} kg 复算，"
                     + "、".join(f"{sc['n_per_a']:g} 批对应废炭 {sc['waste_expected_kg']/1000:g} t"
                                for sc in scenarios) + f"，报告填报 {waste:g} t")
    notes.append("请核实是否属于同一设施和统计时段，区分首装、实际更换与年用炭批数")
    mentions = [m for k in [*labels, "waste_t_per_a"] for m in g.get(k, [])]
    evidence = _evidence(idx, mentions)
    if len(evidence) < 2:
        return None
    trace = ({"tool": "ecoaudit.checks.carbon_audit", "formula": "年度废炭估算量 = 装填量 × 年使用批数 + 年吸附量",
              "inputs": {"m_fill_kg": fills[0][0], "R_kg": r * 1000}, "scenarios": scenarios} if scenarios else None)
    return finding(code, 0, "INFO", "活性炭参数口径待确认", "守恒跨表对账", "。".join(notes) + "。",
                   evidence, KG["standard_refs"][:1], trace, ["报告原文，未补入经验吸附比例"])


def _build_card(code, severity, conflicts, results, fills, types, R_t, R_ev, n, two_stage,
                corroboration, idx, g, s_rep, waste_ev, storage_ev) -> dict:
    parts = []
    if "m_fill_kg" in conflicts:
        segs = []
        for v, ms in fills:
            pages = "、".join(sorted({str(m.page) for m in ms}))
            segs.append(f"第{pages}页为 {v:g} kg")
        parts.append("活性炭装填量存在不同口径（" + "，".join(segs) + "）")
    if "carbon_type" in conflicts:
        segs = [f"第{'、'.join(str(pg) for pg in sorted({idx.get(a).page for a in c['asset_ids']}))}页为{c['value']}"
                for c in conflicts["carbon_type"]]
        parts.append("炭型存在不同描述（" + "，".join(segs) + "）")
    concl = "；".join(parts) + "。" if parts else ""
    for r in results:
        if r.inputs["s_source"] != "报告自取值":
            continue
        amount = r.inputs["m_fill_kg"]
        compare = "可覆盖" if r.supports_reduction else "低于"
        concl += (f"按整套设备每批装填 {amount:g} kg、每年使用 {n:g} 批、吸附比例 {s_rep:.2%} 复算，"
                  f"年吸附上限 {r.max_adsorbed_kg:g} kg，{compare}报告削减量 {R_t*1000:g} kg。")
        if not r.supports_reduction:
            concl += f"在上述假设下，每次至少需装填 {r.m_fill_min_kg:g} kg。"
            if waste_ev:
                concl += (f"按现有装填量并计入吸附上限，年废炭量估算为 {r.waste_expected_kg:g} kg。"
                          f"若直接计入报告削减量，算得 {amount*n + R_t*1000:g} kg，该假设超出本情景的吸附能力。")
        if r.cycle_days is not None:
            concl += f"按报告运行参数，理论吸附周期约 {r.cycle_days:g} 个运行日。"
            if r.cycle_meets_claimed is False:
                concl += f"该周期短于按年工作日折算的平均间隔 {r.inputs['operating_days_per_a']/n:g} 个运行日。"
        if waste_ev and r.supports_reduction:
            concl += f"估算年废炭量 {r.waste_expected_kg / 1000:g} t，报告填报 {waste_ev[0].value:g} t。"
    concl += "请对照设备清单核实单级、整套装填量及实际更换频次。"
    used = ["s", "n_per_a", "m_fill_kg", "carbon_type"]
    if results[0].cycle_days is not None:
        used.extend(["c_mg_m3", "Q_m3_h", "t_h_d", "days_per_a"])
    ev_u = _evidence(idx, [*R_ev, *waste_ev[:1], *storage_ev[:1], *(m for k in used for m in g.get(k, [])[:6])])

    srcs = ["动态吸附量 {:.0%}：报告自取值".format(s_rep)]
    for r in results:
        if r.inputs["s_source"] != "报告自取值":
            srcs.append(f"{r.inputs['s']:.0%}：{r.inputs['s_source']}")
    if results[0].cycle_days is not None:
        srcs.append(KG["replacement_cycle_formula"]["source"])


    formula = ("年用炭量 = m·n，年吸附上限 A = m·n·s，最低装填量 = R ÷ s ÷ n，"
               "废炭估算量 = m·n + min(R, A)")
    inputs = {"R_kg_per_a": R_t * 1000, "n_per_a": n}
    if results[0].cycle_days is not None:
        formula += "，更换周期 T(d) = m·s ÷ (c × 10⁻⁶ × Q × t)"
        inputs.update({k: results[0].inputs[k] for k in ("c_mg_m3", "Q_m3_h", "t_h_d", "operating_days_per_a")})
    return {
        "audit_id": f"AUD-{code}-001",
        "severity": severity,
        "category": "活性炭装填量口径待核实" if len(fills) > 1 else "活性炭对账不成立" if any(not r.passed for r in results) else "活性炭参数及废炭量待核实",
        "capability": "守恒跨表对账",
        "conclusion": concl,
        "calculation_trace": {
            "tool": "mcp-env-calc::audit_activated_carbon",
            "formula": formula,
            "inputs": inputs,
            "scenarios": [{k: r.to_dict()[k] for k in ("label", "annual_carbon_kg", "max_adsorbed_kg", "supports_reduction",
                                                      "cycle_days", "m_fill_min_kg", "waste_expected_kg", "passed")}
                          | {"m_fill_kg": r.inputs["m_fill_kg"], "s": r.inputs["s"]} for r in results],
            "two_stage_interpretation": two_stage,
            "corroboration": corroboration,
        },
        "traceable_evidence": ev_u,
        "parameter_sources": srcs,
        "standard_reference": KG["standard_refs"][:1],
        "note": "系统输出为供专业人员复核的疑点，不是对报告的定性结论。",
    }
