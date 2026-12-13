"""Bounded unit-aware arithmetic and a separate decimal replay for proposed scenarios."""
from __future__ import annotations

import ast
from decimal import Decimal, localcontext
from fractions import Fraction
import math
import operator
import re

from ecoaudit.core.units import Quantity, as_float, number, quantity


def amount(value, unit):
    # Existing ledger variables may carry an empty unit for a ratio.
    if unit in ("s", "秒", "m/s", "米/秒", "kWh", "kWh/年"):
        dims = {"s": (("second", 1),), "秒": (("second", 1),),
                "m/s": (("m/s", 1),), "米/秒": (("m/s", 1),),
                "kWh": (("kWh", 1),), "kWh/年": (("kWh", 1), ("年", -1))}
        return Quantity(number(value), dims[unit])
    return quantity(value, unit or "1")


def convert(value, src, dst):
    term, target = amount(value, src), amount(1, dst)
    term.compatible(target)
    return as_float(term.value / target.value)


def close(a, b):
    return (type(a) in (int, float) and type(b) in (int, float)
            and math.isfinite(a) and math.isfinite(b) and math.isclose(a, b, rel_tol=1e-11, abs_tol=1e-10))


_SIGNS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
_DECIMAL = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


class Expression:
    """Whitelist straight-line calculations. min/max are physical caps, never residual selectors."""

    def __init__(self, expr):
        if type(expr) in (float, int):
            number(expr)
            expr = str(expr)
        if (not isinstance(expr, str) or not 0 < len(expr) <= 320
                or not re.fullmatch(r"[\w. +*/,()\t-]+", expr)):
            raise ValueError("公式须使用变量、十进制数和四则运算或 min/max")
        self.text = expr.strip()
        try:
            self.root = ast.parse(self.text, mode="eval").body
        except SyntaxError as exc:
            raise ValueError("算式无法解析") from exc
        if sum(1 for _ in ast.walk(self.root)) > 112:
            raise ValueError("算式过于复杂")
        self.names = set()
        self._run = self._compile(self.root)

    def _compile(self, node):
        if isinstance(node, ast.Name):
            self.names.add(node.id)
            return lambda vals: vals[node.id]
        if isinstance(node, ast.Constant):
            raw = ast.get_source_segment(self.text, node)
            if not re.fullmatch(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,2})?", raw):
                raise ValueError("只支持十进制常数")
            constant = Quantity(Fraction(raw))
            return lambda vals: constant
        if isinstance(node, ast.BinOp) and type(node.op) in _SIGNS:
            left, right = self._compile(node.left), self._compile(node.right)
            symbol = _SIGNS[type(node.op)]
            return lambda vals: left(vals).combine(right(vals), symbol)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            operand = self._compile(node.operand)
            sign = Quantity(Fraction(-1 if isinstance(node.op, ast.USub) else 1))
            return lambda vals: operand(vals).combine(sign, "*")
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("min", "max")
                and len(node.args) >= 2 and not node.keywords):
            args = [self._compile(arg) for arg in node.args]
            choose = min if node.func.id == "min" else max

            def capped(vals):
                terms = [arg(vals) for arg in args]
                for term in terms[1:]:
                    term.compatible(terms[0])
                return choose(terms, key=lambda t: t.value)

            return capped
        raise ValueError("不支持的算式节点")

    def run(self, quantities):
        return self._run(quantities)

    def replay(self, values, units, target_unit):
        """Re-evaluate the published formula from source values, outside the solver's closures."""
        def factor(unit):
            f = amount(1, unit).value
            return Decimal(f.numerator) / Decimal(f.denominator)

        def walk(node):
            if isinstance(node, ast.Name):
                return Decimal(str(values[node.id])) * factor(units[node.id])
            if isinstance(node, ast.Constant):
                return Decimal(ast.get_source_segment(self.text, node))
            if isinstance(node, ast.BinOp):
                return _DECIMAL[type(node.op)](walk(node.left), walk(node.right))
            if isinstance(node, ast.UnaryOp):
                return -walk(node.operand) if isinstance(node.op, ast.USub) else walk(node.operand)
            if isinstance(node, ast.Call):
                return {"min": min, "max": max}[node.func.id](walk(a) for a in node.args)
            raise ValueError("未知节点")

        with localcontext() as ctx:
            ctx.prec = 50
            return float(walk(self.root) / factor(target_unit))
