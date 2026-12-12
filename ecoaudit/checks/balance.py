"""平衡表自洽与跨表对账（策划书 4.2(2)、5.1 第 2 跳）。

1. VOCs 平衡表：入方 = 出方；出方各项须与正文工序产生量、漆渣残留量、源强表一致。
2. 涂料平衡表“进入固废”合计 vs 固废汇总表废漆渣产生量。
"""
from __future__ import annotations

import re

from ecoaudit.checks.common import ev, finding
from ecoaudit.parser.assets import AssetIndex, find_text

NUM = r"(\d+(?:\.\d+)?)"
PAIR = re.compile(r"(进入[一-鿿]+|合计|[A-Za-z一-鿿]+)\s+(" + r"\d+(?:\.\d+)?|/|—" + r")")


def _table_rows(idx: AssetIndex, title_kw: list[str]):
    rows = [a for a in idx.assets if a.kind == "TBL" and a.table_title
            and all(k in a.table_title for k in title_kw) and not a.asset_id.endswith("_CAP")]
    return rows


def _parse_balance(rows):
    ins, outs, totals = [], [], []
    for a in rows:
        t = a.text.replace("VOC S", "VOCs")
        if t.startswith("合计"):
            nums = re.findall(NUM, t)
            totals.append((a, [float(x) for x in nums]))
            continue
        for lab, val in PAIR.findall(t):
            if val in ("/", "—") or lab in ("入方", "出方"):
                continue
            (outs if lab.startswith("进入") else ins).append((lab, float(val), a))
    return ins, outs, totals


def check_vocs_balance(idx: AssetIndex, code: str, seq: int) -> dict | None:
    rows = _table_rows(idx, ["VOC", "平衡"])
    if not rows:
        return None
    if len({a.table for a in rows}) != 1:
        return None  # 不将多张独立的平衡表合并求和。
    ins, outs, totals = _parse_balance(rows)
    if not ins or not outs:
        return None
    in_total = sum(v for _, v, _ in ins)
    out_sum = sum(v for _, v, _ in outs)
    stated_out = totals[0][1][-1] if totals and totals[0][1] else None
    if abs(out_sum - in_total) <= 0.01 * in_total:
        return None

    pages = sorted({a.page for _, _, a in outs})
    near = list(range(max(1, pages[0] - 2), pages[0] + 1))
    procs = find_text(idx, r"(调漆|喷漆|烘干|流平|固化|清洗)过程中?VOCs?废?气?产生量为" + NUM + "kg/a", near)
    resid = find_text(idx, NUM + r"%的挥发份（" + NUM + r"kg/a）留在漆渣", near)
    proc_sum = round(sum(float(m.group(2)) for m, _ in procs), 3)
    resid_v = float(resid[0][0].group(2)) if resid else None

    # 源强表（排放总量表）：有组织 + 无组织 非甲烷总烃产生量
    src = None
    tot_rows = [a for a in idx.assets if a.kind == "TBL" and a.table_title and "总量" in a.table_title
                and "非甲烷总烃" in a.text]
    if tot_rows and re.search(NUM, tot_rows[0].text):
        org_a = tot_rows[0]
        g_org = float(re.findall(NUM, org_a.text)[0])
        u = None
        for m, hit in find_text(idx, r"废气（无组织）", [org_a.page, org_a.page + 1]):
            cand = [a for a in idx.assets if a.page == hit[0].page and "非甲烷总烃" in a.text
                    and len(a.bbox or []) > 1 and len(hit[0].bbox or []) > 1 and re.search(NUM, a.text)
                    and abs(a.bbox[1] - hit[0].bbox[1]) < 30]
            if cand:
                u = (float(re.findall(NUM, cand[0].text)[0]), cand[0])
                break
        src = {"organized_t": g_org, "organized_asset": org_a,
               "unorganized_t": u[0] if u else None, "unorganized_asset": u[1] if u else None}

    out_map = {lab: (v, a) for lab, v, a in outs}
    gas = out_map.get("进入废气")
    solid = out_map.get("进入固废")
    diag = []
    if gas and abs(gas[0] - in_total) < 1e-6 and solid and proc_sum and abs(solid[0] - proc_sum) < 0.01:
        diag.append(f"“进入废气”填的是入方总量 {in_total:g}，“进入固废”与已识别的 {len(procs)} 道工序废气产生量之和相同，为 {proc_sum:g}，请核实是否错位")
    expected = None
    if proc_sum and resid_v is not None and abs(proc_sum + resid_v - in_total) <= 0.01 * in_total:
        expected = {"进入废气": proc_sum, "进入固废": resid_v}
    src_note = ""
    if proc_sum and src and src["unorganized_t"] is not None:
        tot = (src["organized_t"] + src["unorganized_t"]) * 1000
        src_note = (f"；源强表非甲烷总烃产生量有组织 {src['organized_t']} t/a + 无组织 {src['unorganized_t']} t/a = "
                    f"{tot:.1f} kg/a，与 {proc_sum:g} 相差 {abs(tot - proc_sum) / proc_sum:.2%}，需确认两种统计口径是否可比")

    concl = f"已识别的 VOCs 平衡表入方 {in_total:g} kg/a，出方各项之和 {out_sum:g} kg/a。"
    if stated_out is not None:
        concl += f"表内出方合计栏为 {stated_out:g} kg/a。"
    if diag:
        concl += diag[0] + "。"
    if expected:
        concl += (f"按正文工序产生量（{'+'.join(m.group(2) for m, _ in procs)}={proc_sum:g}）和漆渣残留 {resid_v:g} kg/a，"
                  f"出方应为“进入废气 {proc_sum:g}、进入固废 {resid_v:g}”，合计 {proc_sum + resid_v:g}，与入方吻合" + src_note + "。")
    concl += "请核实表内统计范围、原始数据和排放量计算。"

    evid = [ev(a, f"{lab} {v:g}") for lab, v, a in ins + outs]
    if totals:
        evid.append(ev(totals[0][0], "合计栏"))
    for m, hit in procs:
        evid.append(ev(hit[0], f"{m.group(1)}工序 VOCs {m.group(2)} kg/a"))
    if resid:
        evid.append(ev(resid[0][1][0], f"漆渣残留 {resid_v:g} kg/a"))
    if src:
        evid.append(ev(src["organized_asset"], f"有组织非甲烷总烃产生量 {src['organized_t']} t/a"))
        if src["unorganized_asset"]:
            evid.append(ev(src["unorganized_asset"], f"无组织非甲烷总烃产生量 {src['unorganized_t']} t/a"))
    return finding(code, seq, "MEDIUM", "VOCs 平衡表不成立", "守恒对账", concl, evid,
                   ["《建设项目环境影响报告书（表）编制监督管理办法》第二十六条（源强核算）"],
                   {"tool": "mcp-env-calc::check_mass_balance", "inputs": {"in": in_total, "out_items": {k: v[0] for k, v in out_map.items()},
                    "process_sum": proc_sum, "residual": resid_v},
                    "scenarios": [{"label": "报告填报", "out_sum": out_sum, "pass": False},
                                  {"label": "按正文更正", "out": expected, "pass": bool(expected)}]},
                   ["工序产生量与漆渣残留量：报告正文", "非甲烷总烃产生量：报告源强表"])


