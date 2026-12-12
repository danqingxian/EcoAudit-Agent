"""核查模块公用：疑点卡片构造、等级、知识库加载。"""
from __future__ import annotations

import json
from pathlib import Path

from ecoaudit.parser.assets import Asset

KDIR = Path(__file__).parent.parent / "knowledge"
SEVERITY_ORDER = {"HIGH": 0, "MEDIUM": 1, "LOW": 2, "INFO": 3}
SEVERITY_CN = {"HIGH": "较高", "MEDIUM": "中等", "LOW": "一般", "INFO": "提示"}


def load_kg(name: str) -> dict:
    return json.loads((KDIR / name).read_text(encoding="utf-8"))


def ev(a: Asset, summary: str) -> dict:
    return {"asset_id": a.asset_id, "page": a.page, "quote": a.text, "summary": summary}


def finding(code: str, seq: int, severity: str, category: str, capability: str, conclusion: str,
            evidence: list[dict], standard_reference: list[str], calculation_trace: dict | None = None,
            parameter_sources: list[str] | None = None) -> dict:
    seen, uniq = set(), []
    for e in evidence:
        if e["asset_id"] not in seen:
            seen.add(e["asset_id"])
            uniq.append(e)
    f = {"audit_id": f"AUD-{code}-{seq:03d}", "severity": severity, "category": category,
         "capability": capability, "conclusion": conclusion, "traceable_evidence": uniq,
         "standard_reference": standard_reference,
         "note": "系统输出为供专业人员复核的疑点，不是对报告的定性结论。"}
    if calculation_trace is not None:
        f["calculation_trace"] = calculation_trace
        f["parameter_sources"] = parameter_sources or []
    return f


def pages_of(evidence: list[dict]) -> str:
    ps = sorted({e["page"] for e in evidence})
    return "、".join(str(p) for p in ps)


CALC_LABELS = {
    "R_kg": "削减量 R(kg/a)", "R_kg_per_a": "削减量 R(kg/a)", "m_fill_kg": "装填量 m(kg)", "fill_kg": "装填量(kg)",
    "n": "年更换次数 n", "n_per_a": "年更换次数 n", "s": "吸附比例 s", "s_report": "报告取的吸附比例 s",
    "Q": "风量 Q(m³/h)", "Q_m3_h": "风量 Q(m³/h)", "c_gen": "产生浓度 c(mg/m³)", "c_mg_m3": "削减浓度 c(mg/m³)",
    "eff": "去除效率", "hours": "年运行时间(h)", "t_h_d": "日运行 t(h/d)", "carbon_needed_kg": "所需炭量(kg/a)",
    "supports": "装填量能否支撑", "supports_reduction": "能否支撑削减量", "cycle_hours": "更换周期(h)", "cycle_days": "更换周期(d)",
    "annual_carbon_kg": "年用炭量(kg)", "max_adsorbed_kg": "年最大吸附量(kg)", "m_fill_min_kg": "最低装填量(kg)",
    "waste_expected_kg": "估算废炭量(kg/a)", "passed": "通过", "pass": "通过", "diff_t": "差值(t/a)", "diff_kg": "差值(kg/a)",
    "source": "出处", "label": "情景",
    "mist_removed_t": "漆料平衡漆雾去除量(t/a)", "mist_in_filter_t": "废过滤棉含漆雾(t/a)", "in": "入方(kg/a)",
    "out_items": "出方各项(kg/a)", "process_sum": "工艺过程合计(kg/a)", "residual": "差额(kg/a)", "out_sum": "出方合计(kg/a)",
    "out": "出方(kg/a)", "paint_balance_solid_kg": "漆料平衡进入固废(kg/a)", "hazwaste_sludge_kg": "危废表漆渣(kg/a)",
    "materials": "物料", "by_substance": "各物质投入量(kg/a)", "voc_total_kg": "VOCs 合计(kg/a)",
}


def _fmt_val(v, limit=80):
    if v is None:
        return "资料不足"
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, float):
        return ("%.4f" % v).rstrip("0").rstrip(".")
    if isinstance(v, (dict, list)):
        t = json.dumps(v, ensure_ascii=False)
        return t if len(t) <= limit else t[:limit] + "…"
    return str(v)


def calc_text(ct, max_len: int = 900) -> str | None:
    """把 calculation_trace 转成可直接写进“计算过程”的一段中文（智能体照抄即可，避免自行改写数字）。"""
    if not ct:
        return None
    if isinstance(ct, str):
        return ct
    parts = [f"工具 {ct.get('tool', '')}"]
    if ct.get("formula"):
        parts.append(f"公式 {ct['formula']}")
    if ct.get("inputs"):
        parts.append("输入：" + "，".join(f"{CALC_LABELS.get(k, k)}={_fmt_val(v)}" for k, v in ct["inputs"].items()))
    for sc in ct.get("scenarios", [])[:6]:
        parts.append("情景：" + "，".join(f"{CALC_LABELS.get(k, k)}={_fmt_val(v, 60)}" for k, v in sc.items()))
    t = "；".join(parts)
    return t if len(t) <= max_len else t[:max_len] + "…"
