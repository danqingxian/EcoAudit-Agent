"""Re-evaluate legacy calculation cards without invoking their producing tools."""
from __future__ import annotations

from math import isclose, isfinite
import re

CARBON = "mcp-env-calc::audit_activated_carbon"
BALANCE = "mcp-env-calc::check_mass_balance"
COMPONENT = "mcp-chem-msds::compute_component_mass"
BATCH = "ecoaudit.checks.carbon_audit"


def _require(ok, reason="不支持的输入或场景结构"):
    if not ok:
        raise ValueError(reason)


def _num(x, *, positive=False, maximum=None):
    _require(type(x) in (int, float) and isfinite(x) and x >= 0 and (not positive or x > 0)
             and (maximum is None or x <= maximum), "参数数值无效")
    return x


def _positive(x, maximum=None):
    return _num(x, positive=True, maximum=maximum)


def _same(actual, expected, key="结果"):
    """Compare the published precision. Python's True == 1 must not pass."""
    if isinstance(expected, dict):
        _require(isinstance(actual, dict) and actual.keys() == expected.keys(), f"{key} 字段不匹配")
        for name, val in expected.items():
            _same(actual[name], val, name)
    elif type(expected) in (float, int):
        _require(type(actual) in (int, float) and isfinite(actual) and actual == expected, f"{key} 与重算不符")
    else:
        _require(type(actual) is type(expected) and actual == expected, f"{key} 与重算不符")


def _formula(trace, text):
    if "formula" in trace:
        _same(trace["formula"], text, "公式")


def _carbon(trace, p, rows):
    formula = "年用炭量 = m·n，年吸附上限 A = m·n·s，最低装填量 = R ÷ s ÷ n，废炭估算量 = m·n + min(R, A)"
    base = {"R_kg_per_a", "n_per_a"}
    run = base | {"c_mg_m3", "Q_m3_h", "t_h_d"}
    _require(set(p) in (base, run, run | {"operating_days_per_a"}))
    reduction, batches = _num(p["R_kg_per_a"]), _positive(p["n_per_a"])
    daily, days = None, p.get("operating_days_per_a")
    if run <= p.keys():
        daily = _positive(p["c_mg_m3"]) * 1e-6 * _positive(p["Q_m3_h"]) * _positive(p["t_h_d"], 24)
        formula += "，更换周期 T(d) = m·s ÷ (c × 10⁻⁶ × Q × t)"
    _formula(trace, formula)
    reported = {}
    for row in rows:
        mass, ratio = _positive(row["m_fill_kg"]), _positive(row["s"], 1)
        _require(isinstance(row["label"], str) and row["label"])
        annual = mass * batches
        cap = annual * ratio
        supported = cap >= reduction or isclose(cap, reduction)
        cycle = mass * ratio / daily if daily is not None else None
        meets = True
        if days is not None:
            interval = _positive(days, 366) / batches
            meets = cycle >= interval or isclose(cycle, interval)
        _same(row, dict(label=row["label"], m_fill_kg=mass, s=ratio,
                        annual_carbon_kg=round(annual, 2), max_adsorbed_kg=round(cap, 2),
                        supports_reduction=supported, m_fill_min_kg=round(reduction / ratio / batches, 1),
                        waste_expected_kg=round(annual + min(reduction, cap), 1),
                        cycle_days=None if cycle is None else round(cycle, 1), passed=supported and meets))
        # The producer emits each reported fill before its alternative adsorption ratios.
        reported.setdefault(mass, ratio)
    two = trace.get("two_stage_interpretation")
    if two is not None:
        mass = min(reported)
        _require(len(reported) > 1 and daily is not None)
        _same(two, dict(interpretation=f"若把 {mass:g} kg 理解为每级装填量（二级共 {2 * mass:g} kg）",
                        cycle_days=round(2 * mass * reported[mass] / daily, 1)))
    for item in trace.get("corroboration", []):
        mass = _positive(item["m_fill_kg"])
        ratio = reported[mass]
        annual = mass * batches
        waste = round(annual + min(reduction, annual * ratio), 1)
        batch = mass + min(reduction / batches, mass * ratio)
        expected = dict(m_fill_kg=mass, annual_waste_kg=waste)
        for key, amount, label, unit in (
            ("vs_reported_waste", waste, "报告", "t/a"),
            ("vs_risk_table_max_storage", batch, "风险表最大存在量", "t"),
        ):
            if key in item:
                match = re.fullmatch(r"\d+%（" + label + r" ([\d.eE+-]+) " + unit + "）", item[key])
                _require(match, "旁证格式错误")
                denominator = _positive(float(match[1])) * 1000
                expected[key] = f"{amount / denominator:.0%}（{label} {match[1]} {unit}）"
                if unit == "t":
                    expected["per_change_waste_kg"] = round(batch, 1)
        _same(item, expected)


