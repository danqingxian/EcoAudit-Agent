"""Exact unit conversion for declarative constraints. No implicit calendar conversions."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
import unicodedata


# factor and base dimension. Preserve item classes so 2 台 and 2 件 cannot be added.
# 箱/次 here count repetitions of an already stated quantity, e.g. kg × cycles/year.
_ATOMS = {
    "1": (1, ""), "比例": (1, ""), "%": (Fraction(1, 100), ""),
    "次": (1, ""), "批": (1, ""), "箱": (1, ""),
    "kg": (1, "kg"), "千克": (1, "kg"), "公斤": (1, "kg"),
    "g": (Fraction(1, 1000), "kg"), "mg": (Fraction(1, 10**6), "kg"),
    "t": (1000, "kg"), "吨": (1000, "kg"),
    "元": (1, "元"), "万元": (10000, "元"), "亿元": (10**8, "元"),
    "m3": (1, "m³"), "立方米": (1, "m³"), "L": (Fraction(1, 1000), "m³"),
    "年": (1, "年"), "a": (1, "年"), "月": (1, "月"), "天": (1, "天"),
    "日": (1, "天"), "d": (1, "天"), "小时": (1, "h"), "h": (1, "h"),
    **{u: (1, u) for u in ("件", "台", "套", "个", "只", "组", "辆", "根", "张", "米")},
}


def number(value) -> Fraction:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("需要有限数值")
    return Fraction(str(value))


def as_float(value: Fraction) -> float:
    out = float(value)
    if not math.isfinite(out) or (value and out == 0):
        raise ValueError("数值超出输出范围")
    return out


@dataclass(frozen=True)
class Quantity:
    value: Fraction
    dims: tuple[tuple[str, int], ...] = ()

    @property
    def unit(self):
        def side(sign):
            return "·".join(u if abs(n) == 1 else f"{u}^{abs(n)}" for u, n in self.dims if n*sign > 0)
        numerator, denominator = side(1) or "1", side(-1)
        return numerator + ("/" + denominator if denominator else "")

    def compatible(self, other):
        if self.dims != other.dims:
            raise ValueError(f"量纲不匹配 {self.unit} 与 {other.unit}")

    def combine(self, other, op):
        if op in ("+", "-"):
            self.compatible(other)
            return Quantity(self.value + (other.value if op == "+" else -other.value), self.dims)
        if op not in ("*", "/"):
            raise ValueError("不支持的运算")
        if op == "/" and not other.value:
            raise ValueError("除数为零")
        dims = dict(self.dims)
        for key, power in other.dims:
            dims[key] = dims.get(key, 0) + (power if op == "*" else -power)
        value = self.value * other.value if op == "*" else self.value / other.value
        return Quantity(value, tuple(sorted((u, p) for u, p in dims.items() if p)))


def quantity(value, unit: str) -> Quantity:
    if not isinstance(unit, str) or not 0 < len(unit) <= 32:
        raise ValueError("缺少合法单位")
    result = Quantity(number(value))
    for i, atom in enumerate(unicodedata.normalize("NFKC", unit).split("/")):
        if atom.strip() not in _ATOMS:
            raise ValueError(f"未知单位 {atom}")
        factor, base = _ATOMS[atom.strip()]
        term = Quantity(Fraction(factor), ((base, 1),) if base else ())
        result = result.combine(term, "/" if i else "*")
    return result
