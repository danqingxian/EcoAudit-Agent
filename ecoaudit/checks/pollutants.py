"""特征污染物：成分质量账 + 与执行标准污染物清单比对（策划书 4.3、5.1 第 1 跳），
以及标准适用范围提示（4.5）。

= mcp-chem-msds::compute_component_mass + mcp-kg-standard::query_applicable_standard 的 MVP。
"""
from __future__ import annotations

import re

from ecoaudit.checks.common import ev, finding, load_kg
from ecoaudit.parser.assets import AssetIndex, find_text

STD = load_kg("standards.json")
NUM = r"(\d+(?:\.\d+)?)"


def _norm(name: str) -> str:
    name = name.strip(" 、；;，,：:")
    return STD["synonyms"].get(name, name)


def parse_composition(text: str) -> list[tuple[str, float]]:
    """解析“二甲苯5%、丁醇5%”或“28.2%水；1.6% 二丙二醇丁基醚”两种写法。"""
    t = text.replace(" ", "")
    out = []
    if re.search(r"%[一-鿿\d]", t) and re.match(r"^\d", t):
        for pct, name in re.findall(NUM + r"%([^；;、，,%]+?)(?=[；;、，,]|\d+(?:\.\d+)?%|$)", t):
            out.append((_norm(name), float(pct) / 100))
    else:
        for name, pct in re.findall(r"([^；;、，,%\d]+?)" + NUM + "%", t):
            out.append((_norm(name), float(pct) / 100))
    return out


def component_mass(tables: dict) -> dict:
    """从原辅料表（年用量、成分）与溶剂型涂料成分表计算各物质年投入量。"""
    usage, comp, comp_src, use_src = {}, {}, {}, {}
    for num, rows in tables.items():
        if not rows or not rows[0]:
            continue
        header = "".join(c.text for c in rows[0] if c)
        if "年消耗量" in header:
            hdr = [c.text if c else "" for c in rows[0]]
            ci_name = next((i for i, h in enumerate(hdr) if "名称" in h), None)
            if ci_name is None:
                continue
            ci_use = next(i for i, h in enumerate(hdr) if "年消耗量" in h)
            ci_comp = next((i for i, h in enumerate(hdr) if "成分" in h), None)
            for r in rows[1:]:
                if len(r) <= max(ci_name, ci_use) or not r[ci_name] or not r[ci_use]:
                    continue
                m = re.fullmatch(NUM + r"\s*(t|kg)", r[ci_use].text)
                if not m:
                    continue
                name = re.sub(r"^\d+", "", r[ci_name].text).strip()
                usage[name] = float(m.group(1)) * (1000 if m.group(2) == "t" else 1)
                use_src[name] = r[ci_use]
                if ci_comp is not None and ci_comp < len(r) and r[ci_comp] and "%" in r[ci_comp].text:
                    comp[name] = parse_composition(r[ci_comp].text)
                    comp_src[name] = r[ci_comp]
        elif "主要成分" in header:
            for r in rows[1:]:
                cells = [c for c in r if c]
                if len(cells) >= 2 and "%" in cells[-1].text:
                    name = cells[-2].text.strip()
                    comp[name] = parse_composition(cells[-1].text)
                    comp_src[name] = cells[-1]
    # 原辅料表第 1 列偶有竖排字符混入（如“7水性丙烯酸面 料漆 丙”），用成分表名称做模糊对齐
    for name in list(comp):
        if name not in usage:
            for u in list(usage):
                if name in u or (name[:4] in u):
                    usage[name] = usage.pop(u)
                    use_src[name] = use_src.pop(u)
                    break
    nv = set(STD["non_volatile"])
    fuels = set(STD.get("fuels", []))
    rows, by_sub = [], {}
    for name, cs in comp.items():
        if not cs or sum(w for _, w in cs) > 1.001:
            continue
        if name not in usage or name in fuels or any("纯度" in s for s, _ in cs):
            continue  # 燃料按燃烧废气核算，不计入涂装 VOCs
        vol = [(s, w) for s, w in cs if s not in nv and "树脂" not in s and "颜料" not in s]
        voc = sum(w for _, w in vol) * usage[name]
        rows.append({"material": name, "usage_kg": usage[name], "volatile": vol, "voc_kg": round(voc, 3),
                     "usage_asset": use_src[name], "comp_asset": comp_src[name]})
        for s, w in vol:
            by_sub[s] = by_sub.get(s, 0) + w * usage[name]
    return {"materials": rows, "by_substance": {k: round(v, 3) for k, v in sorted(by_sub.items(), key=lambda x: -x[1])},
            "voc_total_kg": round(sum(r["voc_kg"] for r in rows), 3)}


