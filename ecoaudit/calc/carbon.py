"""mcp-env-calc 核心：活性炭“削减量—用炭量—废炭量”确定性对账（策划书 4.2(3)）。

纯函数、无大模型参与、无 I/O，可单独测试。所有公式：
  年用炭      M_C      = m_fill * n
  年吸附上限  A_max    = M_C * s
  最低年用炭  M_C,min  = R / s
  最低装填量  m_fill,min = M_C,min / n
  废炭最低量  M_waste,min = M_C,min + R
  更换周期    T = m_fill * s / (c * 1e-6 * Q * t)       [d]
"""
from __future__ import annotations

from math import isfinite, isclose
from dataclasses import dataclass, asdict


@dataclass
class CarbonScenario:
    label: str
    m_fill_kg: float          # 每次装填量
    s: float                  # 吸附比例 / 动态吸附量
    s_source: str
    n_per_a: float            # 年更换次数
    R_kg_per_a: float         # 宣称活性炭削减 VOCs 量
    c_mg_m3: float | None = None
    Q_m3_h: float | None = None
    t_h_d: float | None = None
    reported_waste_kg_per_a: float | None = None
    cycle_upper_days: float = 90.0  # 保留历史接口，仅作参考，不代替项目年运行天数。
    operating_days_per_a: float | None = None


@dataclass
class CarbonResult:
    label: str
    inputs: dict
    annual_carbon_kg: float
    max_adsorbed_kg: float
    supports_reduction: bool
    m_fill_min_kg: float
    annual_carbon_min_kg: float
    waste_min_kg: float
    waste_expected_kg: float           # 按本口径的废炭量 = 年用炭 + 吸附量(取 min(R, A_max))
    cycle_days: float | None
    cycle_meets_claimed: bool | None   # 计算周期 ≥ 每次更换间隔的平均运行天数
    waste_vs_reported: float | None    # 报告废炭量 / 本口径废炭量
    passed: bool

    def to_dict(self):
        return asdict(self)


def replacement_cycle_days(m_fill_kg: float, s: float, c_mg_m3: float,
                           Q_m3_h: float, t_h_d: float) -> float:
    if not all(isfinite(v) and v > 0 for v in (m_fill_kg, s, c_mg_m3, Q_m3_h, t_h_d)) or s > 1 or t_h_d > 24:
        raise ValueError("装填量、浓度、风量和时间必须为正，吸附比例用小数表示，日运行时间最多24小时")
    daily_kg = c_mg_m3 * 1e-6 * Q_m3_h * t_h_d
    if daily_kg <= 0:
        raise ValueError("c·Q·t 必须为正")
    return m_fill_kg * s / daily_kg


def audit_activated_carbon(sc: CarbonScenario) -> CarbonResult:
    if not all(isfinite(v) and v > 0 for v in (sc.s, sc.n_per_a, sc.m_fill_kg)) or sc.s > 1:
        raise ValueError("装填量和年更换次数必须为正，吸附比例须在 (0,1] 内")
    if not isfinite(sc.R_kg_per_a) or sc.R_kg_per_a < 0:
        raise ValueError("年削减量必须为非负有限数值")
    if sc.operating_days_per_a is not None and not 0 < sc.operating_days_per_a <= 366:
        raise ValueError("年运行天数须在 (0,366] 内")
    if sc.reported_waste_kg_per_a is not None and not (isfinite(sc.reported_waste_kg_per_a) and sc.reported_waste_kg_per_a >= 0):
        raise ValueError("废炭量必须为非负有限数值")
    annual = sc.m_fill_kg * sc.n_per_a
    a_max = annual * sc.s
    supports = a_max >= sc.R_kg_per_a or isclose(a_max, sc.R_kg_per_a)
    annual_min = sc.R_kg_per_a / sc.s
    m_min = annual_min / sc.n_per_a
    waste_min = annual_min + sc.R_kg_per_a
    waste_expected = annual + min(sc.R_kg_per_a, a_max)

    cycle = meets = None
    if None not in (sc.c_mg_m3, sc.Q_m3_h, sc.t_h_d):
        cycle = replacement_cycle_days(sc.m_fill_kg, sc.s, sc.c_mg_m3, sc.Q_m3_h, sc.t_h_d)
        # 公式得到的是运行日，不能直接与日历天数或其他地区经验上限比较。
        if sc.operating_days_per_a is not None:
            claimed = sc.operating_days_per_a / sc.n_per_a
            meets = cycle >= claimed or isclose(cycle, claimed)

    ratio = None
    if sc.reported_waste_kg_per_a is not None:
        ratio = sc.reported_waste_kg_per_a / waste_expected

    passed = supports and (meets is not False)
    return CarbonResult(
        label=sc.label, inputs=asdict(sc),
        annual_carbon_kg=round(annual, 2), max_adsorbed_kg=round(a_max, 2),
        supports_reduction=supports, m_fill_min_kg=round(m_min, 1),
        annual_carbon_min_kg=round(annual_min, 1), waste_min_kg=round(waste_min, 1),
        waste_expected_kg=round(waste_expected, 1),
        cycle_days=None if cycle is None else round(cycle, 1),
        cycle_meets_claimed=meets,
        waste_vs_reported=None if ratio is None else round(ratio, 3),
        passed=passed,
    )


def implied_operating_days(R_kg_per_a: float, c_mg_m3: float, Q_m3_h: float, t_h_d: float) -> float:
    """由削减浓度反推年运行天数：用于检查 c 与 R 是否同源（参数自洽性）。"""
    return R_kg_per_a / (c_mg_m3 * 1e-6 * Q_m3_h * t_h_d)
