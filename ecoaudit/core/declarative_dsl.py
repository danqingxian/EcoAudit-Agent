"""Compile the same bounded YAML arithmetic into a replayable check or a Ledger relation."""
from __future__ import annotations

import ast
from copy import deepcopy
from fractions import Fraction
import re

from ecoaudit.core.units import Quantity, as_float, number, quantity

OPERATORS = frozenset({"SUM_BALANCE", "RATIO_CAPACITY_BOUND", "CROSS_DOC_DRIFT", "CONDITION_EXCLUSION"})
_SIGNS = {"eq": "=", "ge": "≥", "le": "≤", "lt": "<"}
_ARITHMETIC = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
_ERRORS = (KeyError, TypeError, ValueError, SyntaxError, ArithmeticError, RecursionError)


def _expression(text, names):
    """Translate a bounded expression to quantity operations. No executable Python."""
    if type(text) in (int, float):
        text = str(text)
    if (not isinstance(text, str) or not 1 <= len(text) <= 256
            or not re.fullmatch(r"[a-zA-Z_0-9.+*/() \t-]+", text)):
        raise ValueError("仅支持字段、数值、括号及四则运算")
    tree = ast.parse(text.strip(), mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 96:
        raise ValueError("算式过长")

    def visit(node):
        if isinstance(node, ast.Name) and not node.id.startswith("_"):
            names.setdefault(node.id, None)
            return lambda values: values[node.id]
        if isinstance(node, ast.Constant):
            source = ast.get_source_segment(text.strip(), node)
            if not re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,2})?", source):
                raise ValueError("仅支持有限十进制常数")
            constant = Quantity(Fraction(source))
            return lambda values: constant
        if isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
            left, right = visit(node.left), visit(node.right)
            sign = _ARITHMETIC[type(node.op)]
            return lambda values: left(values).combine(right(values), sign)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            term = visit(node.operand)
            sign = Quantity(number(-1 if isinstance(node.op, ast.USub) else 1))
            return lambda values: term(values).combine(sign, "*")
        raise ValueError("非法表达式节点")

    return visit(tree.body)


class _Plan:
    def __init__(self, rule):
        if not isinstance(rule, dict) or rule.get("type") not in OPERATORS:
            raise ValueError("未知算子")
        self.rule = rule
        self.drift = rule["type"] == "CROSS_DOC_DRIFT"
        self.op = "lt" if self.drift else rule.get("op", "eq")
        if self.op not in _SIGNS:
            raise ValueError("未知比较方向")
        self.rtol = number(rule.get("rtol", 0))
        self.atol = number(rule.get("atol", 0))
        if self.rtol < 0 or self.atol < 0:
            raise ValueError("容差不能为负")
        self.when, self.exclude = rule.get("when", {}), rule.get("exclude", {})
        for condition in (self.when, self.exclude):
            if not isinstance(condition, dict) or any(
                    not isinstance(k, str) or not k.isidentifier() or
                    type(v) not in (int, float, bool, str) for k, v in condition.items()):
                raise ValueError("条件应为字段与标量值的映射")
            for expected in condition.values():
                if type(expected) in (int, float):
                    number(expected)
        if self.drift:
            self.threshold = number(rule["threshold"])
            self.direction = rule.get("direction", "both")
            if self.threshold <= 0 or self.direction not in ("both", "decrease", "increase"):
                raise ValueError("偏离预警线须为正数，方向为 both、decrease 或 increase")
            if self.rtol or self.atol:
                raise ValueError("偏离预警线不叠加容差")
        names = {}
        self.left = _expression(rule["lhs"], names)
        self.right = _expression(rule["rhs"], names)
        if not names:
            raise ValueError("算式至少须绑定一个事实字段")
        self.inputs = tuple(names)
        self.names = tuple(dict.fromkeys([*names, *self.when, *self.exclude]))

    def formula(self):
        rule = self.rule
        if not self.drift:
            return f"{rule['lhs']} {_SIGNS[self.op]} {rule['rhs']}"
        delta = f"({rule['lhs']} - {rule['rhs']}) / ({rule['rhs']})"
        expr = {"both": f"|{delta}|", "decrease": "-" + delta, "increase": delta}[self.direction]
        return f"{expr} < {rule['threshold']}"

    def evaluate(self, facts):
        if not isinstance(facts, dict):
            raise ValueError("缺少输入映射")
        for condition, excluded in ((self.when, False), (self.exclude, True)):
            for key, expected in condition.items():
                item = facts.get(key)
                if not isinstance(item, dict) or item.get("value") is None:
                    raise ValueError(f"缺少条件 {key}")
                actual = item["value"]
                if isinstance(actual, str) != isinstance(expected, str):
                    raise ValueError(f"条件类型不同 {key}")
                if type(actual) in (int, float):
                    number(actual)
                elif type(actual) not in (str, bool):
                    raise ValueError(f"条件无效 {key}")
                if (actual == expected) == excluded:
                    return dict(status="not_applicable", reason=f"条件不适用或排除 {key}", lhs=None, rhs=None)
        values = {}
        for key in self.inputs:
            item = facts.get(key)
            if not isinstance(item, dict) or item.get("value") is None:
                raise ValueError(f"缺少数值 {key}")
            values[key] = quantity(item["value"], item.get("unit"))
        left, right = self.left(values), self.right(values)
        left.compatible(right)
        lhs, rhs = left.value, right.value
        result = {"unit": left.unit}
        if self.drift:
            if rhs <= 0:
                raise ValueError("偏离度基准必须为正数")
            delta = (lhs - rhs) / rhs
            result.update(actual=as_float(lhs), baseline=as_float(rhs), input_unit=left.unit,
                          unit="1", signed_drift=as_float(delta))
            lhs = {"both": abs(delta), "increase": delta, "decrease": -delta}[self.direction]
            rhs = self.threshold
        if self.op == "eq":
            ok = abs(lhs-rhs) <= self.rtol * max(abs(lhs), abs(rhs), number(1e-9)) + self.atol
        elif self.op == "lt":
            ok = lhs < rhs
        else:
            violation = rhs-lhs if self.op == "ge" else lhs-rhs
            ok = violation <= abs(rhs) * self.rtol + self.atol
        return dict(result, status="consistent" if ok else "conflict", lhs=as_float(lhs), rhs=as_float(rhs))


