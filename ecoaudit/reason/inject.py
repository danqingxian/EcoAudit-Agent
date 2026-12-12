"""注入错例实验：在真实报告的账图上随机改错一个（或两个）数字，看根因诊断能否把它找出来。

步骤：
1. 清洗：先在真实账图上做诊断，按最可能的诊断把真实错误修正（或去掉），直到整本账自洽，得到“干净账”；
2. 注入：在干净账上随机挑一个参与了守恒关系的填报，按五类常见错误改写：
   - 数量级错（×10 / ÷10）、单位错（×1000 / ÷1000）、相邻数字对调（如 527.4 → 572.4）、
   - 小幅偏差（±5%～30%）、串行抄错（换成同表另一个数）；
3. 诊断：统计 检出率（是否触发任何矛盾）、top-1 / top-3 定位准确率（被改的数是否排在出错概率前 1 / 前 3）；
4. 对照：
   - 基线 S（只看症状）：现有规则检查只报“哪条等式不成立”，人工从该等式涉及的数里随机挑一个当根因；
   - 基线 M（多数表决）：只用“同一数量多处取值”的多数票，不用守恒关系；
   - 本方法：冲突驱动最小碰集 + 先验后验排序。
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import statistics
from pathlib import Path

from ecoaudit.reason.ledger import Ledger, Claim, _close

ERROR_TYPES = ["数量级错", "单位错", "数字对调", "小幅偏差", "串行抄错"]


def clean(L: Ledger, max_rounds: int = 10) -> tuple[Ledger, list[str]]:
    """按最可能的诊断修正真实错误，返回干净账和修正记录。"""
    L = _clone(L)
    log = []
    for _ in range(max_rounds):
        r = L.diagnose()
        if not r["clusters"]:
            return L, log
        for c in r["clusters"]:
            if not c["diagnoses"]:
                continue
            for f in c["diagnoses"][0]["fixes"]:
                comp = f["component"]
                if f["type"] == "填报" and comp in L.claims:
                    if f.get("suggested_value") is not None and isinstance(L.claims[comp].value, float):
                        L.claims[comp].value = float(f["suggested_value"])
                        log.append(f"修正 {f['label']}：{f['value']} → {f['suggested_value']}")
                    else:
                        del L.claims[comp]
                        log.append(f"去掉 {f['label']} = {f['value']}")
                elif f["type"] == "整表":
                    for m in f["members"]:
                        cid = next((k for k, cl in L.claims.items() if cl.var == m["var"] and _close(cl.value, m["value"])), None)
                        if cid and m.get("changed"):
                            L.claims[cid].value = float(m["suggested_value"])
                            log.append(f"修正 {m['label']}：{m['value']} → {m['suggested_value']}")
                elif comp in L.constraints:
                    del L.constraints[comp]
                    log.append(f"去掉不适用的经验关系 {comp}")
        # 合并修正后重复的取值
        _merge_equal(L)
    return L, log


def _merge_equal(L: Ledger):
    by = {}
    for cid, c in list(L.claims.items()):
        key = (c.var, round(c.value, 6) if isinstance(c.value, float) else c.value)
        if key in by:
            L.claims[by[key]].citations += c.citations
            L._reprior(L.claims[by[key]])
            del L.claims[cid]
        else:
            by[key] = cid


def _clone(L: Ledger) -> Ledger:
    M = Ledger(L.code)
    M.vars = dict(L.vars)
    M.claims = {k: copy.copy(c) for k, c in L.claims.items()}
    for c in M.claims.values():
        c.citations = list(c.citations)
    M.constraints = dict(L.constraints)
    return M


def _swap_digits(v: float, rng: random.Random) -> float | None:
    s = f"{v:g}"
    idx = [i for i in range(len(s) - 1) if s[i].isdigit() and s[i + 1].isdigit() and s[i] != s[i + 1]]
    if not idx:
        return None
    i = rng.choice(idx)
    t = s[:i] + s[i + 1] + s[i] + s[i + 2:]
    try:
        return float(t)
    except ValueError:
        return None


def corrupt(L: Ledger, cid: str, kind: str, rng: random.Random) -> float | None:
    v = L.claims[cid].value
    if not isinstance(v, (int, float)) or v == 0:
        return None
    if kind == "数量级错":
        return v * rng.choice([10, 0.1])
    if kind == "单位错":
        return v * rng.choice([1000, 0.001])
    if kind == "数字对调":
        return _swap_digits(v, rng)
    if kind == "小幅偏差":
        return v * (1 + rng.choice([-1, 1]) * rng.uniform(0.05, 0.30))
    if kind == "串行抄错":
        g = L.claims[cid].group
        pool = [c.value for k, c in L.claims.items() if k != cid and isinstance(c.value, float)
                and (c.group == g if g else True) and not _close(c.value, v, 0.01)]
        return rng.choice(pool) if pool else None
    return None


def observable(L: Ledger) -> list[str]:
    """参与了至少一条约束、或与同一数量的其他填报相互印证的数值填报。"""
    used = {v for c in L.constraints.values() for v in c.vars}
    out = []
    for cid, c in L.claims.items():
        if isinstance(c.value, float) and (c.var in used or sum(x.var == c.var for x in L.claims.values()) > 1):
            out.append(cid)
    return out


def _rank(r: dict) -> list[str]:
    """本方法：按出错概率（边际后验）排序的部件；整表部件展开为其中被改动的数。"""
    probs = {}
    for c in r["clusters"]:
        for fp in c["fault_probability"]:
            probs[fp["component"]] = max(probs.get(fp["component"], 0), fp["p"])
    return [k for k, _ in sorted(probs.items(), key=lambda x: (-x[1], x[0]))]


def _tied_top(r: dict, extra: int = 0) -> list[str]:
    """与最高出错概率并列（差 < 0.01）的部件：结构上无法区分的“并列第一”。"""
    probs = {}
    for c in r["clusters"]:
        for fp in c["fault_probability"]:
            probs[fp["component"]] = max(probs.get(fp["component"], 0), fp["p"])
    if not probs:
        return []
    ranked = sorted(probs.values(), reverse=True)
    thr = ranked[min(extra, len(ranked) - 1)] - 0.01
    return [k for k, p in probs.items() if p >= thr]


def _after_checks(r: dict, L: Ledger, truth: set, budget: int = 1) -> list[str]:
    """信息价值策略：按 next_check 建议核实 budget 处填报（由“专家”如实回答对错），据此筛掉不符的诊断后重新排序。"""
    probs = {}
    for c in r["clusters"]:
        ds = [(set(d["faulty"]), d["posterior"]) for d in c["diagnoses"]]
        for _ in range(budget):
            if len(ds) < 2:
                break
            q = _best_question(ds)
            if q is None:
                break
            is_bad = q in truth or (L.claims.get(q) and L.claims[q].group and f"表{L.claims[q].group}" in truth)
            ds = [(D, p) for D, p in ds if (q in D) == bool(is_bad)] or ds
        Z = sum(p for _, p in ds) or 1
        for D, p in ds:
            for comp in D:
                probs[comp] = max(probs.get(comp, 0), 0) + p / Z
    return [k for k, _ in sorted(probs.items(), key=lambda x: (-x[1], x[0]))]


def _best_question(ds):
    import math
    Z = sum(p for _, p in ds)
    ps = [p / Z for _, p in ds]
    H = -sum(p * math.log2(p) for p in ps if p > 0)
    best, bg = None, -1
    for c in sorted({c for D, _ in ds for c in D}):
        h = 0
        for part in (True, False):
            sub = [p for (D, _), p in zip(ds, ps) if (c in D) == part]
            pp = sum(sub)
            if pp > 0:
                h += pp * -sum((q / pp) * math.log2(q / pp) for q in sub if q > 0)
        if H - h > bg:
            best, bg = c, H - h
    return best


def _hit(rank: list[str], L: Ledger, target: str, k: int) -> bool:
    g = L.claims[target].group
    for comp in rank[:k]:
        if comp == target or (g and comp == f"表{g}"):
            return True
    return False


def _baseline_symptom(r: dict, L: Ledger, rng: random.Random) -> list[str]:
    """基线 S：只知道哪些等式不成立，从其涉及的填报里随机排序。"""
    cands = []
    for c in r["clusters"]:
        for s in c["symptoms"]:
            if s["id"].startswith("dup:"):
                var = s["id"][4:]
                cands += [k for k, cl in L.claims.items() if cl.var == var]
            elif s["id"] in L.constraints:
                vs = L.constraints[s["id"]].vars
                cands += [k for k, cl in L.claims.items() if cl.var in vs]
    cands = list(dict.fromkeys(cands))
    rng.shuffle(cands)
    return cands


def _baseline_majority(L: Ledger, rng: random.Random) -> list[str]:
    """基线 M：只用多处取值的多数票，少数派即嫌疑；没有重复取值时无法定位。"""
    sus = []
    for var in sorted({c.var for c in L.claims.values()}):
        cs = [c for c in L.claims.values() if c.var == var]
        if len(cs) > 1:
            cs.sort(key=lambda c: len({x.page for x in c.citations}))
            sus += [c.id for c in cs[:-1]]
    rng.shuffle(sus)
    return sus


def run(L0: Ledger, trials_per_claim: int = 2, seed: int = 0, double: bool = False) -> dict:
    rng = random.Random(seed)
    clean_L, log = clean(L0)
    base = clean_L.diagnose()
    assert not base["clusters"], "清洗后仍不自洽"
    targets = observable(clean_L)
    rows = []
    for cid in targets:
        for kind in ERROR_TYPES:
            for _ in range(trials_per_claim):
                L = _clone(clean_L)
                picks = [cid] + ([rng.choice([t for t in targets if t != cid])] if double and len(targets) > 1 else [])
                ok, hit_ids, site = True, [], "all"
                for p in picks:
                    nv = corrupt(L, p, kind if p == cid else rng.choice(ERROR_TYPES), rng)
                    if nv is None or _close(nv, L.claims[p].value, 0.001):
                        ok = False
                        break
                    cl = L.claims[p]
                    pages = sorted({x.page for x in cl.citations})
                    if len(pages) > 1 and rng.random() < 0.5:
                        # 只在其中一处抄错：把这一页的引用拆成一个新的填报
                        pg = rng.choice(pages)
                        moved = [x for x in cl.citations if x.page == pg]
                        cl.citations = [x for x in cl.citations if x.page != pg]
                        L._reprior(cl)
                        nid = f"{p}~inj"
                        L.claims[nid] = Claim(nid, cl.var, nv, moved)
                        L._reprior(L.claims[nid])
                        hit_ids.append(nid)
                        site = "one"
                    else:
                        cl.value = nv
                        hit_ids.append(p)
                if not ok:
                    continue
                picks = hit_ids
                r = L.diagnose()
                detected = bool(r["clusters"])
                rank = _rank(r) if detected else []
                k_extra = len(picks) - 1
                row = {"target": cid, "label": L.vars[L.claims[picks[0]].var].label, "kind": kind, "detected": detected,
                       "n_picks": len(picks), "site": site}
                for name, rk in (("ours", rank), ("symptom", _baseline_symptom(r, L, rng) if detected else []),
                                 ("majority", _baseline_majority(L, rng))):
                    row[f"{name}_top1"] = all(_hit(rk, L, p, 1 + k_extra) for p in picks)
                    row[f"{name}_top3"] = all(_hit(rk, L, p, 3 + k_extra) for p in picks)
                row["voi1_top1"] = all(_hit(_after_checks(r, L, set(picks), 1), L, p, 1 + k_extra) for p in picks) if detected else False
                row["ours_top1_tie"] = all(_hit(_tied_top(r, k_extra), L, p, 10 ** 6) for p in picks) if detected else False
                row["ms"] = r["elapsed_ms"]
                rows.append(row)
    return {"project": L0.code, "clean_log": log, "n_targets": len(targets), "rows": rows, "summary": summarize(rows)}


def summarize(rows: list[dict]) -> dict:
    def agg(rs):
        det = [r for r in rs if r["detected"]]
        out = {"trials": len(rs), "detected": len(det), "detection_rate": round(len(det) / len(rs), 3) if rs else None}
        for m in ("ours", "symptom", "majority"):
            for k in ("top1", "top3"):
                out[f"{m}_{k}"] = round(sum(r[f"{m}_{k}"] for r in det) / len(det), 3) if det else None
        out["voi1_top1"] = round(sum(r["voi1_top1"] for r in det) / len(det), 3) if det else None
        out["ours_top1_tie"] = round(sum(r["ours_top1_tie"] for r in det) / len(det), 3) if det else None
        out["median_ms"] = round(statistics.median(r["ms"] for r in rs), 1) if rs else None
        return out
    res = {"all": agg(rows)}
    for k in ERROR_TYPES:
        res[k] = agg([r for r in rows if r["kind"] == k])
    res["只错一处"] = agg([r for r in rows if r.get("site") == "one"])
    res["各处一致地错"] = agg([r for r in rows if r.get("site") == "all"])
    return res


def main(argv=None):
    ap = argparse.ArgumentParser(description="账图根因诊断：注入错例实验")
    ap.add_argument("--report", action="append", required=True, help="报告路径，可多次给出（PDF 或文本版 .txt/.docx）")
    ap.add_argument("--code", action="append", required=True)
    ap.add_argument("--trials", type=int, default=2)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--double", action="store_true", help="同时注入两个错误")
    ap.add_argument("--out", default="out/")
    a = ap.parse_args(argv)
    from ecoaudit.reason.builders import load_ledger
    allrows, per = [], {}
    for path, code in zip(a.report, a.code):
        L = load_ledger(path, code)
        res = run(L, a.trials, a.seed, a.double)
        per[code] = {"clean_log": res["clean_log"], "n_targets": res["n_targets"], "summary": res["summary"]}
        allrows += res["rows"]
        print(code, json.dumps(res["summary"]["all"], ensure_ascii=False))
    out = {"setting": {"trials_per_claim_per_type": a.trials, "seed": a.seed, "double": a.double,
                       "error_types": ERROR_TYPES},
           "per_report": per, "overall": summarize(allrows)}
    Path(a.out).mkdir(parents=True, exist_ok=True)
    fn = Path(a.out) / f"ledger_injection{'_double' if a.double else ''}.json"
    fn.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("overall", json.dumps(out["overall"]["all"], ensure_ascii=False))
    print("→", fn)


if __name__ == "__main__":
    main()
