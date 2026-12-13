"""Read-only, finite-domain repair sandbox over a selected, versioned ledger.

The reported state, engineering counterfactuals and evidence-supported corrections
are separate objects. No operation here changes a Var, Claim, source or snapshot.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
from graphlib import TopologicalSorter, CycleError
from itertools import product
import math
import re

from ecoaudit.core.domain_registry import digest
from ecoaudit.core.units import as_float, number
from ecoaudit.reason.counterfactual_math import Expression, amount, close, convert
from ecoaudit.reason.ledger import Ledger, _holds

PERMISSIONS = {"LOCKED", "CORRIGIBLE", "TUNABLE", "DERIVED"}
OBJECTIVES = ("fixed", "adjustment", "operation", "disposal")
DEFAULT_WEIGHTS = (
    {"fixed": 1, "adjustment": 1, "operation": 1, "disposal": 1},
    {"fixed": 4, "adjustment": 2, "operation": 1, "disposal": 1},
    {"fixed": 1, "adjustment": 1, "operation": 3, "disposal": 3},
)
_ERRORS = (ArithmeticError, TypeError, ValueError, KeyError)
_BATCH = {"次", "批", "次/年", "次/a", "批/年", "批/a", "箱", "件", "台", "套"}


def _anchors(claim, var, settings):
    provided = settings.get("anchors", [])
    anchors = {a.get("asset_id"): deepcopy(a) for a in provided}
    if claim:
        for citation in claim.citations:
            key = citation.asset_id.partition("#")[0]
            row = anchors.setdefault(key, {})
            if row.get("page", citation.page) != citation.page:
                raise ValueError(f"引证页码不符 {key}")
            table = re.search(r"_TBL(.+?)_R", key)
            row.update(asset_id=key, page=citation.page)
            row.setdefault("document", (var.address or {}).get("document") or key.split("_P")[0])
            row.setdefault("table", citation.group or (table[1] if table else None))
    return list(anchors.values())


def _domain(settings):
    raw = settings.get("domain")
    if raw is None:
        if "min" not in settings or "max" not in settings:
            raise ValueError("可调参数需有限域或上下界及步长")
        low, high, step = (number(settings.get(k, 1)) for k in ("min", "max", "step"))
        if step <= 0 or high < low:
            raise ValueError("上下界或步长无效")
        size = (high-low)//step + 1
        if size > 100000:
            raise ValueError("单参数取值过多，请增大步长")
        raw = [as_float(low + i*step) for i in range(size)]
    if not isinstance(raw, (list, tuple)) or not raw:
        raise ValueError("可调参数缺少离散候选")
    options = list(dict.fromkeys(as_float(number(v)) for v in raw))
    settings.setdefault("min", min(options))
    settings.setdefault("max", max(options))
    if number(settings["max"]) < number(settings["min"]):
        raise ValueError("设备上限小于下限")
    return [x for x in sorted(options) if _bounded(settings, x)]


def _bounded(settings, value):
    integral = settings.get("integer") or settings["unit"] in _BATCH
    return (settings.get("min", -math.inf) <= value <= settings.get("max", math.inf)
            and (not integral or float(value).is_integer()))


def _alternatives(model, key, config):
    anchors = {a.get("asset_id") for a in config["anchors"]}
    choices = {}
    for alt in config.get("alternatives", []):
        value = as_float(number(alt["value"]))
        ids = list(dict.fromkeys(alt.get("asset_ids", [])))
        if (not ids or not any(anchors) or not alt.get("reason") or not _bounded(config, value)
                or any(not aid or aid in anchors or (key, aid) not in model.support
                       or not close(value, model.support[key, aid]) for aid in ids)):
            model.notes.append(f"{key} 勘误候选缺少独立同指标依据或超出边界")
            continue
        if not close(value, model.raw[key]):
            choices[value] = dict(value=value, asset_ids=ids, reason=alt["reason"])
    return choices


class _Model:
    def __init__(self, ledger, scenario):
        self.ledger = ledger
        self.cfg = deepcopy(scenario["variables"])
        if not self.cfg:
            raise ValueError("场景缺少变量")
        self.notes = []
        self.blockers = []
        self.units, self.raw, self.aliases, self.support = {}, {}, {}, {}
        self.tunable, self.correct, self.expr = {}, {}, {}
        self.costs = scenario.get("costs", {})
        if set(self.costs) - {"operation", "disposal"}:
            raise ValueError("运行与处置费须单列")
        self.scope = dict(unbound=[], advisory=[])
        self.bindings = {}
        claims = defaultdict(list)
        count_correctable = sum(c.get("permission") == "CORRIGIBLE" for c in self.cfg.values())
        for claim in ledger.claims.values():
            claims[claim.var].append(claim)
        for key, c in self.cfg.items():
            if not key.isidentifier() or c.get("permission") not in PERMISSIONS:
                raise ValueError(f"非法别名或权限 {key}")
            perm = c["permission"]
            vid = c.get("var", key if key in ledger.vars else None)
            var = ledger.vars.get(vid)
            if vid is not None and not var:
                raise ValueError(f"{key} 引用了不存在的账图变量")
            c["var"] = vid
            c.setdefault("label", var.label if var else key)
            unit = c["unit"] = c.get("unit", var.unit if var else "") or "1"
            self.units[key] = unit
            claim = None
            if var:
                if vid in self.aliases:
                    raise ValueError("一个账图变量不能被重复绑定")
                self.aliases[vid] = key
                nature = str((var.address or {}).get("nature", ""))
                if "实测" in nature or "已核实" in nature:
                    c["verified"] = True
                rows = claims.get(vid, [])
                if "claim_id" in c:
                    claim = ledger.claims.get(c["claim_id"])
                    if not claim or claim.var != vid:
                        raise ValueError(f"{key} 引用的填报版本不匹配")
                elif len(rows) == 1:
                    claim = rows[0]
                elif len(rows) > 1:
                    raise ValueError(f"{key} 存在多处冲突，须指定 claim_id")
                if claim:
                    actual = convert(claim.value, var.unit, unit)
                    if "value" in c and not close(c["value"], actual):
                        raise ValueError(f"{key} 原值与所选填报不一致")
                    c.update(value=actual, claim_id=claim.id)
                    self.bindings[key] = claim.id
                for other in rows:
                    for anchor in other.citations:
                        aid = anchor.asset_id.partition("#")[0]
                        self.support[key, aid] = convert(other.value, var.unit, unit)
            if c.get("verified") and perm != "LOCKED":
                raise ValueError(f"{key} 已核实或实测事实必须锁定")
            if perm != "TUNABLE" and ("domain" in c or "step" in c):
                raise ValueError(f"{key} 不允许自主取值")
            if perm != "CORRIGIBLE" and "alternatives" in c:
                raise ValueError(f"{key} 不允许勘误")
            if perm != "DERIVED" and "expr" in c:
                raise ValueError(f"{key} 不是派生量")
            c["anchors"] = _anchors(claim, var, c)
            if not c["anchors"] and perm != "DERIVED":
                self.notes.append(f"{key} 为场景输入，未作为已核实的原件事实")
            if c.get("value") is not None:
                c["value"] = as_float(number(c["value"]))
            for limit in ("min", "max"):
                if limit in c:
                    c[limit] = as_float(number(c[limit]))
            if c.get("min", -math.inf) > c.get("max", math.inf):
                raise ValueError("参数上下限冲突")
            self.raw[key] = c.get("value")
            if perm == "DERIVED":
                expr = Expression(c["expr"])
                if not expr.names or not expr.names <= self.cfg.keys():
                    raise ValueError(f"{key} 派生公式未绑定已有变量")
                self.expr[key] = expr
            if perm == "TUNABLE":
                self.tunable[key] = _domain(c)
                self._cost_parameters(key)
            if perm == "CORRIGIBLE":
                self._cost_parameters(key)
                for item in scenario.get("evidence", []):
                    aid = item["asset_id"]
                    metric = item.get("variable", key if count_correctable == 1 else None)
                    if metric != key or (key, aid) in self.support or not var:
                        continue
                    # A caller cannot manufacture support by supplying an id and
                    # a matching number. Rebind to a second claim on the ledger.
                    base = var.address or {}
                    for other in ledger.claims.values():
                        candidate = ledger.vars[other.var]
                        address = candidate.address or {}
                        if not base.get("metric") or not base.get("project"):
                            continue
                        if any(base.get(f)!=address.get(f) for f in
                               ("project","metric","outlet","facility","line","period")):
                            continue
                        if not any(t.asset_id.partition("#")[0]==aid for t in other.citations):
                            continue
                        actual = convert(other.value,candidate.unit,unit)
                        if close(convert(item["value"],item["unit"],unit),actual):
                            self.support[key,aid] = actual
                self.correct[key] = _alternatives(self, key, c)
        try:
            dependencies = {k: sorted(e.names & self.expr.keys()) for k, e in self.expr.items()}
            self.order = list(TopologicalSorter(dependencies).static_order())
        except CycleError as exc:
            raise ValueError("派生量依赖成环") from exc
        self.constraints = []
        for i, row in enumerate(scenario.get("constraints", [])):
            a, b = Expression(row["lhs"]), Expression(row["rhs"])
            phase = row.get("phase", "physical")
            op = row.get("op", "eq")
            if phase not in ("physical", "compliance") or op not in ("eq", "le", "ge", "lt", "gt"):
                raise ValueError("场景约束方向或阶段无效")
            self.constraints.append((row.get("id", f"rule_{i}"), a, b, op, phase, row))
        self.ledger_checks = []
        phases = scenario.get("ledger_phases", {})
        if set(phases) - ledger.constraints.keys():
            raise ValueError("未找到指定的账图约束")
        for cid, c in ledger.constraints.items():
            phase = phases.get(cid, "advisory" if c.prior else "physical")
            if not (phase in ("physical", "compliance") or (c.prior and phase == "advisory")):
                raise ValueError("硬约束不能降级为建议")
            if set(c.vars) <= self.aliases.keys():
                self.ledger_checks.append((c, phase))
                if phase == "advisory":
                    self.scope["advisory"].append(cid)
            else:
                self.scope["unbound"].append(cid)
        self.baseline = self.recalculate(self.raw)
        for kind in ("operation", "disposal"):
            alias = self.costs.get(kind)
            if alias is None:
                self.notes.append(f"{kind} 未提供成本参数，在目标中不计该项")
            elif alias not in self.expr:
                raise ValueError(f"{kind} 缺少可重算的年成本基线")
            elif self.baseline.get(alias) is None:
                self.blockers.append(f"{kind} 无法计算年成本基线，请核对原参数、分母及单位")
            else:
                convert(self.baseline[alias], self.units[alias], "元/年")

    def _cost_parameters(self, key):
        c = self.cfg[key]
        if number(c.get("fixed_cost", 0)) < 0:
            raise ValueError("固定成本不能为负值")
        fallback = abs(self.raw[key] or 0) or abs(c.get("max", 0)-c.get("min", 0)) or 1
        c.setdefault("scale", fallback)
        if number(c["scale"]) <= 0:
            raise ValueError("调整尺度必须为正值")

    def recalculate(self, source, *, replay=False):
        values = dict(source)
        terms = {k: amount(v, self.units[k]) for k, v in source.items()
                 if v is not None and k not in self.expr}
        for key in self.order:
            e = self.expr[key]
            try:
                result = e.run(terms)
                factor = amount(1, self.units[key])
                result.compatible(factor)
                value = as_float(result.value / factor.value)
                if replay and not close(value, e.replay(values, self.units, self.units[key])):
                    raise ValueError("派生量独立重算不一致")
                values[key], terms[key] = value, result
            except _ERRORS:
                values[key] = None
        return values

    def checks(self, values, *, reported=False, replay=False):
        output = []
        terms = {k: amount(v, self.units[k]) for k, v in values.items() if v is not None}
        expected = self.recalculate(values, replay=replay) if reported or replay else values
        for key, c in self.cfg.items():
            v = values.get(key)
            if v is None:
                output.append(dict(id="missing:"+key, label=c["label"], phase="physical",
                                   status="unknown", reason="缺少原值、派生输入或无法计算"))
            elif "min" in c or "max" in c or c.get("integer") or c["permission"] == "TUNABLE":
                output.append(dict(id="bounds:"+key, label=c["label"], phase="physical",
                                   status="consistent" if _bounded(c, v) else "conflict",
                                   value=v, minimum=c.get("min"), maximum=c.get("max")))
            if key in self.expr and v is not None:
                rhs = expected[key]
                output.append(dict(id="derived:"+key, label=c["label"], phase="physical",
                                   formula=self.expr[key].text, lhs=v, rhs=rhs, unit=self.units[key],
                                   status="unknown" if rhs is None else "consistent" if close(v, rhs) else "conflict"))
        for cid, left, right, op, phase, row in self.constraints:
            check = dict(id=cid, label=row.get("label", cid), phase=phase, op=op,
                         formula=f"{left.text} {op} {right.text}")
            try:
                a, b = left.run(terms), right.run(terms)
                if left.names and right.names:
                    a.compatible(b)
                # A bare threshold facing a single variable uses that variable's
                # display unit. Compound expressions are already in base units.
                lhs_factor = rhs_factor = 1.
                if not left.names and right.text in self.units:
                    scale = amount(1, self.units[right.text])
                    a, lhs_factor = a.combine(scale, "*"), as_float(scale.value)
                elif not right.names and left.text in self.units:
                    scale = amount(1, self.units[left.text])
                    b, rhs_factor = b.combine(scale, "*"), as_float(scale.value)
                lhs, rhs = as_float(a.value), as_float(b.value)
                if replay and (not close(lhs, left.replay(values, self.units, "1")*lhs_factor)
                               or not close(rhs, right.replay(values, self.units, "1")*rhs_factor)):
                    raise ValueError("约束独立重算不一致")
                rtol, atol = number(row.get("rtol", 0)), number(row.get("atol", 0))
                if min(rtol, atol) < 0:
                    raise ValueError("负容差")
                diff = a.value - b.value
                margin = atol*number(lhs_factor * rhs_factor) + abs(b.value)*rtol
                ok = {"ge": diff >= -margin, "le": diff <= margin, "eq": abs(diff) <= margin,
                      "lt": diff < 0, "gt": diff > 0}[op]
                check.update(lhs=lhs, rhs=rhs, unit=a.unit if left.names else b.unit,
                             status="consistent" if ok else "conflict")
            except _ERRORS as exc:
                check.update(status="unknown", reason=str(exc)[:128])
            output.append(check)
        for c, phase in self.ledger_checks:
            check = dict(id=c.id, label=c.label, phase=phase, formula=c.formula)
            try:
                bound = {v: convert(values[k], self.units[k], self.ledger.vars[v].unit)
                         for v in c.vars for k in [self.aliases[v]]}
                if c.spec and "rule" in c.spec:
                    from ecoaudit.core.declarative_dsl import check_constraint
                    check.update(check_constraint(self.ledger, c, {v: {x} for v,x in bound.items()}))
                else:
                    ok, lhs, rhs = _holds(c, bound)
                    check.update(lhs=lhs, rhs=rhs, status={True:"consistent", False:"conflict", None:"unknown"}[ok])
            except _ERRORS as exc:
                check.update(status="unknown", reason=str(exc)[:128])
            output.append(check)
        return output

    def objectives(self, values, kind):
        result = dict.fromkeys(OBJECTIVES, 0.)
        for key in self.tunable if kind == "engineering" else self.correct:
            start, end, c = self.raw[key], values[key], self.cfg[key]
            if close(start, end):
                continue
            result["fixed"] += c.get("fixed_cost", 0)
            result["adjustment"] += abs(end-start) / c.get("scale", abs(start) or 1)
        if kind == "engineering":
            for category, key in self.costs.items():
                current = convert(values[key], self.units[key], "元/年")
                baseline = convert(self.baseline[key], self.units[key], "元/年")
                result[category] = current-baseline
        if not all(math.isfinite(x) for x in result.values()):
            raise ValueError("成本超出数值范围")
        return {k: round(x, 10) for k, x in result.items()}

    def blast(self, values):
        edits = []
        for key, new in values.items():
            c, old = self.cfg[key], self.raw[key]
            if new is None or c["permission"] == "LOCKED" or close(old, new):
                continue
            if old is None and close(new, self.baseline[key]):
                continue
            dependencies = sorted(self.expr[key].names) if key in self.expr else []
            support = self.correct.get(key, {}).get(new, {})
            for anchor in c["anchors"] or [{}]:
                edits.append(dict(variable=key, label=c["label"], permission=c["permission"],
                                  chapter=anchor.get("chapter", c.get("chapter")), page=anchor.get("page"),
                                  table=anchor.get("table"), asset_id=anchor.get("asset_id"),
                                  document=anchor.get("document"), old_value=old, new_value=new,
                                  original_estimate=self.baseline[key] if old is None else None,
                                  unit=self.units[key], formula=c.get("expr"), dependencies=dependencies,
                                  linked=bool(anchor.get("asset_id")), support=support))
        return edits

    def frame(self, values, *, reported=False, replay=False):
        checks = self.checks(values, reported=reported, replay=replay)
        hard = [r for r in checks if r["phase"] != "advisory"]
        unknown = any(r["status"] == "unknown" for r in hard)
        failures = [r for r in hard if r["status"] in ("conflict", "unknown")]
        return dict(values=values, checks=checks, feasible=not failures, unknown=unknown,
                    physical_feasible=not any(r["phase"] == "physical" for r in failures))

    def plan(self, frame, kind):
        values = frame["values"]
        identity = digest(dict(bindings=self.bindings, kind=kind, values=values,
                               snapshot=(self.ledger.lifecycle or {}).get("snapshot_version")))
        modified = any(not close(values[k], self.raw[k]) for k in self.tunable)
        return dict(frame, id=identity[:16], kind=kind, physical_effect=kind == "engineering" and modified,
                    objectives=self.objectives(values, kind), blast_radius=self.blast(values))


def _verify(model, plan):
    """Start with immutable claims. Reconstruct permitted controls and replay all downstream values."""
    errors = []
    try:
        kind, submitted = plan["kind"], plan["values"]
        if kind not in ("engineering", "report_only") or submitted.keys() != model.raw.keys():
            raise ValueError("方案字段不完整")
        source = dict(model.raw)
        choices = model.tunable if kind == "engineering" else model.correct
        for key, options in choices.items():
            value = submitted[key]
            number(value)
            if value not in options and not (kind == "report_only" and value == source[key]):
                raise ValueError(f"{key} 的值不在许可域内")
            source[key] = value
        if kind == "report_only" and source == model.raw:
            raise ValueError("缺少有效勘误")
        values = model.recalculate(source, replay=True)
        for key in submitted:
            if not close(values[key], submitted[key]):
                errors.append(f"{key} 不满足变量权限或独立重算")
        verified = model.frame(values, replay=True)
        if not verified["feasible"]:
            errors.append("物理或修复约束未通过独立复核")
        elif not errors:
            expected = model.plan(verified, kind)
            for field, value in expected.items():
                if field not in plan or digest(plan[field]) != digest(value):
                    errors.append(f"方案字段 {field} 与独立复核不符")
    except (ArithmeticError, TypeError, ValueError, KeyError, AttributeError) as exc:
        errors.append(str(exc)[:200])
    return dict(passed=not errors, errors=errors)


def verify_states(ledger, scenario, result):
    """Independently replay the raw and physical frames and all linked edit rows."""
    model = _Model(ledger,scenario)
    expected = model.frame(dict(model.raw),reported=True)
    errors = []
    if digest(expected)!=digest(result["original"]) or digest(model.cfg)!=digest(result["variables"]):
        errors.append("原始值、引证、约束或变量权限不符")
    frame = result["physical"]
    base = dict(model.raw)
    if frame.get("projected"):
        for k,domain in model.tunable.items():
            if frame["values"][k] not in domain:
                errors.append("物理态取值越界")
            base[k] = frame["values"][k]
    calculated = model.recalculate(base,replay=True)
    projection = model.frame(calculated,replay=True)
    projection["blast_radius"] = model.blast(calculated)
    if any(digest(frame.get(k))!=digest(v) for k,v in projection.items()):
        errors.append("物理态值、约束或关联章节与独立重算不符")
    return dict(passed=not errors,errors=errors)


def verify_plan(ledger: Ledger, scenario: dict, plan: dict) -> dict:
    """Public proof step for the Studio/API. No solver state or client-supplied checks are trusted."""
    return _verify(_Model(ledger, scenario), plan)


def _dominates(a, b):
    return all(a[k] <= b[k] for k in OBJECTIVES) and any(a[k] < b[k] for k in OBJECTIVES)


def _insert(front, candidate):
    obj = candidate["objectives"]
    if any(_dominates(row["objectives"], obj) for row in front):
        return
    front[:] = [row for row in front if not _dominates(obj, row["objectives"])]
    front.append(candidate)


def _preferences(front, weights):
    """Select representative optima without losing unsupported points of the finite frontier."""
    if not front:
        return []
    lows = {k: min(p["objectives"][k] for p in front) for k in OBJECTIVES}
    scales = {k: max(p["objectives"][k] for p in front)-lows[k] or 1 for k in OBJECTIVES}
    result = []
    for w in weights:
        if not isinstance(w, dict) or set(w)-set(OBJECTIVES) or not w:
            raise ValueError("偏好权重需按四个目标给出")
        if any(number(x) < 0 for x in w.values()) or not sum(w.values()):
            raise ValueError("偏好权重须为非负且至少一项为正")

        def score(plan):
            return sum(w.get(k, 0)*(plan["objectives"][k]-lows[k])/scales[k] for k in OBJECTIVES)

        best = min(front, key=lambda p: (score(p), p["id"]))
        result.append(dict(weights=dict(w), id=best["id"], score=round(score(best), 10)))
    return result


def _diagnosis(ledger, scenario):
    if "diagnosis" in scenario:
        return deepcopy(scenario["diagnosis"])
    report = ledger.diagnose()
    return {"inconsistent_clusters": report["inconsistent_clusters"],
            "root_causes": [{k: r[k] for k in ("component", "desc")} for r in report["root_causes"]]}


def _cost_basis(model):
    # A projected physical state can differ from the unmodified operating point.
    fields = {kind: dict(alias=alias, unit=model.units[alias]) for kind, alias in model.costs.items()}
    original = {kind: convert(model.baseline[alias], model.units[alias], "元/年")
                if model.baseline.get(alias) is not None else None for kind, alias in model.costs.items()}
    return dict(unit="元/年", fields=fields, annual_baseline=original,
                basis="按原运行参数重算，未投影、未修复。",
                objectives="工程方案 operation、disposal 为年增量，等于方案年总额减原参数年基准。未配置费用不计。",
                report_only="仅改报告，不改变运行。费用目标中的零不代表免费运行。")


def plan_summary(plan, basis):
    """Show every engineering point, including non-recommended operating quantities."""
    if not plan:
        return None
    totals = increments = None
    if plan["kind"] == "engineering":
        totals, increments = {}, {}
        for kind, field in basis["fields"].items():
            totals[kind] = convert(plan["values"][field["alias"]], field["unit"], basis["unit"])
            increments[kind] = plan["objectives"][kind]
    return dict(id=plan["id"], kind=plan["kind"], physical_effect=plan["physical_effect"],
                objectives=plan["objectives"], values=plan["values"], verified=plan["verified"],
                annual_total=totals, annual_increment=increments, edits=len(plan["blast_radius"]))


def solve_counterfactual(ledger: Ledger, scenario: dict) -> dict:
    """Exhaust a bounded product; only verified non-dominated designs can be recommended."""
    model = _Model(ledger, scenario)
    original = model.frame(dict(model.raw), reported=True)
    physical = model.frame(dict(model.baseline), replay=True)
    physical["blast_radius"] = model.blast(model.baseline)
    limits = scenario.get("max_evaluations", 20000)
    if type(limits) is not int or not 1 <= limits <= 100000:
        raise ValueError("搜索上限须在 1–100000 内")
    branches = {"engineering": model.tunable}
    if model.correct:
        branches["report_only"] = {k: [model.raw[k], *choices] for k, choices in model.correct.items()}
    expected = sum(math.prod(map(len, opts.values())) - int(kind == "report_only")
                   for kind, opts in branches.items())
    search = dict(domains=model.tunable, combinations=expected, limit=limits, evaluated=0, feasible=0,
                  complete=False, preferences=[], corrections=0, failed_checks={}, rejected=0)
    notes = list(model.notes)
    if model.scope["unbound"]:
        notes.append("仅复核所选变量覆盖的约束，未绑定约束另列")
    notes.append("离散域条件推演，未签发法定合规结论。勘误只作用于报告副本。")
    result = dict(status="unknown", variables=model.cfg, original=original, physical=physical,
                  repair=None, pareto=[], corrections=[], blast_radius=[], diagnosis=_diagnosis(ledger, scenario),
                  cost_inputs=dict(model.costs), cost_basis=_cost_basis(model),
                  scope=model.scope, search=search, errors=[], limitations=notes,
                  snapshot_version=(ledger.lifecycle or {}).get("snapshot_version"), legal_determination=None)
    if expected > limits:
        result["errors"].append("离散组合超出预算，请缩小搜索域或增大步长，未宣称无解")
        return result
    if model.blockers:
        result["errors"].extend(model.blockers)
        return result
    if any(model.raw[k] is None for k in set(model.tunable) | set(model.correct)):
        result["errors"].append("缺少调整前的原始参数，须补证后才能评估调整幅度")
        return result
    failures, uncertain, nearest = Counter(), False, None
    for kind, domains in branches.items():
        for settings in product(*domains.values()):
            source = {**model.raw, **dict(zip(domains, settings))}
            if kind == "report_only" and source == model.raw:
                continue
            search["evaluated"] += 1
            frame = model.frame(model.recalculate(source))
            if kind == "engineering" and not physical["physical_feasible"] and frame["physical_feasible"]:
                costs = model.objectives(frame["values"], kind)
                distance = (costs["adjustment"], costs["fixed"])
                if nearest is None or distance < nearest[0]:
                    nearest = (distance, source)
            if not frame["feasible"]:
                uncertain |= frame["unknown"]
                failures.update(r["id"] for r in frame["checks"]
                                if r["phase"] != "advisory" and r["status"] in ("conflict", "unknown"))
                continue
            if kind == "report_only":
                search["corrections"] += 1
                result["corrections"].append(model.plan(frame, kind))
            else:
                search["feasible"] += 1
                _insert(result["pareto"], model.plan(frame, kind))
    search.update(complete=True, failed_checks=dict(failures))
    if nearest is not None:
        # The closest physically attainable operating point may still miss
        # the compliance target. Preserve the raw baseline and its costs.
        trial = model.frame(model.recalculate(nearest[1], replay=True), replay=True)
        if trial["physical_feasible"]:
            result["physical"] = dict(trial, blast_radius=model.blast(trial["values"]), projected=True)
            notes.append("原参数未通过物理校验，物理态展示调整幅度最小的可行工况")
    for key in ("pareto", "corrections"):
        for candidate in result[key]:
            verification = _verify(model, candidate)
            if not verification["passed"]:
                search["rejected"] += 1
                result["errors"].extend(verification["errors"])
            candidate["verified"] = verification["passed"]
        result[key] = [p for p in result[key] if p["verified"]]
    if search["rejected"]:
        notes.append("存在独立复核失败的方案，未签发最优性判断")
        search["complete"] = False
        return result
    front = result["pareto"]
    if front:
        preferred = _preferences(front, scenario.get("weights") or DEFAULT_WEIGHTS)
        best = next(p for p in front if p["id"] == preferred[0]["id"])
        search["preferences"] = preferred
        result.update(status="feasible", repair=deepcopy(best), blast_radius=deepcopy(best["blast_radius"]))
    elif result["corrections"]:
        result.update(status="report_only")
    elif uncertain or (not expected and physical["unknown"]):
        result["errors"].append("存在无法计算的硬约束，需补证或核对单位及分母")
    else:
        result.update(status="infeasible")
        result["errors"].append("所列设备、运行边界与整数批次内无可行方案")
    return result
