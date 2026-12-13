"""污染物账图与根因诊断（基于模型的诊断，Model-Based Diagnosis）。

一份环评报告的“账”可以写成一张图：
- 数量节点（Var）：活性炭装填量、削减量、平衡表各项、固废量……
- 填报（Claim）：报告对某个数量给出的一个取值。同一数量在不同页给出不同取值时，
  就挂多个 Claim；同一取值在多处出现，合并为一个 Claim，出现位置记为它的引用（citations）。
- 守恒关系（Constraint）：把多个数量连起来的等式或不等式，例如“产生量 − 削减量 = 排放量”
  “m·n·s ≥ R”“各分项之和 = 合计”。

把每个 Claim、每张表（整表套用的可能）以及经验性的软约束都看作可能出错的“部件”，
诊断就是找一组先验概率最大（代价最小）的出错部件，使去掉它们之后整张账图自洽。
搜索用 Reiter 的冲突驱动碰集树（HS-tree），按代价做最佳优先：
1. 在当前假设下传播数值（只剩一个未知量的等式直接解出，即“隐含值”），并记录每个值依赖哪些部件；
2. 一旦出现矛盾，把这个矛盾依赖的部件集合作为一个“冲突集”返回；
3. 子节点 = 当前假设 + 冲突集中的一个部件。第一个自洽的节点就是代价最小的诊断，
   之后弹出的自洽节点按代价递增，且跳过已有诊断的超集，保证每个诊断都是极小的。
每个诊断的后验概率按 Π p/(1−p) 归一化得到；每个部件的出错概率是包含它的诊断的后验之和。

复杂度：一次评估是 O(|约束| × 传播轮数)；搜索最坏是 O(b^k)，b 为冲突集大小、k 为诊断大小。
环评账图通常 b ≤ 8、k ≤ 3，一份报告在百毫秒到数秒内完成，并设节点上限兜底。
"""
from __future__ import annotations

import heapq
import time
import itertools
import math
from dataclasses import dataclass, field
from typing import Callable

# ---------------- 先验：填报出错的概率 ----------------
# 依据：同一份报告里，参数表、正文叙述比带推导过程的公式更容易出现笔误或套用；数值越多处一致，越不像笔误。
PRIOR_BY_CONTEXT = {
    "formula": 0.03, "param_table": 0.05, "text": 0.04, "emission_table": 0.04, "hazwaste_table": 0.04,
    "risk_table": 0.05, "balance_table": 0.04, "total_row": 0.03, "llm": 0.10, "injected": 0.04,
}
DEFAULT_PRIOR = 0.04
CITATION_DISCOUNT = 0.7          # 同一取值每多一处引用，出错先验乘 0.7（多处抄录并非完全独立，所以不做指数级衰减到 0）
GROUP_PRIOR = 0.002              # 整张表套用 / 整体出错的先验：约等于同一张表里 2～3 个数同时出错


def cost_of(p: float) -> float:
    p = min(max(p, 1e-6), 0.49)
    return -math.log(p / (1 - p))


@dataclass
class Citation:
    asset_id: str
    page: int
    context: str
    snippet: str = ""
    group: str | None = None      # 所在表格（如 "4-10"），用于“整表出错”部件


@dataclass
class Claim:
    id: str
    var: str
    value: object
    citations: list[Citation] = field(default_factory=list)
    prior: float = DEFAULT_PRIOR

    @property
    def group(self) -> str | None:
        gs = {c.group for c in self.citations}
        return next(iter(gs)) if len(gs) == 1 and None not in gs else None


@dataclass
class Var:
    id: str
    label: str
    unit: str = ""
    numeric: bool = True
    single: bool = True            # 全报告只应有一个取值（多处填报必须一致）
    address: dict | None = None   # 多文档变量的完整寻址，旧单文档变量仍使用短 ID


@dataclass(frozen=True)
class ClaimError:
    """A possible reporting error, never a change to an observed value."""
    claim: str
    evidence: tuple[str, ...]
    prior: float


