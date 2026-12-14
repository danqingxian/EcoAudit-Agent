"""Build a bounded, single-facility what-if from original design evidence only."""

import re
import unicodedata
from decimal import Decimal

from ecoaudit.reason.counterfactual import solve_counterfactual, verify_states, verify_plan


def engineering_inputs(idx):
    """Only explicit labelled design values with one facility in the same line."""
    patterns = {
        "ratio": (
            r"(?:活性炭)?动态吸附(?:率|比例|量)(?:取|为|:)?(\d+(?:\.\d+)?)%",
            "比例",
            "动态吸附比例",
        ),
        "removed_kg_y": (
            r"(?:年削减目标|目标年削减量|年吸附目标)(?:为|:)?(\d+(?:\.\d+)?)(kg|t|吨)/(?:年|a)",
            "kg/年",
            "年削减目标",
        ),
        "max_times_per_year": (
            r"(?:每年最多更换|年更换次数上限|年最大更换次数)(?:为|:)?([1-9]\d*)次",
            "次/年",
            "更换上限",
        ),
    }
    for a in idx.assets:
        if a.kind not in {"TXT", "ROW"}:
            continue
        text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", a.text))
        devices = set(re.findall(r"(?:TA|DA|FA|AC)\d+", text))
        if len(devices) != 1 or re.search(
            "建议|参考|原有|现有|示例|假定|实测|不适用|非本|假设|~|至", text
        ):
            continue
        for key, (pattern, unit, scope) in patterns.items():
            matches = list(re.finditer(pattern, text))
            if len(matches) != 1:
                continue
            match = matches[0]
            value = Decimal(match[1])
            if key == "ratio":
                value /= 100
                if not 0 < value <= 1:
                    continue
            if key == "removed_kg_y" and match[2] in ("t", "吨"):
                value *= 1000
            if 0 < value < 10**12:
                yield dict(
                    field=key,
                    value=float(value),
                    unit=unit,
                    scope=scope,
                    role="环评设计",
                    ids=[a.asset_id],
                    page=a.page,
                    facility=next(iter(devices)),
                    excerpt=a.text,
                )


def _run(ledger, cid, rows, upper):
    constraint = ledger.constraints[cid]
    variables = {k: dict(var=r["var"], permission="LOCKED") for k, r in rows.items()}
    variables["capacity"] = dict(permission="DERIVED", expr="m*n*s", unit="kg/年", label="年吸附容量")
    variables["annual"] = dict(permission="DERIVED", expr="m*n", unit="kg/年", label="年用炭量")
    if upper:
        # Future integer runs only. Never change the historical observations.
        variables["n"].update(
            permission="TUNABLE", min=rows["n"]["value"], max=upper["value"], step=1, integer=True
        )
        variables["bound"] = dict(var=upper["var"], permission="LOCKED")
    scenario = dict(
        variables=variables, ledger_phases={cid: "compliance"}, diagnosis={"constraint": constraint.id}
    )
    # Only the selected design-capacity relation is an optimization goal.
    # Unrelated ledgers remain available in full in the parent's checks.
    result = solve_counterfactual(ledger, scenario)
    if not verify_states(ledger, scenario, result)["passed"]:
        raise ValueError("推演状态未通过复算")
    plans = []
    for choice in result["pareto"]:
        if not choice["physical_effect"]:
            continue
        if not verify_plan(ledger, scenario, choice)["passed"]:
            raise ValueError("工程试算独立复核失败")
        plans.append(
            dict(
                id=choice["id"],
                values=choice["values"],
                verified=True,
                edits=choice["blast_radius"],
                criterion="只比较换炭次数调整幅度，未提供费用依据",
            )
        )
    return result, plans


def simulate_bound(ledger, checks, by_var, evidence):
    """No inferred capacities, dates, default operating bounds, or invented prices."""
    scenarios = []
    plans = []
    missing = []
    for check in checks:
        if check["kind"] != "capacity" or check["status"] == "unknown":
            continue
        cid = check["id"]
        rows = {k: by_var[v] for k, v in ledger.constraints[cid].spec["bindings"].items()}
        n = rows["n"]
        if n["value"] <= 0 or not float(n["value"]).is_integer():
            missing.append("可核实的年度整数更换次数")
            continue
        upper = [
            r
            for r in by_var.values()
            if r["field"] == "max_times_per_year"
            and all(
                r[k] == n[k] for k in ("document", "facility", "outlet_or_facility", "period", "role")
            )
            and r["unit"] == "次/年"
            and not r["derived"]
        ]
        bound = upper[0] if len({r["value"] for r in upper}) == 1 else None
        if bound and (
            not float(bound["value"]).is_integer() or not n["value"] <= bound["value"] <= 10000
        ):
            bound = None
        if check["status"] == "consistent":
            bound = None
        elif bound is None:
            missing.append(n["outlet_or_facility"] + "允许的年更换次数上限")
        result, choices = _run(ledger, cid, rows, bound)
        status = (
            result["status"]
            if bound
            else ("capacity_met" if check["status"] == "consistent" else "needs_evidence")
        )
        scenarios.append(
            dict(
                id=cid,
                facility=n["outlet_or_facility"],
                status=status,
                original=result["original"]["values"],
                physical=result["physical"]["values"],
                evidence=check["evidence"] + ([evidence(bound)] if bound else []),
                plans=[c["id"] for c in choices],
                evaluated=result["search"]["evaluated"],
            )
        )
        plans.extend(dict(c, facility=n["outlet_or_facility"], constraint=cid) for c in choices)
    if not scenarios and not missing:
        missing.append("同一设施的整套装填量、年更换次数、动态吸附比例和年削减目标")
    if plans:
        status = (
            "partial" if missing or any(s["status"] == "infeasible" for s in scenarios) else "feasible"
        )
        reason = "在有原件上限的设施上试算未来换炭批次，仅核算吸附容量，未评估费用、其他工况或法定合规。"
    elif missing:
        status = "needs_evidence"
        reason = "需先核实" + "、".join(missing) + "。不代填数据或提出无依据的改造方案。"
    elif any(s["status"] == "infeasible" for s in scenarios):
        status = "infeasible"
        reason = "按原件许可的年更换上限，仅增加换炭次数无可行方案。"
    else:
        status = "capacity_met"
        reason = "本次可算的设计容量达到所列目标，不能推定实际运行达标。"
    return dict(
        status=status,
        reason=reason,
        scenarios=scenarios,
        plans=plans,
        missing=missing,
        provenance_verified=False,
    )