def check_tvoc(idx: AssetIndex, tables: dict, code: str, seq: int) -> tuple[dict | None, dict]:
    cm = component_mass(tables)
    info = {"component_mass": {k: v for k, v in cm.items() if k != "materials"},
            "materials": [{k: v for k, v in r.items() if not k.endswith("_asset")} for r in cm["materials"]]}
    std = STD["DB32/4439-2022"]
    cites = find_text(idx, r"DB32/4439-2022\)?》?表1")
    cites = cites or find_text(idx, r"DB32/4439")
    if not cites or not cm["materials"]:
        return None, info
    # 报告评价了哪些因子：大气排放标准表中出现的污染物名
    std_rows = [a for a in idx.assets if a.kind == "TBL" and a.table_title and "大气污染物排放标准" in a.table_title]
    evaluated = {k for k in std["table1"] if any(re.match(rf"^{k}(?![系])", a.text.replace(" ", "")) for a in std_rows)}
    mentions_tvoc = bool(find_text(idx, r"TVOC"))
    subs = cm["by_substance"]
    total = cm["voc_total_kg"]
    if not std_rows or not total:
        return None, info
    in_a = {s: v for s, v in subs.items() if s in std["appendix_a"]}
    share_a = sum(in_a.values()) / total
    rec, cum = list(in_a), sum(in_a.values())
    for s, v in subs.items():
        if cum / total >= std["tvoc_share_rule"]["share"]:
            break
        if s not in rec:
            rec.append(s)
            cum += v
    info.update({"evaluated_factors": sorted(evaluated), "tvoc_mentioned": mentions_tvoc,
                 "appendix_a_hits": in_a, "recommended_tvoc": rec, "recommended_share": round(cum / total, 4)})

    if "TVOC" in evaluated or mentions_tvoc:
        return None, info
    names = "、".join(f"{s} {subs[s]:g}" for s in rec)
    concl = (f"报告引用 DB32/4439-2022，已识别的排放标准表中未匹配 TVOC。"
             f"从原辅料成分估算候选挥发性组分投入量 {total:g} kg/a，"
             f"其中列入附录 A 的 {len(in_a)} 种合计 {sum(in_a.values()):g} kg/a（{share_a:.1%}）。"
             f"可优先核实 {names}（kg/a），合计占已识别投入量 {cum / total:.1%}。"
             "原料投入占比不能代替排气中实测质量占比，请复核适用范围及筛选依据。")
    evid = [ev(cites[0][1][0], "引用 DB32/4439-2022")]
    evid += [ev(a, "大气污染物排放标准表（未列 TVOC）") for a in std_rows if a.asset_id.endswith("_CAP")]
    for r in cm["materials"]:
        evid.append(ev(r["comp_asset"], f"{r['material']} 成分"))
        evid.append(ev(r["usage_asset"], f"{r['material']} 年用量 {r['usage_kg']:g} kg"))
    return finding(code, seq, "MEDIUM", "TVOC 评价因子筛选待核实", "特征污染物", concl, evid,
                   [std["table1"]["TVOC"]["note"], std["tvoc_share_rule"]["source"], std["appendix_a_source"],
                    "《建设项目环境影响报告书（表）编制监督管理办法》：评价因子遗漏相关污染物排放标准规定的污染物"],
                   {"tool": "mcp-chem-msds::compute_component_mass", "inputs": {"materials": info["materials"]},
                    "scenarios": [{"label": "成分账", "by_substance": subs, "voc_total_kg": total, "pass": True}]},
                   ["物料年用量与成分：报告原辅料表、溶剂型涂料成分表", std["appendix_a_source"]]), info


