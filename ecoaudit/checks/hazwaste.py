"""危险废物定性核查（策划书 4.4、5.1 第 4 跳）= mcp-kg-standard::match_hazwaste_code 的 MVP。

不只查代码是否存在，而是逐条核对名录条目的适用条件：
  - 产生工序/来源是否符合条目（如 900-047-49 限于实验室活动）；
  - 排除条件（如 900-252-12 不包括水性漆）；
  - 工艺中出现但固废表未列的废物（如干式过滤器的过滤材料）。
"""
from __future__ import annotations

import re

from ecoaudit.checks.common import ev, finding, load_kg
from ecoaudit.parser.assets import AssetIndex, find_text

HW = load_kg("hazwaste.json")
NUM = r"(\d+(?:\.\d+)?)"


def _hazwaste_table(tables: dict):
    """找“危险废物汇总表”：表头含 危险废物代码 + 产生工序。"""
    for num, rows in tables.items():
        if not rows or not rows[0]:
            continue
        hdr = [c.text if c else "" for c in rows[0]]
        if any("代码" in h for h in hdr) and any("工" in h and "序" in h for h in hdr):
            col = lambda kw: next((i for i, h in enumerate(hdr) if all(k in h for k in kw)), None)
            ci = {"name": col(["名称"]), "code": col(["代码"]), "qty": col(["产生量"]), "proc": col(["工", "序"])}
            items = []
            for r in rows[1:]:
                if ci["name"] is None or len(r) <= max(v for v in ci.values() if v is not None):
                    continue
                if not r[ci["name"]] or not r[ci["code"]]:
                    continue
                items.append({k: r[v] for k, v in ci.items() if v is not None and r[v] is not None})
            return num, items
    return None, []


def check_hazwaste(idx: AssetIndex, tables: dict, code: str, seq0: int) -> list[dict]:
    num, items = _hazwaste_table(tables)
    if not items:
        return []
    out, seq = [], seq0
    std_ref = [HW["source"]]

    # 1) 产生源不符合条目适用条件
    bad = []
    for it in items:
        c = it["code"].text.strip()
        rule = HW["entries"].get(c)
        if not rule or "require_any" not in rule or "proc" not in it:
            continue
        hay = it["proc"].text if rule["field"] == "process" else it["proc"].text + it["name"].text
        if not any(k in hay for k in rule["require_any"]):
            bad.append((it, rule))
    by_code: dict[str, list] = {}
    for it, rule in bad:
        by_code.setdefault(it["code"].text.strip(), []).append((it, rule))
    for c, lst in by_code.items():
        rule = lst[0][1]
        names = "、".join(it["name"].text for it, _ in lst)
        procs = "、".join(sorted({it["proc"].text for it, _ in lst}))
        concl = (f"{names}填报代码 {rule['category']} {c}。该条目为“{rule['desc']}”；"
                 f"这些废物的产生工序为“{procs}”，表内信息未能确认与条目相符，请核对实际来源和成分。")
        evid = []
        for it, _ in lst:
            evid += [ev(it["name"], "废物名称"), ev(it["code"], f"填报代码 {c}"), ev(it["proc"], f"产生工序 {it['proc'].text}")]
        out.append(finding(code, seq, "LOW", "危废代码与产生源待核实", "危废定性", concl, evid,
                           std_ref + [f"{c}：{rule['desc']}"]))
        seq += 1

    # 2) 工艺中出现、固废表未列的废物：干式过滤器过滤材料
    filt = find_text(idx, r"干式过滤器?预处理|干式过滤器")
    listed = any("过滤" in it["name"].text for it in items)
    waste_tables = [rows for rows in tables.values() if rows and rows[0]
                    and any(c and ("代码" in c.text or "固废" in c.text or "副产物" in c.text) for c in rows[0])]
    all_waste_names = [c for rows in waste_tables for r in rows for c in r[:2] if c and "过滤" in c.text]
    if filt and not listed and not all_waste_names:
        reuse = find_text(idx, r"过滤材料具有较高的重复使用性|过滤材料可重复使用")
        concl = (f"第 {'、'.join(str(pg) for pg in sorted({h[0].page for _, h in filt}))} 页提及干式过滤器。"
                 + ("报告提及重复使用过滤材料。" if reuse else "")
                 + "已识别的固废清单中未匹配过滤材料名称，请核对是否采用别名或需补充更换及处置依据。"
                 "请结合实际沾染物性质核对名录适用条件。")
        evid = [ev(h[0], "干式过滤器预处理") for _, h in filt[:2]]
        if reuse:
            evid.append(ev(reuse[0][1][0], "过滤材料可重复使用"))
        evid.append(ev(items[0]["name"], f"危险废物汇总表（表 {num}）首行，供定位"))
        out.append(finding(code, seq, "LOW", "过滤材料的固废去向待核实", "危废定性", concl, evid,
                           std_ref + ["900-041-49：" + HW["entries"]["900-041-49"]["desc"]]))
        seq += 1

    # 3) 排除条件：900-252-12 不包括水性漆
    for it in items:
        c = it["code"].text.strip()
        rule = HW["entries"].get(c, {})
        excl = rule.get("exclude_if_material")
        if not excl:
            continue
        water = [a for a in idx.assets if a.kind == "TBL" and a.table_title and "涂料平衡" in a.table_title
                 and any(k in a.text for k in excl)]
        if not water:
            continue
        concl = (f"{it['name'].text}填报 {rule['category']} {c}。对照名录所列排除条件，"
                 "请核实该条目是否涉及水性漆漆渣、是否分开收集，以及采用该代码的依据。")
        evid = [ev(it["name"], "废物名称"), ev(it["code"], f"填报代码 {c}"), ev(water[0], "水性漆使用情况")]
        out.append(finding(code, seq, "INFO", "水性漆漆渣归类需说明依据", "危废定性", concl, evid,
                           std_ref + [f"{c}：{rule['desc']}"]))
        seq += 1
    return out
