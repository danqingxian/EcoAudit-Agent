"""Operator-facing options from a replayed ledger. No change to approved report values."""

from decimal import Decimal
from fractions import Fraction
import re
import unicodedata

from ecoaudit.ontology.graph_store import compile_ledger
from ecoaudit.reason.counterfactual import solve_counterfactual, verify_plan, verify_states


def _basis(idx, facility, page):
    """Only a facility-specific rejected frequency and an explicit mass conversion."""
    found = []
    for a in idx.assets:
        if a.page != page or a.kind not in {"ROW", "TXT"}:
            continue
        line = "".join(unicodedata.normalize("NFKC", a.text).split())
        if set(re.findall(r"(?:TA|DA|AC|FA)\d+", line)) != {facility}:
            continue
        if re.search(r"假设|示例|例如|参考值|[~～]|暂定|不同意|不采用", line):
            continue
        amounts = re.findall(
            r"(?<![\d.])(\d+(?:\.\d+)?)kg(?:VOCs?|非甲烷总烃)(?:产生量|削减量|去除量)?"
            r"(?:需|需要|消耗)(\d+(?:\.\d+)?)(吨|t|kg)活性炭",
            line,
            re.I,
        )
        rates = re.findall(
            re.escape(facility) + r"[^，。；]{0,18}?(?:每年|年)更换(?:次数)?(\d+)次"
            r"[^，。；]{0,6}?(?:不能满足|不足|无法满足)",
            line,
        )
        if len(amounts) != 1 or len(rates) != 1:
            continue
        voc, carbon, unit = amounts[0]
        mass = Fraction(carbon) * (1 if unit.lower() == "kg" else 1000)
        if 0 < Fraction(voc) <= mass and int(rates[0]) > 0:
            found.append((Fraction(voc) / mass, int(rates[0]), a))
    if len({(ratio, n) for ratio, n, _ in found}) == 1:
        return found[0]