@dataclass(frozen=True)
class ScopeBridgeAssumption:
    """The provisional equality of two stage totals may not apply."""
    evidence: tuple[str, ...]
    reason: str
    prior: float


@dataclass
class Constraint:
    id: str
    label: str                     # 中文名，如“VOCs 平衡：入方 = 出方”
    formula: str                   # 可读公式
    vars: list[str]
    kind: str                      # eq | ge（lhs ≥ rhs）
    fn: Callable[[dict], tuple[float, float]]   # 给定变量取值 → (lhs, rhs)
    rtol: float = 0.01
    atol: float = 1e-6
    prior: float = 0.0             # >0 表示软约束（经验关系），本身也可能不适用
    source: str = ""               # 关系或系数的出处
    spec: dict | None = None       # replayable domain rule + logical variable bindings
    bridge: ScopeBridgeAssumption | None = None


def _close(a, b, rtol=0.005):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= rtol * max(abs(a), abs(b), 1e-9) + 1e-9
    return a == b


class Ledger:
    def __init__(self, code: str = ""):
        self.code = code
        self.vars: dict[str, Var] = {}
        self.claims: dict[str, Claim] = {}
        self.constraints: dict[str, Constraint] = {}
        self.lifecycle: dict | None = None

    # ---------- 构建 ----------
    def var(self, vid: str, label: str, unit: str = "", numeric: bool = True):
        self.vars.setdefault(vid, Var(vid, label, unit, numeric))
        return vid

    def observe(self, vid: str, value, asset_id: str, page: int, context: str, snippet: str = "",
                group: str | None = None):
        """登记一次填报。同一数量同一取值合并为一个 Claim。"""
        if vid not in self.vars:
            raise KeyError(vid)
        for c in self.claims.values():
            if c.var == vid and (c.value == value if self.vars[vid].address else _close(c.value, value)):
                if all(x.asset_id != asset_id for x in c.citations):
                    c.citations.append(Citation(asset_id, page, context, snippet, group))
                    self._reprior(c)
                return c.id
        cid = f"{vid}#{sum(1 for c in self.claims.values() if c.var == vid) + 1}"
        c = Claim(cid, vid, value, [Citation(asset_id, page, context, snippet, group)])
        self._reprior(c)
        self.claims[cid] = c
        return cid

    def _reprior(self, c: Claim):
        base = min(PRIOR_BY_CONTEXT.get(x.context, DEFAULT_PRIOR) for x in c.citations)
        # 只按不同页面计引用数：同一页的公式行和表格单元格是同一处
        pages = len({x.page for x in c.citations})
        # Several anchors may be joint support or copied claims, not independent evidence.
        c.prior = base if self.vars[c.var].address else base * CITATION_DISCOUNT ** (pages - 1)

    def relate(self, cid: str, label: str, formula: str, vars: list[str], kind: str, fn, rtol=0.01,
               prior: float = 0.0, source: str = "", atol: float = 1e-6):
        if not all(v in self.vars for v in vars):
            return None
        self.constraints[cid] = Constraint(cid, label, formula, vars, kind, fn, rtol, atol, prior, source)
        return cid

    def prune(self):
        """去掉没有任何填报支撑、也连不上两条约束的孤立数量对应的约束（防止空转）。"""
        observed = {c.var for c in self.claims.values()}
        keep = {}
        for k, c in self.constraints.items():
            unknown = [v for v in c.vars if v not in observed]
            if len(unknown) <= 1 or any(sum(v in o.vars for o in self.constraints.values()) > 1 for v in unknown):
                keep[k] = c
        self.constraints = keep
        return self

    def relate_scope(self, cid: str, left: str, right: str, assumption: ScopeBridgeAssumption):
        """Only add a new conditional link. Existing engineering equations stay hard."""
        a, b = (self.vars[k].address or {} for k in (left, right))
        if (cid in self.constraints or cid in self.claims or left == right
                or self.vars[left].unit != self.vars[right].unit or not assumption.reason.strip()
                or not 0 < assumption.prior < 0.5 or len(set(assumption.evidence)) < 2):
            raise ValueError("口径假设需要独立编号、来源和有效先验")
        if (any(not a.get(k) or a[k] != b.get(k) for k in ("project", "scope", "metric"))
                or any(not a.get(k) or not b.get(k) or a[k] == b[k] for k in ("stage", "document"))
                or any(a.get(k) != b.get(k) for k in ("facility", "outlet", "period"))):
            raise ValueError("禁止解除同阶段约束或跨口径假设等值")
        for key in (left, right):
            if not any(c.asset_id in assumption.evidence for claim in self.claims.values()
                       if claim.var == key for c in claim.citations):
                raise ValueError("口径假设缺少两侧锚点")
        self.relate(cid, "跨阶段记载暂按同口径比较", "左侧合计 = 右侧合计（待核假设）",
                    [left, right], "eq", lambda v: (v[left], v[right]), rtol=0,
                    prior=assumption.prior, source=assumption.reason)
        self.constraints[cid].bridge = assumption
        return cid

    def hypothesis(self, component):
        if component in self.claims:
            claim = self.claims[component]
            return ClaimError(component, tuple(c.asset_id for c in claim.citations), claim.prior)
        if component in self.constraints:
            return self.constraints[component].bridge
        return None

    # ---------- 部件 ----------
    def components(self) -> dict[str, float]:
        comps = {cid: c.prior for cid, c in self.claims.items()}
        groups: dict[str, int] = {}
        for c in self.claims.values():
            if c.group:
                groups[c.group] = groups.get(c.group, 0) + 1
        for g, n in groups.items():
            if n >= 2:
                comps[f"表{g}"] = GROUP_PRIOR
        for k, c in self.constraints.items():
            if c.prior > 0:
                comps[k] = c.prior
        return comps

    # ---------- 在一组假设下评估 ----------
    def evaluate(self, faulty: frozenset, want_values: bool = False):
        """返回 (是否自洽, 冲突集, 取值表, 已检查的约束)。取值表：var -> (值, 依赖部件, 来源)。"""
        comps = self.components()
        vals: dict[str, tuple[object, frozenset, str]] = {}
        conflict = None
        # 1) 填报 → 取值；同一数量两个不同取值即冲突
        for cl in self.claims.values():
            if cl.id in faulty or (cl.group and f"表{cl.group}" in faulty and f"表{cl.group}" in comps):
                continue
            sup = frozenset({cl.id} | ({f"表{cl.group}"} if cl.group and f"表{cl.group}" in comps else set()))
            if cl.var in vals:
                if not self.vars[cl.var].single:
                    continue
                v0, s0, _ = vals[cl.var]
                if (v0 != cl.value if self.vars[cl.var].address else not _close(v0, cl.value)):
                    conflict = conflict or (s0 | sup, f"{self.vars[cl.var].label}前后取值不一致")
                continue
            vals[cl.var] = (cl.value, sup, "claim")
        if conflict and not want_values:
            return False, conflict, vals, []
        active = [c for c in self.constraints.values() if c.id not in faulty]
        # 2) 传播：只剩一个未知数的等式，解出隐含值
        changed = True
        while changed and not (conflict and not want_values):
            changed = False
            for c in active:
                if c.kind != "eq":
                    continue
                unknown = [v for v in c.vars if v not in vals]
                if len(unknown) != 1 or not self.vars[unknown[0]].numeric:
                    continue
                x = _solve(c, {k: v[0] for k, v in vals.items()}, unknown[0])
                if x is None:
                    continue
                sup = frozenset().union(*(vals[v][1] for v in c.vars if v in vals))
                if c.prior > 0:
                    sup |= {c.id}
                if x < -1e-9 and conflict is None:          # 物理量不能为负：推出负值本身就是矛盾
                    conflict = (sup, f"{self.vars[unknown[0]].label}推算为负值")
                    if not want_values:
                        break
                vals[unknown[0]] = (x, sup, f"implied:{c.id}")
                changed = True
        # 3) 检查所有变量都已知的约束
        checked = []
        for c in active:
            if any(v not in vals for v in c.vars):
                continue
            ok, lhs, rhs = _holds(c, {k: v[0] for k, v in vals.items()})
            checked.append((c.id, ok, lhs, rhs))
            if ok is False and conflict is None:
                sup = frozenset().union(*(vals[v][1] for v in c.vars))
                if c.prior > 0:
                    sup |= {c.id}
                conflict = (sup, c.label)
        return conflict is None, conflict, vals, checked

    # ---------- 分解：互不相连的子账分别诊断 ----------
    def clusters(self) -> list["Ledger"]:
        parent = {v: v for v in self.vars}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for c in self.constraints.values():
            for v in c.vars[1:]:
                parent[find(v)] = find(c.vars[0])
        groups: dict[str, list[str]] = {}
        for v in self.vars:
            groups.setdefault(find(v), []).append(v)
        out = []
        for vs in groups.values():
            vs = set(vs)
            sub = Ledger(self.code)
            sub.vars = {k: v for k, v in self.vars.items() if k in vs}
            sub.claims = {k: c for k, c in self.claims.items() if c.var in vs}
            sub.constraints = {k: c for k, c in self.constraints.items() if c.vars[0] in vs}
            dup = any(sub.vars[v].single and len({str(c.value) for c in sub.claims.values() if c.var == v}) > 1
                      for v in sub.vars)
            if sub.claims and (sub.constraints or dup):
                out.append(sub)
        return out

    def name(self) -> str:
        labels = [c.label for c in self.constraints.values()]
        names = []
        for key, nm in (("喷塑线", "喷塑线活性炭"), ("活性炭", "活性炭对账"), ("VOCs 平衡", "VOCs 平衡"),
                        ("涂料平衡", "涂料平衡与固废"), ("漆料平衡", "漆料平衡与废过滤棉"), ("过滤棉", "漆料平衡与废过滤棉")):
            if any(key in x for x in labels) and nm not in names and not (nm == "活性炭对账" and "喷塑线活性炭" in names):
                names.append(nm)
        if names:
            return " + ".join(names)
        return next(iter(self.vars.values())).label

    def diagnose(self, **kw) -> dict:
        """整本账的诊断：先分解为互不相连的子账，再逐个诊断，最后汇总根因。"""
        t0 = time.perf_counter()
        subs = [(s, s._diagnose_one(**kw)) for s in self.clusters()]
        clusters = []
        for s, r in subs:
            if r["consistent"]:
                continue
            clusters.append({"name": s.name(), **r})
        root = []
        for c in clusters:
            if not c["diagnoses"]:
                continue
            fixes = {f["component"]: f for d in reversed(c["diagnoses"]) for f in d["fixes"]}
            for fp in c["fault_probability"]:
                if fp["p"] >= 0.3:
                    root.append({"cluster": c["name"], "component": fp["component"], "p": fp["p"],
                                 "desc": fp["desc"], "fix": fixes.get(fp["component"])})
        return {"project": self.code, "n_vars": len(self.vars), "n_claims": len(self.claims),
                "n_constraints": len(self.constraints), "n_components": len(self.components()),
                "n_clusters": len(subs), "inconsistent_clusters": len(clusters),
                "root_causes": root, "clusters": clusters,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1)}

    def _diagnose_one(self, max_diagnoses: int = 40, max_nodes: int = 20000, cost_margin: float = math.log(1000),
                 max_size: int = 4) -> dict:
        comps = self.components()
        ok0, conf0, vals0, checked0 = self.evaluate(frozenset(), want_values=True)
        symptoms = [cid for cid, ok, _, _ in checked0 if ok is False]
        dup = [v for v in self.vars if self.vars[v].single
               and len({str(c.value) for c in self.claims.values() if c.var == v}) > 1]
        symptoms = symptoms + [f"dup:{v}" for v in dup]
        result = {"consistent": ok0, "symptoms": [self._cdesc(c) for c in symptoms],
                  "duplicate_values": [{"var": v, "label": self.vars[v].label,
                                        "values": [self._claim_desc(c) for c in self.claims.values() if c.var == v]} for v in dup],
                  "n_vars": len(self.vars), "n_claims": len(self.claims), "n_constraints": len(self.constraints),
                  "n_components": len(comps), "diagnoses": [], "fault_probability": [], "nodes": 0}
        if ok0:
            return result
        heap = [(0.0, 0, frozenset())]
        seen, found, nodes, tie = set(), [], 0, itertools.count(1)
        best = None
        while heap and nodes < max_nodes and len(found) < max_diagnoses:
            cost, _, D = heapq.heappop(heap)
            if D in seen:
                continue
            seen.add(D)
            if best is not None and cost > best + cost_margin:
                break
            if any(f <= D for f, _ in found):
                continue
            nodes += 1
            ok, conf, _, _ = self.evaluate(D)
            if ok:
                found.append((D, cost))
                best = cost if best is None else best
                continue
            if len(D) >= max_size:
                continue
            for comp in sorted(conf[0]):
                if comp in D or comp not in comps:
                    continue
                D2 = D | {comp}
                if D2 not in seen:
                    heapq.heappush(heap, (cost + cost_of(comps[comp]), next(tie), D2))
        result["nodes"] = nodes
        if not found:
            return result
        w = [math.exp(-(c - found[0][1])) for _, c in found]
        Z = sum(w)
        marg: dict[str, float] = {}
        for (D, c), wi in zip(found, w):
            post = wi / Z
            for comp in D:
                marg[comp] = marg.get(comp, 0.0) + post
            result["diagnoses"].append(self._explain(D, post, c, symptoms))
        result["fault_probability"] = [
            {"component": k, "desc": self._comp_desc(k), "p": round(p, 3)}
            for k, p in sorted(marg.items(), key=lambda x: -x[1])]
        result["next_check"] = self._next_check(found, w)
        return result

    # ---------- 解释 ----------
    def _explain(self, D: frozenset, post: float, cost: float, symptoms: list[str]) -> dict:
        ok, _, vals, checked = self.evaluate(D, want_values=True)
        fixes = []
        for comp in sorted(D):
            if comp in self.claims:
                cl = self.claims[comp]
                v = vals.get(cl.var)
                implied = v[0] if v and v[2].startswith("implied") else (v[0] if v else None)
                how = None
                if v and v[2].startswith("implied"):
                    how = self.constraints[v[2].split(":", 1)[1]].label
                elif v:
                    how = "同一数量的其他填报"
                else:
                    rel = [c for c in self.constraints.values() if cl.var in c.vars and c.id not in D]
                    how = "须满足：" + "；".join(c.formula for c in rel) if rel else None
                fixes.append({"component": comp, "type": "填报", **self._claim_desc(cl),
                              "suggested_value": _fmt(implied), "derived_from": how})
            elif comp in self.constraints and self.constraints[comp].bridge:
                bridge = self.constraints[comp].bridge
                fixes.append({"component": comp, "type": "口径假设", "desc": bridge.reason,
                              "asset_ids": list(bridge.evidence), "prior": bridge.prior})
            elif comp.startswith("表"):
                members = []
                for c in self.claims.values():
                    if c.group and f"表{c.group}" == comp:
                        v = vals.get(c.var)
                        sug = v[0] if v and v[2].startswith("implied") else None
                        members.append({**self._claim_desc(c), "suggested_value": _fmt(sug),
                                        "changed": sug is not None and not _close(sug, c.value, 0.002)})
                fixes.append({"component": comp, "type": "整表", "desc": f"{comp}整体取值存疑（疑似套用或整表错位）",
                              "members": members})
            else:
                c = self.constraints[comp]
                fixes.append({"component": comp, "type": "经验关系", "desc": f"经验关系“{c.label}”在本项目不适用",
                              "formula": c.formula, "source": c.source})
        fixed = []
        for s_ in symptoms:
            if s_.startswith("dup:"):
                v = s_[4:]
                left = {str(c.value) for c in self.claims.values() if c.var == v and c.id not in D
                        and not (c.group and f"表{c.group}" in D)}
                if len(left) <= 1:
                    fixed.append(s_)
            elif s_ in D or any(cid == s_ and okk for cid, okk, _, _ in checked):
                fixed.append(s_)
        return {"faulty": sorted(D), "posterior": round(post, 3), "cost": round(cost, 3),
                "fixes": fixes, "verified_repairs": len(fixed),
                "n_symptoms": len(symptoms)}

    def _next_check(self, found, w) -> dict | None:
        """信息价值：核实哪一处填报，最能区分剩下的几种诊断（期望熵减最大）。"""
        if len(found) < 2:
            return None
        Z = sum(w)
        ps = [x / Z for x in w]
        H = -sum(p * math.log2(p) for p in ps if p > 0)
        cands = sorted({c for D, _ in found for c in D if c in self.claims})
        best = None
        for c in cands:
            p_in = sum(p for (D, _), p in zip(found, ps) if c in D)
            p_out = 1 - p_in
            h = 0.0
            for part, pp in ((True, p_in), (False, p_out)):
                if pp <= 0:
                    continue
                sub = [p / pp for (D, _), p in zip(found, ps) if (c in D) == part]
                h += pp * -sum(q * math.log2(q) for q in sub if q > 0)
            gain = H - h
            if best is None or gain > best["gain_bits"]:
                best = {"component": c, **self._claim_desc(self.claims[c]), "gain_bits": round(gain, 3),
                        "entropy_bits": round(H, 3)}
        return best

    def _claim_desc(self, cl: Claim) -> dict:
        v = self.vars[cl.var]
        return {"var": cl.var, "label": v.label, "value": _fmt(cl.value), "unit": v.unit, "prior": round(cl.prior, 4),
                "pages": sorted({c.page for c in cl.citations}),
                "asset_ids": [c.asset_id for c in cl.citations]}

    def _comp_desc(self, k: str) -> str:
        if k in self.claims:
            d = self._claim_desc(self.claims[k])
            return f"{d['label']} = {d['value']}{d['unit']}（第{'、'.join(map(str, d['pages']))}页）"
        if k in self.constraints:
            if self.constraints[k].bridge:
                return self.constraints[k].bridge.reason
            return f"经验关系：{self.constraints[k].label}"
        return f"{k}整体"

    def _cdesc(self, cid: str) -> dict:
        if cid.startswith("dup:"):
            v = self.vars[cid[4:]]
            return {"id": cid, "label": f"{v.label}前后取值不一致", "formula": "同一数量全报告应只有一个取值"}
        c = self.constraints[cid]
        return {"id": cid, "label": c.label, "formula": c.formula}

    # ---------- 导出 ----------
    def checks(self) -> list[dict]:
        """Do not interpret a lack of diagnosable contradictions as proof of compliance."""
        values = {}
        for c in self.claims.values():
            values.setdefault(c.var, set()).add(c.value)
        rows = []
        for c in self.constraints.values():
            if c.spec and "rule" in c.spec:
                from ecoaudit.core.declarative_dsl import check_constraint
                result = check_constraint(self, c, values)
                rows.append(dict(result, id=c.id, label=c.label, formula=c.formula, variables=c.vars))
                continue
            valid = all(len(values.get(k, ())) == 1 for k in c.vars)
            ok, lhs, rhs = (_holds(c, {k: next(iter(values[k])) for k in c.vars})
                            if valid else (None, None, None))
            rows.append(dict(id=c.id, label=c.label, formula=c.formula, variables=c.vars,
                             status={True: "consistent", False: "conflict", None: "unknown"}[ok],
                             lhs=lhs, rhs=rhs))
        return rows

    def graph(self) -> dict:
        """节点（数量、填报）和边（约束）的结构化表示，供前端或 Mermaid 渲染。"""
        return {**({"lifecycle": self.lifecycle, "checks": self.checks()} if self.lifecycle else {}),
                "vars": [{"id": v.id, "label": v.label, "unit": v.unit,
                          **({"address": v.address} if v.address else {})} for v in self.vars.values()],
                "claims": [{"id": c.id, "var": c.var, **self._claim_desc(c)} for c in self.claims.values()],
                "constraints": [{"id": c.id, "label": c.label, "formula": c.formula, "vars": c.vars, "kind": c.kind,
                                 "soft": c.prior > 0, "source": c.source} for c in self.constraints.values()]}

    def suspect_vars(self, result: dict, p_min: float = 0.3) -> set:
        """诊断结果中出错概率 ≥ p_min 的填报所对应的数量（整表展开为其中被改动的数）。"""
        out = set()
        for c in result.get("clusters", []):
            fixes = {f["component"]: f for d in c["diagnoses"] for f in d["fixes"]}
            for fp in c["fault_probability"]:
                f = fixes.get(fp["component"])
                if fp["p"] < p_min or not f:
                    continue
                if f.get("var"):
                    out.add(f["var"])
                out |= {m["var"] for m in f.get("members", []) if m.get("changed")}
        return out

    def mermaid(self, faulty_vars: set | None = None) -> str:
        ok, _, vals, checked = self.evaluate(frozenset(), want_values=True)
        bad = {cid for cid, okk, _, _ in checked if okk is False}
        known = {cid for cid, okk, _, _ in checked if okk is not None}
        faulty_vars = faulty_vars or set()
        used = {v for c in self.constraints.values() for v in c.vars}
        lines = ["graph LR"]
        nid = {v: f"v{i}" for i, v in enumerate(self.vars)}
        for v in self.vars.values():
            if v.id not in used:
                continue
            vs = sorted({str(_fmt(c.value)) for c in self.claims.values() if c.var == v.id})
            txt = f"{v.label}<br/>{' / '.join(vs) if vs else '（推算）'} {v.unit}".strip()
            lines.append(f'  {nid[v.id]}["{txt}"]')
            if v.id in faulty_vars:
                lines.append(f"  style {nid[v.id]} fill:#fdd,stroke:#c00,stroke-width:2px")
        for i, c in enumerate(self.constraints.values()):
            k = f"c{i}"
            lines.append(f'  {k}{{{{"{c.label}"}}}}')
            style = ("#ffd,#a80" if c.id not in known else "#fee,#c00" if c.id in bad else "#efe,#393")
            fill, stroke = style.split(",")
            lines.append(f"  style {k} fill:{fill},stroke:{stroke}")
            for v in c.vars:
                lines.append(f"  {nid[v]} --- {k}")
        return "\n".join(lines)