def check_paint_sludge(idx: AssetIndex, tables: dict, code: str, seq: int) -> dict | None:
    rows = _table_rows(idx, ["涂料", "平衡"])
    solid = []
    for a in rows:
        m = re.search(r"进入固废\s+" + NUM, a.text)
        if m:
            solid.append((float(m.group(1)), a))
    if not solid or len({a.table for _, a in solid}) > 1:
        return None
    s_sum = round(sum(v for v, _ in solid), 3)
    sludge = None
    for num, trows in tables.items():
        for r in trows:
            cells = [c for c in r if c]
            if cells and cells[0].text.startswith("废漆渣"):
                nums = [c for c in cells if re.fullmatch(NUM, c.text)]
                if nums:
                    sludge = (float(nums[-1].text) * 1000, nums[-1], cells[0])
        if sludge and "固废" in "".join(c.text for c in trows[0] if c):
            break
    if not sludge or not s_sum:
        return None
    diff = s_sum - sludge[0]
    if abs(diff) <= 0.01 * s_sum:
        return None
    concl = (f"涂料平衡表“进入固废”{len(solid)} 项合计 {s_sum:g} kg/a，固废汇总表废漆渣 {sludge[0] / 1000:g} t/a，"
             f"相差 {abs(diff):.1f} kg/a（约 {abs(diff) / s_sum:.1%}），跨表数值不一致。")
    evid = [ev(a, f"进入固废 {v:g} kg/a") for v, a in solid] + [ev(sludge[1], f"废漆渣 {sludge[0] / 1000:g} t/a")]
    return finding(code, seq, "INFO", "涂料平衡与固废表漆渣量不一致", "守恒对账", concl, evid,
                   ["《建设项目环境影响报告书（表）编制监督管理办法》第二十六条（源强核算）"],
                   {"tool": "mcp-env-calc::check_mass_balance", "inputs": {"paint_balance_solid_kg": s_sum, "hazwaste_sludge_kg": sludge[0]},
                    "scenarios": [{"label": "差值", "diff_kg": round(diff, 3), "pass": False}]},
                   [f"涂料平衡表 {solid[0][1].table} 与固废表 {sludge[1].table}"])