def _compare(ledger, bindings, ratio, proposed, design):
    """Search future whole cycles, then independently size the alternative. No assumed equipment bound."""
    variables = {
        "m": dict(var=bindings["m"], permission="LOCKED"),
        "design": dict(var=bindings["n"], permission="LOCKED"),
        "target": dict(var=bindings["r"], permission="LOCKED"),
        "s": dict(value=float(ratio), unit="1", permission="LOCKED"),
        "cycles": dict(
            value=proposed, unit="次/年", permission="TUNABLE", min=proposed, max=design, step=1, integer=True
        ),
        "annual": dict(permission="DERIVED", expr="m*cycles", unit="kg/年"),
        "capacity": dict(permission="DERIVED", expr="annual*s", unit="kg/年"),
        "spent": dict(permission="DERIVED", expr="annual+target", unit="kg/年"),
    }
    # The report's stated frequency is a requirement, not the device's maximum.
    model = dict(
        variables=variables,
        constraints=[
            dict(lhs="capacity", rhs="target", op="ge", phase="physical"),
            dict(lhs="cycles", rhs="design", op="ge", phase="compliance"),
        ],
    )
    result = solve_counterfactual(ledger, model)
    if not verify_states(ledger, model, result)["passed"]:
        raise ValueError("原始与假设状态复算不一致")
    if not result["pareto"]:
        return None
    plan = result["pareto"][0]
    if not verify_plan(ledger, model, plan)["passed"] or not plan["physical_effect"]:
        raise ValueError("原件约束下的换炭方案复核失败")
    v = plan["values"]
    mass, target = Fraction(str(v["m"])), Fraction(str(v["target"]))
    need = target / (ratio * proposed)
    old = proposed * mass * ratio
    expected = dict(
        annual=mass * design, capacity=mass * design * ratio, spent=mass * design + target, cycles=design
    )
    if not 0 < old < target <= expected["capacity"]:
        return None
    if any(abs(Fraction(str(v[k])) - x) > Fraction(1, 10**7) for k, x in expected.items()):
        raise ValueError("独立质量复算不一致")
    # Round a lower bound upwards to whole kilograms, never to the nearest kg.
    minimum = -(-need.numerator // need.denominator)
    return dict(
        id=plan["id"],
        evaluated=result["search"]["evaluated"],
        verified=True,
        old=float(old),
        shortage=float(target - old),
        target=float(target),
        fill=float(mass),
        required=design,
        assumed=proposed,
        min_fill=minimum,
        annual=float(expected["annual"]),
        capacity=float(expected["capacity"]),
        waste=float(expected["spent"]),
    )


def _word(value):
    return format(Decimal(str(value)).normalize(), "f")


def decision(graph, replay, audit, indexes):
    """Prefer an existing bounded plan. Otherwise distinguish sizing, document review and missing data."""
    sandbox = replay["sandbox"]
    if sandbox["plans"]:
        return dict(
            summary=sandbox["reason"],
            options=[
                f"{p['facility']} {p['action']}。每次 {_word(p['values']['m'])} kg，每年 {_word(p['values']['n'])} 次，"
                f"年用炭 {_word(p['values']['annual'])} kg。{p['criterion']}"
                for p in sandbox["plans"][:3]
            ],
        )
    ledger = compile_ledger(graph)
    for c in replay["checks"]:
        if c["kind"] != "spent" or c["status"] != "consistent":
            continue
        ev = c["evidence"]
        if len(ev) != 4 or len({(e["code"], e["facility"]) for e in ev}) != 1:
            continue
        code, facility = ev[0]["code"], ev[0]["facility"]
        if not facility or not all(e["role"] == "环评设计" for e in ev):
            continue
        basis = _basis(indexes[code], facility, ev[1]["page"])
        if not basis:
            continue
        ratio, proposed, src = basis
        n = Fraction(str(ev[1]["value"]))
        if not (n.denominator == 1 and proposed < n <= 10000):
            continue
        bindings = ledger.constraints[c["id"]].spec["bindings"]
        trial = _compare(ledger, bindings, ratio, proposed, int(n))
        if not trial or _word(trial["waste"]) != _word(ev[-1]["value"]):
            continue
        related = [r for r in audit["findings"] if r.get("kind") == "spent" and r["evidence"] == ev]
        if len(related) != 1:
            raise ValueError("未绑定同一设施的原件核算项")
        f = {k: _word(x) for k, x in trial.items() if type(x) in (int, float)}
        a = (
            f"方案 A · 按环评要求每次装填 {f['fill']} kg，每年更换 {f['required']} 次。"
            f"按报告系数年吸附容量 {f['capacity']} kg，年用炭 {f['annual']} kg，"
            f"达到目标时预计年废炭 {f['waste']} kg。先核换炭日期、运行小时、废炭暂存和转移台账。"
        )
        b = (
            f"方案 B · 仅供改造询价。若坚持每年 {proposed} 次，算术上每次至少需 {f['min_fill']} kg，"
            "当前不能据此加装或降低换炭频次。先找设备厂家核实箱体容量、承重、风阻和停留时间，"
            "再复核环评、许可及更换周期要求，重新核算年用炭、废炭量和暂存能力。"
        )
        return dict(
            summary=(
                f"建议先核实 {facility} 有没有按环评执行。第{src.page}页按每吨活性炭对应 "
                f"{_word(float(1000 * ratio))} kg 废气吸附量试算。每年 {proposed} 次是报告讨论的不足情形，"
                f"并非现场记录。该情形容量 {f['old']} kg/年，距目标 {f['target']} kg/年差 "
                f"{f['shortage']} kg/年。无报价，不比较费用。"
            ),
            options=[a, b],
            facility=facility,
            evidence=[dict(code=code, page=src.page, ids=[src.asset_id]), *ev],
            finding=related[0]["id"],
            sizing_only=True,
            replay=trial,
        )
    disputed = next((r for r in audit["findings"] if r.get("kind") == "scope_review"), None)
    if disputed:
        return dict(
            summary=disputed["text"],
            finding=disputed["id"],
            evidence=disputed["evidence"],
            options=[
                "方案 A · 逐箱称重与供货单证实口径或填报错误后，只勘误报告副本，并同步复核用炭和废炭汇总。",
                "方案 B · 若确有能力缺口，请设备厂家核定装填上限，运维提供换炭周期与处理负荷后，再比较加密更换与扩容。",
            ],
        )
    return dict(summary=sandbox["reason"], options=[])