def _holds(c: Constraint, vals: dict):
    try:
        lhs, rhs = c.fn(vals)
        if not math.isfinite(lhs) or not math.isfinite(rhs):
            return None, None, None
    except (ArithmeticError, TypeError, KeyError, ValueError):
        return None, None, None
    if c.kind == "eq":
        ok = abs(lhs - rhs) <= c.rtol * max(abs(lhs), abs(rhs), 1e-9) + c.atol
    elif c.kind == "ge":
        ok = lhs >= rhs - abs(rhs) * c.rtol - c.atol
    elif c.kind == "le":
        ok = lhs <= rhs + abs(rhs) * c.rtol + c.atol
    elif c.kind == "lt":
        ok = lhs < rhs
    else:
        raise ValueError(f"Unsupported constraint kind: {c.kind}")
    return ok, lhs, rhs


def _solve(c: Constraint, vals: dict, x: str):
    """一维割线法解 lhs(x) = rhs(x)。环评中的守恒关系对单个变量都是线性或分式线性的，几步即收敛。"""
    def f(t):
        v = dict(vals)
        v[x] = t
        lhs, rhs = c.fn(v)
        return lhs - rhs
    try:
        a, b = 1.0, 1000.0
        fa, fb = f(a), f(b)
        for _ in range(60):
            if fb == fa:
                break
            t = b - fb * (b - a) / (fb - fa)
            a, fa, b, fb = b, fb, t, f(t)
            if abs(fb) < 1e-9 * max(1.0, abs(t)):
                break
        if not math.isfinite(b) or abs(fb) > 1e-6 * max(1.0, abs(b)):
            return None
        return b
    except (ZeroDivisionError, TypeError, KeyError, ValueError, OverflowError):
        return None


def _fmt(v):
    if isinstance(v, float):
        return float(f"{v:.6g}")
    return v