def required_fields(rule: dict) -> tuple[str, ...]:
    """Aliases in deterministic expression/condition order."""
    return _Plan(rule).names


def evaluate_rule(rule: dict, facts: dict) -> dict:
    """Atomic check. A missing value, unsafe operation or unit mismatch cannot pass."""
    try:
        return _Plan(rule).evaluate(facts)
    except _ERRORS as exc:
        return dict(status="unknown", lhs=None, rhs=None, reason=str(exc)[:160])


def compile_rule(ledger, rule: dict, bindings: dict[str, str], *, cid: str) -> str | None:
    """Snapshot the rule and bind each DSL name to a Ledger variable, not its current value."""
    rule = deepcopy(rule)
    plan = _Plan(rule)
    if not all(k in bindings and bindings[k] in ledger.vars for k in plan.names):
        return None
    if cid in ledger.constraints:
        raise ValueError(f"重复的约束编号 {cid}")
    aliases = {k: bindings[k] for k in plan.names}
    units = {k: ledger.vars[vid].unit for k, vid in aliases.items()}

    def compute(vals):
        facts = {k: {"value": vals[vid], "unit": units[k]} for k, vid in aliases.items() if vid in vals}
        result = plan.evaluate(facts)
        if result["status"] == "not_applicable":
            raise ValueError(result["reason"])
        return result["lhs"], result["rhs"]

    prior = number(rule.get("prior", 0))
    if not 0 <= prior < 1:
        raise ValueError("无效的先验概率")
    ledger.relate(cid, rule.get("label") or rule.get("id") or cid, rule.get("formula") or plan.formula(),
                  list(dict.fromkeys(aliases.values())), plan.op, compute, rtol=as_float(plan.rtol),
                  atol=as_float(plan.atol), prior=as_float(prior), source=rule.get("source", ""))
    ledger.constraints[cid].spec = {"rule": deepcopy(rule), "bindings": dict(aliases)}
    return cid


def check_constraint(ledger, constraint, values: dict[str, set]) -> dict:
    """Replay a compiled check without treating contradictory or absent claims as observed."""
    spec = constraint.spec
    facts = {k: dict(value=next(iter(values[vid])), unit=ledger.vars[vid].unit)
             for k, vid in spec["bindings"].items() if len(values.get(vid, ())) == 1}
    return evaluate_rule(spec["rule"], facts)