def _powder(trace, p, rows):
    _formula(trace, "年需炭量 = R ÷ s，年吸附上限 = m × n × s，平均间隔（月）= 12 ÷ n，吸附周期（小时）= m × s ÷ (c产生 × 去除效率 × 10⁻⁶ × Q)")
    base = {"R_kg", "m_fill_kg", "n", "s_report"}
    _require(set(p) in (base, base | {"Q", "c_gen", "eff", "hours"}))
    reduction, mass, batches = (_positive(p[k]) for k in ("R_kg", "m_fill_kg", "n"))
    _same(rows[0]["s"], _positive(p["s_report"], 1), "报告吸附比例")
    hourly = None
    if "Q" in p:
        hourly = _positive(p["c_gen"]) * _positive(p["eff"], 1) * 1e-6 * _positive(p["Q"])
        if p["hours"] is not None:
            _positive(p["hours"], 8784)
    for row in rows:
        ratio = _positive(row["s"], 1)
        _require(isinstance(row["source"], str) and row["source"])
        cap = mass * batches * ratio
        _same(row, dict(s=ratio, source=row["source"], fill_kg=mass, carbon_needed_kg=round(reduction / ratio, 1),
                        supports=cap >= reduction or isclose(cap, reduction),
                        cycle_hours=round(mass * ratio / hourly) if hourly is not None else None))


def _balance(p, rows):
    if set(p) == {"in", "out_items", "process_sum", "residual"}:
        _require(len(rows) == 2 and isinstance(p["out_items"], dict) and p["out_items"])
        total = _num(p["in"])
        output = sum(_num(v) for v in p["out_items"].values())
        _same(rows[0], {"label": "报告填报", "out_sum": output, "pass": abs(output-total) <= .01*total})
        process, residue = _num(p["process_sum"]), p["residual"]
        correction = None
        if residue is not None and abs(process + _num(residue) - total) <= .01*total and process:
            correction = {"进入废气": process, "进入固废": residue}
        _same(rows[1], {"label": "按正文更正", "out": correction, "pass": bool(correction)})
        return
    _require(len(rows) == 1)
    if set(p) == {"mist_removed_t", "mist_in_filter_t"}:
        removed = _positive(p["mist_removed_t"])
        key, diff = "diff_t", removed - _num(p["mist_in_filter_t"])
        ok = abs(diff) / removed < .03
    else:
        _require(set(p) == {"paint_balance_solid_kg", "hazwaste_sludge_kg"})
        solid = _positive(p["paint_balance_solid_kg"])
        key, diff = "diff_kg", solid - _num(p["hazwaste_sludge_kg"])
        ok = abs(diff) <= .01*solid
    _same(rows[0], {"label": "差值", key: round(diff, 3), "pass": ok})


def _components(p, rows):
    _require(set(p) == {"materials"} and len(rows) == 1 and isinstance(p["materials"], list) and p["materials"])
    substance, amounts = {}, []
    for material in p["materials"]:
        _require(set(material) == {"material", "usage_kg", "volatile", "voc_kg"})
        usage = _num(material["usage_kg"])
        _require(isinstance(material["volatile"], list))
        fractions = []
        for name, weight in material["volatile"]:
            _require(isinstance(name, str) and name)
            fractions.append(_num(weight, maximum=1))
            substance[name] = substance.get(name, 0) + usage * weight
        fraction = sum(fractions)
        _require(fraction <= 1.001)
        amounts.append(round(usage * fraction, 3))
        _same(material["voc_kg"], amounts[-1], "物料挥发量")
    _same(rows[0], {"label": "成分账", "by_substance": {k: round(v, 3) for k, v in substance.items()},
                    "voc_total_kg": round(sum(amounts), 3), "pass": True})


def verify_scenarios(trace: dict) -> list[str]:
    """Return no errors only for fully checked, explicitly supported scenario shapes."""
    try:
        tool, p, rows = trace["tool"], trace["inputs"], trace["scenarios"]
        _require(isinstance(p, dict) and isinstance(rows, list) and 0 < len(rows) <= 256
                 and all(isinstance(row, dict) for row in rows))
        fields = {"tool", "inputs", "scenarios"}
        if tool == CARBON and "R_kg_per_a" in p:
            _require(set(trace) <= fields | {"formula", "two_stage_interpretation", "corroboration"})
            _carbon(trace, p, rows)
        elif tool == CARBON:
            _require(set(trace) <= fields | {"formula"})
            _powder(trace, p, rows)
        elif tool == BATCH:
            _require(set(trace) <= fields | {"formula"} and set(p) == {"m_fill_kg", "R_kg"})
            _formula(trace, "年度废炭估算量 = 装填量 × 年使用批数 + 年吸附量")
            for row in rows:
                n = _positive(row["n_per_a"])
                _same(row, dict(n_per_a=n, waste_expected_kg=round(_positive(p["m_fill_kg"]) * n + _num(p["R_kg"]), 3)))
        elif tool == BALANCE and set(trace) == fields:
            _balance(p, rows)
        elif tool == COMPONENT and set(trace) == fields:
            _components(p, rows)
        else:
            raise ValueError("工具或场景类型不支持")
    except ValueError as exc:
        return [f"场景独立重算失败，{exc}"]
    except (KeyError, ArithmeticError, TypeError, AttributeError, IndexError):
        return ["场景独立重算失败，参数缺失或无效"]
    return []
