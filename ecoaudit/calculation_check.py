"""Independent, bounded arithmetic. No Python execution, tools or model results are trusted."""
from __future__ import annotations

import ast
from fractions import Fraction
import re

_NUM = re.compile(r"(?:[0-9]{1,24}(?:\.[0-9]{1,24})?|\.[0-9]{1,24})(?:[eE][+-]?[0-9]{1,2})?")
_SYMBOLS = str.maketrans("×÷−＋－＊／（）＝", "*/-+-*/()=")


def _number(x):
    if type(x) not in (int, float, str) or not _NUM.fullmatch(str(x).lstrip("-")):
        raise ValueError("须为有限十进制数")
    return Fraction(str(x))


def _compute(expr, bindings):
    if not isinstance(expr, str) or not 0 < len(expr) <= 300:
        raise ValueError("表达式缺失或过长")
    expr = expr.translate(_SYMBOLS).strip()
    if not re.fullmatch(r"[0-9eE.+*/() \t-]+", expr):
        raise ValueError("仅支持 e0、e1 等证据编号和四则运算")
    tree = ast.parse(expr, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > 96:
        raise ValueError("表达式过于复杂")
    used = set()

    def evaluate(node):
        if isinstance(node, ast.Name) and node.id in bindings:
            used.add(node.id)
            return bindings[node.id]
        if isinstance(node, ast.Constant) and not bindings:
            return _number(ast.get_source_segment(expr, node)), 0
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v, d = evaluate(node.operand)
            return (-v if isinstance(node.op, ast.USub) else v), d
        if isinstance(node, ast.BinOp):
            (a, x), (b, y) = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, (ast.Add, ast.Sub)):
                if x != y:
                    raise ValueError("不同量纲不能直接相加减")
                return (a+b if isinstance(node.op, ast.Add) else a-b), x
            if isinstance(node.op, ast.Mult):
                return a*b, x+y
            if isinstance(node.op, ast.Div):
                return a/b, x-y
        raise ValueError("不允许的运算或没有证据绑定的操作数")
    result, power = evaluate(tree.body)
    if bindings and len(used) < 2:
        raise ValueError("跨档算式必须引用至少两条证据")
    return result, power, used


def verify_calculations(calculation, values: list[dict]) -> list[str]:
    """e0..eN are normalized quantities from verified sources, in submitted order."""
    items = calculation if isinstance(calculation, list) else [calculation]
    if not items or len(items) > 32 or not 2 <= len(values) <= 64:
        return ["缺少可复算算式或证据数量超限"]
    try:
        units = {v["unit"] for v in values}
        if len(units) != 1 or not all(isinstance(u, str) and u for u in units):
            raise ValueError("输入证据须先统一单位")
        unit = next(iter(units))
        bindings = {f"e{i}": (_number(v["value"]), 1) for i, v in enumerate(values)}
    except (ValueError, KeyError, TypeError, ArithmeticError) as exc:
        return [f"重算输入无效 {exc}"]
    errors, referenced = [], set()
    for i, item in enumerate(items):
        try:
            if not isinstance(item, dict) or set(item) != {"expression", "result", "unit"}:
                raise ValueError("须且仅须包含 expression、result 和 unit")
            result, power, used = _compute(item["expression"], bindings)
            referenced.update(used)
            if power not in (0, 1) or item["unit"] != (unit if power else "1"):
                raise ValueError("计算结果单位错误")
            if result != _number(item["result"]):
                raise ValueError("结果与独立重算不符")
        except (ArithmeticError, SyntaxError, ValueError, TypeError, RecursionError) as exc:
            errors.append(f"算式 {i+1} 核验失败 {exc}")
    if set(bindings) != referenced:
        errors.append("算式未覆盖全部取值证据")
    return errors


def verify_numeric_equality(text: str) -> list[str]:
    """Literal numeric arithmetic in legacy text, including chains such as 1+2=3=4."""
    try:
        results = [_compute(expr, {})[0] for expr in text.translate(_SYMBOLS).split("=")]
        if len(results) < 2 or len(set(results)) != 1:
            return ["等式与独立重算不符"]
    except (ArithmeticError, SyntaxError, ValueError, TypeError, RecursionError):
        return ["无法独立重算等式，请改用结构化算式"]
    return []


def verify_legacy(trace) -> list[str]:
    """Keep qualitative legacy notes. Arithmetic assertions always require a replay."""
    if isinstance(trace, list):
        if not 1 <= len(trace) <= 32:
            return ["计算列表为空或过长"]
        return [error for t in trace for error in verify_legacy(t)]
    if isinstance(trace, str):
        text = trace.translate(_SYMBOLS)
        if "=" in text:
            return verify_numeric_equality(text)
        if re.search(r"\d\s*[-+*/]\s*[\d(]", text):
            return ["算式缺少可核验的结果"]
        return []
    if not isinstance(trace, dict):
        return ["计算格式不正确"]
    problems = []
    if "scenarios" in trace:
        from ecoaudit.scenario_check import verify_scenarios
        problems.extend(verify_scenarios(trace))
    for key in ("expression", "formula"):
        if key not in trace:
            continue
        expr = trace[key]
        if not isinstance(expr, str):
            return ["计算表达式必须为文本"]
        expr = expr.translate(_SYMBOLS)
        if ("scenarios" in trace and key == "formula" and "result" not in trace
                and not re.search(r"\d\s*[-+*/]\s*\d|\d\s*=\s*[-+.\d]", expr)):
            continue  # Named physical formula. Its numeric scenarios were replayed above.
        if "result" in trace:
            try:
                _number(trace["result"])
            except (ValueError, ArithmeticError):
                return ["结果不是有限数值"]
            expr += "=" + str(trace["result"])
        problems.extend(verify_numeric_equality(expr))
    if not any(k in trace for k in ("formula", "expression", "scenarios")):
        problems.append("计算缺少可重算的算式或已支持的工具场景")
    if "result" in trace and not any(k in trace for k in ("expression", "formula")):
        problems.append("不能只提供计算结果")
    return problems
