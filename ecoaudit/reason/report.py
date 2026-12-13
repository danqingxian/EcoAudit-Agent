"""根因诊断结果的精简输出（给智能体和疑点清单用）。"""
from __future__ import annotations


def _pages(x: dict) -> str:
    return "、".join(str(p) for p in x.get("pages", []))


def compact(r: dict, top_k: int = 3) -> dict:
    """去掉内部字段，只保留智能体需要引用的内容。"""
    clusters = []
    for c in r["clusters"]:
        ds = []
        for d in c["diagnoses"][:top_k]:
            fixes = []
            for f in d["fixes"]:
                if f["type"] == "填报":
                    fixes.append({"type": "填报", "item": f["label"], "reported": f["value"], "unit": f["unit"],
                                  "pages": f["pages"], "asset_ids": f["asset_ids"][:3],
                                  "suggested_value": f.get("suggested_value"), "derived_from": f.get("derived_from")})
                elif f["type"] == "整表":
                    fixes.append({"type": "整表", "item": f["component"],
                                  "changed": [{"item": m["label"], "reported": m["value"], "suggested_value": m["suggested_value"],
                                               "asset_ids": m["asset_ids"][:1]} for m in f["members"] if m.get("changed")]})
                else:
                    fixes.append({"type": "经验关系", "item": f["desc"], "source": f.get("source")})
            ds.append({"posterior": d["posterior"], "fixes": fixes})
        clusters.append({"name": c["name"], "symptoms": [s["label"] for s in c["symptoms"]],
                         "diagnoses": ds, "next_check": c.get("next_check") and {
                             "item": c["next_check"]["label"], "value": c["next_check"]["value"],
                             "pages": c["next_check"]["pages"], "asset_ids": c["next_check"]["asset_ids"][:2],
                             "info_gain_bits": c["next_check"]["gain_bits"]}})
    return {"method": "污染物账图 + 冲突驱动最小碰集诊断（Model-Based Diagnosis）",
            "graph": {"quantities": r["n_vars"], "claims": r["n_claims"], "relations": r["n_constraints"],
                      "sub_ledgers": r["n_clusters"], "inconsistent": r["inconsistent_clusters"]},
            "root_causes": [{"sub_ledger": x["cluster"], "item": x["desc"], "fault_probability": x["p"],
                             "suggested_value": (x.get("fix") or {}).get("suggested_value"),
                             "derived_from": (x.get("fix") or {}).get("derived_from")} for x in r["root_causes"]],
            "clusters": clusters, "elapsed_ms": r["elapsed_ms"]}


def to_markdown(r: dict) -> str:
    L = ["## 账图根因诊断", "",
         f"把报告中的 {r['n_claims']} 处数值填报、{r['n_constraints']} 条守恒关系建成账图，分解为 {r['n_clusters']} 本子账，"
         f"其中 {r['inconsistent_clusters']} 本不自洽。程序寻找能解释各项冲突的最小填报项组合"
         f"（冲突驱动最小碰集，耗时 {r['elapsed_ms']} ms）。候选排序依据预设权重和核算关系，尚未经真实错例校准。", ""]
    if not r["clusters"]:
        L.append("已建立的关系中未定位到矛盾。未能建账的项目仍待复核。")
        return "\n".join(L) + "\n"
    for c in r["clusters"]:
        L.append(f"**{c['name']}**：不成立的关系 {len(c['symptoms'])} 条（" + "；".join(s["label"] for s in c["symptoms"]) + "）")
        L.append("")
        L.append("| 待核实的位置 | 报告值 | 由守恒关系推得的候选值 | 候选排序 |")
        L.append("|---|---|---|---|")
        fixes = {f["component"]: f for d in reversed(c["diagnoses"]) for f in d["fixes"]}
        previous = None
        for position, fp in enumerate(c["fault_probability"][:5], start=1):
            if fp["p"] < 0.1:
                continue
            if fp["p"] != previous:
                rank, previous = position, fp["p"]
            f = fixes.get(fp["component"], {})
            if f.get("type") == "填报":
                sug = f.get("suggested_value")
                sug_s = f"{sug:g}" if isinstance(sug, float) else (str(sug) if sug is not None else "—")
                why = f"（{f['derived_from']}）" if f.get("derived_from") else ""
                L.append(f"| {f['label']}（第 {_pages(f)} 页） | {f['value']} {f['unit']} | {sug_s}{why} | {rank} |")
            elif f.get("type") == "整表":
                ch = [m for m in f["members"] if m.get("changed")]
                s = "；".join(f"{m['label']} {m['value']}→{m['suggested_value']:g}" for m in ch[:3] if isinstance(m["suggested_value"], float))
                L.append(f"| {f['component']}整表（疑似套用或错位） | — | {s or '—'} | {rank} |")
            else:
                L.append(f"| {fp['desc']} | — | — | {rank} |")
        nc = c.get("next_check")
        if nc:
            L.append("")
            L.append(f"为区分这些候选解释，建议核实 {nc['label']} = {nc['value']}（第 {_pages(nc)} 页）。"
                     f"模型预计可减少 {nc['gain_bits']:.2f} bit 的不确定性。")
        L.append("")
    return "\n".join(L) + "\n"