def check_component_balance(idx: AssetIndex, info: dict) -> list[dict]:
    """成分账通过项：VOCs 投入 vs 平衡表入方；二甲苯投入 vs 源强表。"""
    out = []
    total = info["component_mass"]["voc_total_kg"]
    if not total:
        return out
    rows = [a for a in idx.assets if a.kind == "TBL" and a.table_title and "VOC" in a.table_title and "平衡" in a.table_title]
    for a in rows:
        m = re.search(r"VOCs?\s*" + NUM, a.text.replace("VOC S", "VOCs"))
        if m:
            v = float(m.group(1))
            out.append({"check": "成分账 VOCs 投入 vs VOCs 平衡表入方", "computed": total, "reported": v,
                        "asset_id": a.asset_id, "pass": abs(v - total) <= 0.01 * v})
            break
    x = info["component_mass"]["by_substance"].get("二甲苯")
    org = [a for a in idx.assets if a.kind == "TBL" and a.table_title and "总量" in a.table_title and a.text.strip().startswith("二甲苯")]
    if x and org and re.search(NUM, org[0].text):
        g = float(re.findall(NUM, org[0].text)[0]) * 1000
        un = [a for a in idx.assets if a.page in (org[0].page, org[0].page + 1) and a.text.strip().startswith("二甲苯")
              and a is not org[0] and a.kind == "TXT"]
        residues = find_text(idx, NUM + r"%的挥发份（" + NUM + r"kg/a）留在漆渣")
        if not residues or not un or not re.search(NUM, un[0].text):
            return out
        u = float(re.findall(NUM, un[0].text)[0]) * 1000
        if g + u <= 0:
            return out
        frac = float(residues[0][0].group(1)) / 100
        resid = frac * x
        tot = g + u + resid
        out.append({"check": f"二甲苯投入 vs 有组织+无组织产生量+估算漆渣残留（假设与挥发份一致，{frac:.1%}）", "asset_ids": [org[0].asset_id, un[0].asset_id, residues[0][1][0].asset_id], "computed": round(x, 2),
                    "reported": round(tot, 2), "deviation": round(abs(tot - x) / x, 4),
                    "capture_efficiency": round(g / (g + u), 4), "pass": abs(tot - x) / x < 0.02})
    return out


def check_standard_scope(idx: AssetIndex, code: str, seq: int) -> dict | None:
    std = STD["DB32/4439-2022"]
    nat = find_text(idx, r"\[?C(\d{4})\]?", [1, 2, 3])
    proj = find_text(idx, r"制造(\d{3,4})", [1, 2, 3])
    # 只认产品语境（“N 万套 / 对 N 套 …车辆…”），避免把园区规划里的“优先引入汽车零部件”当成产品
    veh = find_text(idx, r"\d+(?:\.\d+)?万?套(?:特种)?(?:车辆|汽车)[\u4e00-\u9fff]{0,3}?(?:转向器|零部件|配件)")
    if not nat or not find_text(idx, r"DB32/4439"):
        return None
    major_nat = "C" + nat[0][0].group(1)[:2]
    major_proj = "C" + proj[0][0].group(1)[:2] if proj else None
    msgs = []
    if major_proj and major_proj != major_nat:
        mj = STD["gbt4754_major"]
        msgs.append(f"国民经济行业类别填 C{nat[0][0].group(1)}（{mj.get(major_nat, major_nat)}），建设项目行业类别填 "
                    f"{proj[0][0].group(1)}（{mj.get(major_proj, major_proj)}），两者在 GB/T 4754 中分属不同大类")
    if veh:
        msgs.append(f"产品包含“{veh[0][0].group(0)}”（第 {veh[0][1][0].page} 页），而 DB32/4439-2022 不适用于汽车零部件制造业的工业涂装工序")
    if not msgs:
        return None
    concl = "；".join(msgs) + "。请核实实际行业、工序与 DB32/4439-2022 的适用范围。"
    evid = [ev(nat[0][1][0], f"国民经济行业类别 C{nat[0][0].group(1)}")]
    if proj:
        evid.append(ev(proj[0][1][-1], f"建设项目行业类别 {proj[0][0].group(1)}"))
    if veh:
        evid.append(ev(veh[0][1][0], veh[0][0].group(0)))
    return finding(code, seq, "INFO", "标准适用范围待确认", "标准适用", concl, evid,
                   [std["excluded_source"], "GB/T 4754-2017《国民经济行业分类》"])
