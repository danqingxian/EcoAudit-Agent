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
        "max_fill_kg": (
            r"(?:装填量?上限|最大装填量)(?:为|:)?(\d+(?:\.\d+)?)(kg|千克|吨|t)(?![a-zA-Z/])",
            "kg",
            "装填上限",
        ),
        "fill_step_kg": (
            r"(?:装填量?(?:调节|调整|增量)?步长|每档增加装填量)(?:为|:)?(\d+(?:\.\d+)?)(kg|千克|吨|t)(?![a-zA-Z/])",
            "kg",
            "装填调整步长",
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
            if key in {"max_fill_kg", "fill_step_kg"} and re.search(
                "单箱|单层|单级|每箱|每级|每层|每床|单床|每台|单台|全厂|不允许|不得|估计|暂定|拟议|试验|实装|预计|历史|可选|待核|否定",
                text,
            ):
                continue
            matches = list(re.finditer(pattern, text))
            if len(matches) != 1:
                continue
            match = matches[0]
            value = Decimal(match[1])
            if key == "ratio":
                value /= 100
                if not 0 < value <= 1:
                    continue
            if key in {"removed_kg_y", "max_fill_kg", "fill_step_kg"} and match[2] in ("t", "吨"):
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


def _run(ledger, cid, rows, upper, fill=(), *, expand=False):
    constraint = ledger.constraints[cid]
    variables = {k: dict(var=r["var"], permission="LOCKED") for k, r in rows.items()}
    variables["capacity"] = dict(permission="DERIVED", expr="m*n*s", unit="kg/年", label="年吸附容量")
    variables["annual"] = dict(permission="DERIVED", expr="m*n", unit="kg/年", label="年用炭量")
    if fill:
        maximum, step = fill
        variables["max_m"] = dict(var=maximum["var"], permission="LOCKED")
        variables["step_m"] = dict(var=step["var"], permission="LOCKED")
    if upper:
        variables["bound"] = dict(var=upper["var"], permission="LOCKED")
    if expand:
        variables["m"].update(
            permission="TUNABLE", min=rows["m"]["value"], max=maximum["value"], step=step["value"]
        )
    elif upper:
        # Future integer runs only. Never change the historical observations.
        variables["n"].update(
            permission="TUNABLE", min=rows["n"]["value"], max=upper["value"], step=1, integer=True
        )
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
                action="增加单次装填量" if expand else "加密更换",
                criterion=(
                    "保持更换频次，在原件上限内按给定步长增加装填量，需核风阻、停留时间与设备承重"
                    if expand
                    else "保持装填量，只增加未来换炭次数"
                )
                + "。未提供费用依据。",
            )
        )
    return result, plans


def _fill_bounds(rows, by_var):
    """Only a unique design limit AND adjustment step on the same physical facility."""
    mass = rows["m"]
    if (
        not mass["facility"]
        or mass["derived"]
        or mass["unit"] != "kg"
        or mass["role"] != "环评设计"
        or mass["stage"] != "eia"
        or mass["value"] <= 0
    ):
        return ()
    bound = []
    for field in ("max_fill_kg", "fill_step_kg"):
        records = [
            r
            for r in by_var.values()
            if r["field"] == field
            and r["unit"] == "kg"
            and not r["derived"]
            and all(
                r[k] == mass[k]
                for k in ("document", "facility", "outlet_or_facility", "period", "role", "stage")
            )
        ]
        if len({r["value"] for r in records}) != 1:
            return ()
        bound.append(records[0])
    high, step = (Decimal(str(r["value"])) for r in bound)
    low = Decimal(str(mass["value"]))
    if high <= low or step <= 0 or high - low >= 10000 * step:
        return ()
    return tuple(bound)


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
        fill = _fill_bounds(rows, by_var) if check["status"] == "conflict" else ()
        if check["status"] == "consistent":
            bound = None
        elif not bound and not fill:
            missing.append(
                n["outlet_or_facility"] + "允许的年更换次数上限，或同一设施装填量上限及调整步长"
            )
        # Compare two independent one-control routes. No combined change is implied.
        result, choices = _run(ledger, cid, rows, bound, fill, expand=bool(fill and not bound))
        evaluated = result["search"]["evaluated"]
        routes = {}
        if bound:
            routes["加密更换"] = result["status"]
        if fill:
            other = result
            if bound:
                other, expanded = _run(ledger, cid, rows, bound, fill, expand=True)
                evaluated += other["search"]["evaluated"]
                choices.extend(expanded)
            routes["增加单次装填量"] = other["status"]
        if check["status"] == "consistent":
            status = "capacity_met"
        elif not routes:
            status = "needs_evidence"
        elif choices:
            status = "feasible"
        else:
            status = (
                "infeasible" if all(s == "infeasible" for s in routes.values()) else "needs_evidence"
            )
        scenarios.append(
            dict(
                id=cid,
                facility=n["outlet_or_facility"],
                status=status,
                original=result["original"]["values"],
                physical=result["physical"]["values"],
                evidence=check["evidence"]
                + ([evidence(bound)] if bound else [])
                + [evidence(q) for q in fill],
                routes=routes,
                plans=[c["id"] for c in choices],
                evaluated=evaluated,
            )
        )
        plans.extend(dict(c, facility=n["outlet_or_facility"], constraint=cid) for c in choices)
    if not scenarios and not missing:
        missing.append("同一设施的整套装填量、年更换次数、动态吸附比例和年削减目标")
    if plans:
        status = (
            "partial" if missing or any(s["status"] == "infeasible" for s in scenarios) else "feasible"
        )
        reason = "按原件许可范围分别试算可调参数。只复核吸附容量，未评估费用、其他工况或法定合规。"
    elif missing:
        status = "needs_evidence"
        reason = "需先核实" + "、".join(missing) + "。不代填数据或提出无依据的改造方案。"
    elif any(s["status"] == "infeasible" for s in scenarios):
        status = "infeasible"
        reason = "在原件支持的单项调整范围内未找到可行方案，未评估组合改造。"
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
