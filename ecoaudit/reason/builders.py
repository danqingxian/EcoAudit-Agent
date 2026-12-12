"""从资产索引构建污染物账图。

不重新发明抽取：直接复用各核查模块已有的抽取器（活性炭参数、平衡表、固废表、跨章节危废清单），
把它们抽到的“全部候选值”登记为填报，把核查模块里写死的对账关系登记为约束。
每条约束都写明公式和出处，诊断结果因此可以逐条回溯。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ecoaudit.extract.carbon import extract_carbon_params
from ecoaudit.parser.assets import AssetIndex, find_text
from ecoaudit.parser.loader import chapter_view, read_report
from ecoaudit.reason.ledger import Ledger

KG_C = json.loads((Path(__file__).parent.parent / "knowledge" / "carbon_params.json").read_text(encoding="utf-8"))
NUM = r"(\d+(?:\.\d+)?)"
SRC_CONS = "物料守恒（《建设项目环境影响报告书（表）编制监督管理办法》第二十六条：源强核算）"
SRC_CARBON = KG_C["adsorption_ratio"]["颗粒活性炭"]["source"]

CARBON_VARS = {
    "m_fill_kg": ("m", "活性炭一次装填量", "kg"), "n_per_a": ("n", "年更换次数", "次/a"),
    "s": ("s", "吸附比例", ""), "R_t_per_a": ("R", "VOCs 削减量", "t/a"), "G_t_per_a": ("G", "VOCs 有组织产生量", "t/a"),
    "E_t_per_a": ("E", "VOCs 有组织排放量", "t/a"), "waste_t_per_a": ("W", "废活性炭产生量", "t/a"),
    "max_storage_t": ("Smax", "废活性炭最大存在量", "t"), "c_mg_m3": ("c", "削减浓度", "mg/m³"),
    "Q_m3_h": ("Q", "风量", "m³/h"), "t_h_d": ("t", "日运行时间", "h/d"), "days_per_a": ("D", "年工作天数", "d"),
    "cycle_days_reported": ("T", "报告更换周期", "d"), "carbon_type": ("ctype", "活性炭类型", ""),
}


def _group(idx: AssetIndex, aid: str) -> str | None:
    a = idx.get(aid)
    if a is None or a.kind != "TBL" or not a.table or a.table.startswith("p"):
        return None          # 以 p 开头的是版面切出的无编号表格（多为公式区），不当作独立的表
    return a.table


def _obs(L: Ledger, idx: AssetIndex, var: str, value, aid: str, context: str):
    a = idx.get(aid)
    L.observe(var, value, aid, a.page if a else 0, context, (a.text[:80] if a else ""), _group(idx, aid))


# ---------------- 活性炭子图 ----------------
def add_carbon(L: Ledger, idx: AssetIndex):
    # Avoid treating different stacks as repeated claims about a single unit.
    outlets = set(re.findall(r"(?<![A-Za-z0-9])DA[-_]?\d{2,5}(?!\d)", " ".join(a.text for a in idx.assets), re.I))
    if len({v.upper() for v in outlets}) > 1:
        return
    ms = extract_carbon_params(idx)
    if not ms:
        return
    for m in ms:
        if m.param not in CARBON_VARS:
            continue
        vid, label, unit = CARBON_VARS[m.param]
        L.var(vid, label, unit, numeric=(vid != "ctype"))
        if vid == "D":
            L.vars[vid].single = False      # 多条生产线时各有各的工作天数，不要求全报告唯一
        _obs(L, idx, vid, m.value, m.asset_id, m.context)
    s_off = lambda ct: KG_C["adsorption_ratio"].get(ct, {}).get("s", KG_C["adsorption_ratio_default"]["s"])
    L.relate("C_GRE", "产生量 − 削减量 = 排放量", "G − R = E", ["G", "R", "E"], "eq",
             lambda v: (v["G"] - v["R"], v["E"]), rtol=0.02, source=SRC_CONS)
    L.relate("C_cap", "活性炭吸附能力 ≥ 削减量", "m·n·s ≥ R×1000", ["m", "n", "s", "R"], "ge",
             lambda v: (v["m"] * v["n"] * v["s"], v["R"] * 1000), rtol=0.0, source=SRC_CARBON)
    L.relate("C_waste", "废活性炭量 = 用炭量 + 吸附量", "W×1000 = m·n + R×1000", ["W", "m", "n", "R"], "eq",
             lambda v: (v["W"] * 1000, v["m"] * v["n"] + v["R"] * 1000), rtol=0.05, prior=0.05,
             source="废活性炭（含吸附物）产生量核算惯例")
    L.relate("C_store", "最大存在量 ≈ 一次更换的废炭量", "Smax×1000 ≈ m + R×1000/n", ["Smax", "m", "R", "n"], "eq",
             lambda v: (v["Smax"] * 1000, v["m"] + v["R"] * 1000 / v["n"]), rtol=0.05, prior=0.2,
             source="风险章节最大存在量通常按一个更换周期的贮存量计（经验关系）")
    L.relate("C_cycle", "更换周期公式", "T = m·s ÷ (c·Q·t·10⁻⁶)", ["T", "m", "s", "c", "Q", "t"], "eq",
             lambda v: (v["T"], v["m"] * v["s"] / (v["c"] * v["Q"] * v["t"] * 1e-6)), rtol=0.01,
             source=KG_C["replacement_cycle_upper_bound"]["source"])
    L.relate("C_cover", "更换周期 × 次数 ≥ 年工作天数", "T·n ≥ D", ["T", "n", "D"], "ge",
             lambda v: (v["T"] * v["n"], v["D"]), rtol=0.0, prior=0.05, source="更换频次须覆盖全年运行")
    L.relate("C_days", "削减浓度 × 风量 × 运行时间 = 削减量", "c·Q·t·D·10⁻⁹ = R", ["c", "Q", "t", "D", "R"], "eq",
             lambda v: (v["c"] * v["Q"] * v["t"] * v["D"] * 1e-9, v["R"]), rtol=0.03, prior=0.05, source=SRC_CONS)
    L.relate("C_type", "吸附比例与参考值对照（需复核适用条件）", "s ≤ 参考比例(炭型)", ["s", "ctype"], "ge",
             lambda v: (s_off(v["ctype"]), v["s"]), rtol=0.0, source=SRC_CARBON)


# ---------------- VOCs 平衡子图（报告表） ----------------
def add_vocs_balance(L: Ledger, idx: AssetIndex):
    from ecoaudit.checks.balance import _parse_balance, _table_rows
    rows = _table_rows(idx, ["VOC", "平衡"])
    if not rows:
        return
    ins, outs, totals = _parse_balance(rows)
    if not ins or not outs:
        return
    in_vars = []
    for i, (lab, v, a) in enumerate(ins):
        vid = L.var(f"vin{i}", f"VOCs 平衡·入方·{lab}", "kg/a")
        _obs(L, idx, vid, v, a.asset_id, "balance_table")
        in_vars.append(vid)
    out_vars = {}
    for lab, v, a in outs:
        key = {"进入废气": "vgas", "进入固废": "vsolid", "进入废水": "vwater", "进入产品": "vprod"}.get(lab)
        if not key:
            continue
        L.var(key, f"VOCs 平衡·{lab}", "kg/a")
        _obs(L, idx, key, v, a.asset_id, "balance_table")
        out_vars[key] = lab
    if totals and len(totals[0][1]) >= 2:
        a, nums = totals[0]
        L.var("vtin", "VOCs 平衡·入方合计", "kg/a")
        L.var("vtout", "VOCs 平衡·出方合计", "kg/a")
        _obs(L, idx, "vtin", nums[0], a.asset_id, "total_row")
        L.observe("vtout", nums[-1], a.asset_id + "#out", a.page, "total_row", a.text[:80], _group(idx, a.asset_id))
        L.relate("V_in", "VOCs 平衡：入方各项之和 = 入方合计", "Σ入方 = 入方合计", in_vars + ["vtin"], "eq",
                 lambda v, iv=tuple(in_vars): (sum(v[x] for x in iv), v["vtin"]), rtol=0.005, source=SRC_CONS)
        ov = tuple(out_vars)
        L.relate("V_out", "VOCs 平衡：出方各项之和 = 出方合计", "Σ出方 = 出方合计", list(ov) + ["vtout"], "eq",
                 lambda v, ov=ov: (sum(v[x] for x in ov), v["vtout"]), rtol=0.005, source=SRC_CONS)
        L.relate("V_bal", "VOCs 平衡：入方合计 = 出方合计", "入方合计 = 出方合计", ["vtin", "vtout"], "eq",
                 lambda v: (v["vtin"], v["vtout"]), rtol=0.005, source=SRC_CONS)
    # 正文工序产生量、漆渣残留
    pages = sorted({a.page for _, _, a in outs})
    near = list(range(max(1, pages[0] - 2), pages[0] + 1))
    procs = find_text(idx, r"(调漆|喷漆|烘干|流平|固化|清洗)过程中?VOCs?废?气?产生量为" + NUM + "kg/a", near)
    pvars = []
    for m, hit in procs:
        vid = L.var(f"vp_{m.group(1)}", f"{m.group(1)}工序 VOCs 产生量（正文）", "kg/a")
        _obs(L, idx, vid, float(m.group(2)), hit[0].asset_id, "text")
        pvars.append(vid)
    if pvars and "vgas" in out_vars:
        pv = tuple(pvars)
        L.relate("V_gas", "平衡表“进入废气” = 各工序废气产生量之和", "进入废气 = Σ工序产生量", list(pv) + ["vgas"], "eq",
                 lambda v, pv=pv: (v["vgas"], sum(v[x] for x in pv)), rtol=0.002, source=SRC_CONS)
    resid = find_text(idx, NUM + r"%的挥发份（" + NUM + r"kg/a）留在漆渣", near)
    if resid and "vsolid" in out_vars:
        m, hit = resid[0]
        L.var("vres", "漆渣中残留 VOCs（正文）", "kg/a")
        _obs(L, idx, "vres", float(m.group(2)), hit[0].asset_id, "text")
        L.relate("V_solid", "平衡表“进入固废” = 漆渣残留 VOCs", "进入固废 = 漆渣残留", ["vsolid", "vres"], "eq",
                 lambda v: (v["vsolid"], v["vres"]), rtol=0.002, source=SRC_CONS)
    # 工序产生量之和 ≈ 源强表有组织 + 无组织产生量
    if pvars and "G" in L.vars:
        u = None
        tot_rows = [a for a in idx.assets if a.kind == "TBL" and a.table_title and "总量" in a.table_title
                    and "非甲烷总烃" in a.text]
        if tot_rows:
            for m, hit in find_text(idx, r"废气（无组织）", [tot_rows[0].page, tot_rows[0].page + 1]):
                cand = [a for a in idx.assets if a.page == hit[0].page and "非甲烷总烃" in a.text
                        and a.bbox and hit[0].bbox and abs(a.bbox[1] - hit[0].bbox[1]) < 30
                        and re.search(NUM, a.text)]
                if cand:
                    u = (float(re.findall(NUM, cand[0].text)[0]), cand[0])
                    break
        if u:
            L.var("U", "VOCs 无组织产生量", "t/a")
            _obs(L, idx, "U", u[0], u[1].asset_id, "emission_table")
            pv = tuple(pvars)
            L.relate("V_src", "工序产生量之和 ≈ 源强表有组织 + 无组织产生量", "Σ工序 = (G + U)×1000",
                     list(pv) + ["G", "U"], "eq",
                     lambda v, pv=pv: (sum(v[x] for x in pv), (v["G"] + v["U"]) * 1000), rtol=0.02, prior=0.05,
                     source="源强核算与物料衡算应一致（经验容差 2%）")


# ---------------- 涂料平衡与固废表子图（报告表） ----------------
def add_paint_balance(L: Ledger, idx: AssetIndex, tables: dict | None):
    from ecoaudit.checks.balance import _table_rows
    rows = _table_rows(idx, ["涂料", "平衡"])
    if not rows:
        return
    paints, outs, total, lead_val = [], [], None, None
    for a in rows:
        t = a.text
        if t.startswith("合计"):
            nums = re.findall(NUM, t)
            total = (a, [float(x) for x in nums])
            continue
        pm = re.search(r"([一-鿿A-Za-z]+漆)\s+" + NUM, t)
        if pm:
            paints.append((pm.group(1), float(pm.group(2)), a))
        lead = re.match(NUM + r"（", t)                   # “1850（包括…蒸发的水）”：数值在“进入废气”的上一行
        if lead:
            lead_val = (float(lead.group(1)), a)
        for lab, val in re.findall(r"进入(废气|废水|固废|产品)\s*(" + NUM[1:-1] + r"|/)?", t):
            if lab == "废气" and val == "" and lead_val:
                outs.append((lab, lead_val[0], lead_val[1]))
                lead_val = None
                continue
            outs.append((lab, None if val in ("", "/") else float(val), a))
    blocks, cur = [], None
    for o in outs:
        if o[0] == "废气":
            cur = []
            blocks.append(cur)
        if cur is not None:
            cur.append(o)
    if not paints or len(blocks) != len(paints):
        return
    solid_vars = []
    for k, ((name, qin, a_in), blk) in enumerate(zip(paints, blocks)):
        vin = L.var(f"pin{k}", f"涂料平衡·{name}·投入", "kg/a")
        _obs(L, idx, vin, qin, a_in.asset_id, "balance_table")
        ov = []
        for lab, val, a in blk:
            if val is None:
                continue
            vid = L.var(f"p{k}_{lab}", f"涂料平衡·{name}·进入{lab}", "kg/a")
            _obs(L, idx, vid, val, a.asset_id, "balance_table")
            ov.append(vid)
            if lab == "固废":
                solid_vars.append(vid)
        ovt = tuple(ov)
        L.relate(f"P_bal{k}", f"涂料平衡：{name} 投入 = 各去向之和", f"{name}投入 = Σ去向", [vin] + ov, "eq",
                 lambda v, vin=vin, ovt=ovt: (v[vin], sum(v[x] for x in ovt)), rtol=0.002, source=SRC_CONS)
    # 固废表废漆渣
    if tables and solid_vars:
        L.var("sludge", "废漆渣产生量（固废/危废表）", "t/a")
        n = 0
        for num, trows in tables.items():
            for r in trows:
                cells = [c for c in r if c]
                if cells and cells[0].text.startswith("废漆渣"):
                    nums = [c for c in cells if re.fullmatch(NUM, c.text)]
                    if nums:
                        _obs(L, idx, "sludge", float(nums[-1].text), nums[-1].asset_id, "hazwaste_table")
                        n += 1
        if n:
            sv = tuple(solid_vars)
            L.relate("P_sludge", "涂料平衡“进入固废”之和 = 固废表废漆渣量", "Σ进入固废 = 废漆渣×1000",
                     list(sv) + ["sludge"], "eq", lambda v, sv=sv: (sum(v[x] for x in sv), v["sludge"] * 1000),
                     rtol=0.01, source=SRC_CONS)


# ---------------- 文本版长报告书（淮南） ----------------
def add_text_report(L: Ledger, idx: AssetIndex, routing: dict | None):
    from ecoaudit.checks.cross_chapter import _tables_like, hazwaste_rows
    from ecoaudit.parser.text_report import joined_text, assets_at
    # 1) 漆料平衡列向守恒 + 治理设施去除量
    removal_var = None
    for t in _tables_like(idx, ["漆料平衡", "涂料平衡"]):
        rows = [a for a in idx.assets if a.table == t and not a.asset_id.endswith("_CAP")]
        inp, outs, mode = None, [], None
        for a in rows:
            txt = a.text.strip()
            if txt.startswith("投入"):
                mode, txt = "in", txt[2:].strip()
            if txt.startswith("输出"):
                mode, txt = "out", txt[2:].strip()
            if txt.startswith("合计"):
                if mode == "out":
                    break
                continue
            vals = re.findall(r"(\d+(?:\.\d+)?|/)", txt)
            if mode == "in" and len(vals) >= 4 and inp is None and "/" not in vals[1:4]:
                inp = ([float(v) for v in vals[1:4]], a)
            elif mode == "out" and len(vals) >= 3:
                lab = re.match(r"[一-鿿]+", txt)
                outs.append((lab.group(0) if lab else txt[:6], [0.0 if v == "/" else float(v) for v in vals[-3:]], a))
        if not (inp and outs):
            continue
        for i, col in enumerate(["固份", "VOCs", "水"]):
            vin = L.var(f"pb_in_{col}", f"漆料平衡·投入·{col}", "t/a")
            _obs(L, idx, vin, inp[0][i], inp[1].asset_id, "balance_table")
            ov = []
            for lab, vs, a in outs:
                if not vs[i]:
                    continue
                vid = L.var(f"pb_{lab}_{col}", f"漆料平衡·{lab}·{col}", "t/a")
                _obs(L, idx, vid, vs[i], a.asset_id, "balance_table")
                ov.append(vid)
                if lab.startswith("治理设施去除") and col == "固份":
                    removal_var = vid
            ovt = tuple(ov)
            L.relate(f"PB_{col}", f"漆料平衡：{col}投入 = 各去向之和", f"{col}投入 = Σ去向", [vin] + ov, "eq",
                     lambda v, vin=vin, ovt=ovt: (v[vin], sum(v[x] for x in ovt)), rtol=0.002, source=SRC_CONS)
        break
    # 2) 废过滤棉 = 新棉 + 漆雾；漆雾 = 平衡表去除量
    buf, spans = joined_text([a for a in idx.assets if a.kind == "TXT"])
    m = re.search(r"废过滤棉量约为" + NUM + r"t/a[（(]含漆雾" + NUM + r"t/a", buf)
    m2 = re.search(r"所需的过滤棉约为" + NUM + "t", buf)
    if m:
        aa = assets_at(spans, m.start(), m.end())
        L.var("fw", "废过滤棉产生量", "t/a")
        L.var("fmist", "废过滤棉中含漆雾", "t/a")
        L.observe("fw", float(m.group(1)), aa[0].asset_id, aa[0].page, "text", aa[0].text[:80])
        L.observe("fmist", float(m.group(2)), aa[-1].asset_id + "#mist", aa[-1].page, "text", aa[-1].text[:80])
        if m2:
            ab = assets_at(spans, m2.start(), m2.end())
            L.var("fnew", "新过滤棉用量", "t/a")
            L.observe("fnew", float(m2.group(1)), ab[0].asset_id, ab[0].page, "text", ab[0].text[:80])
            L.relate("F_sum", "废过滤棉 = 新棉 + 漆雾", "废过滤棉 = 新棉 + 含漆雾", ["fw", "fnew", "fmist"], "eq",
                     lambda v: (v["fw"], v["fnew"] + v["fmist"]), rtol=0.005, source=SRC_CONS)
        if removal_var:
            L.relate("F_mist", "平衡表漆雾去除量 = 废过滤棉中含漆雾", "治理设施去除量（固份） = 含漆雾",
                     [removal_var, "fmist"], "eq", lambda v, rv=removal_var: (v[rv], v["fmist"]), rtol=0.03,
                     source=SRC_CONS)
    # 3) 喷塑线活性炭
    g = lambda rx: re.search(rx, buf)
    ms = {"s": g(r"单位重量活性炭吸附" + NUM + "吨废气"), "R": g(r"需要被吸附的有机废气量为" + NUM + "t/a"),
          "boxes": g(r"(\d+)个活性炭箱"), "fill": g(r"一次性装填活性炭按" + NUM + "t"),
          "n": g(r"一年更换(\d+)次")}
    if all(ms[k] for k in ("s", "R", "fill", "n")):
        boxes = int(ms["boxes"].group(1)) if ms["boxes"] else 1
        for key, vid, label, unit, val in (
                ("s", "ps", "喷塑线吸附比例", "", float(ms["s"].group(1))),
                ("R", "pR", "喷塑线需吸附有机废气量", "t/a", float(ms["R"].group(1))),
                ("fill", "pm", "喷塑线总装填量", "t", float(ms["fill"].group(1)) * boxes),
                ("n", "pn", "喷塑线年更换次数", "次/a", float(ms["n"].group(1)))):
            a = assets_at(spans, ms[key].start(), ms[key].end())[0]
            L.var(vid, label, unit)
            L.observe(vid, val, a.asset_id + f"#{vid}", a.page, "text", a.text[:80])
        L.relate("PC_cap", "喷塑线活性炭吸附能力 ≥ 需吸附量", "m·n·s ≥ R", ["pm", "pn", "ps", "pR"], "ge",
                 lambda v: (v["pm"] * v["pn"] * v["ps"], v["pR"]), rtol=0.0, source=SRC_CARBON)
        smax = max(x["s"] for x in KG_C["adsorption_ratio"].values())
        L.relate("PC_s", "吸附比例与参考值对照（需复核适用条件）", f"s ≤ {smax:g}", ["ps"], "ge",
                 lambda v, smax=smax: (smax, v["ps"]), rtol=0.0, source=SRC_CARBON)
    # 4) 仅比较单位一致的年度产生量，避免把周转量或暂存能力计入。
    from ecoaudit.checks.cross_chapter import _body_quantity, _section_pages, _tonne_factor
    from ecoaudit.parser.text_report import table_text
    sec = _section_pages(routing, "工程分析") if routing else None
    txt, sp = joined_text([a for a in idx.assets if a.kind == "TXT" and
                           (not sec or sec[0] <= a.page <= sec[1])])
    for t in _tables_like(idx, ["固体废物", "危险废物", "固废"]):
        head = table_text(idx, t)[0][:130]
        units = re.search(r"(?:产生量|年产生量|产生规模)[（(：:]?(kg/a|kg/年|千克/年|t/a|t/年|吨/年)", head, re.I)
        if not units:
            continue
        for r in hazwaste_rows(idx, t):
            if not r["qty"] or not r["assets"]:
                continue
            vid = L.var(f"hw_{r['canon']}", f"{r['canon']}产生量", "t/a")
            a = r["assets"][0]
            val = float(r["qty"]) * _tonne_factor(units.group(1))
            L.observe(vid, val, a.asset_id, a.page, "hazwaste_table", a.text[:80], _group(idx, a.asset_id))
            body = _body_quantity(r["name"], txt)
            if body:
                value, begin, end = body
                a = assets_at(sp, begin, end)[-1]
                L.observe(vid, value, a.asset_id + "#txt", a.page, "text", a.text[:80])


def build_ledger(idx: AssetIndex, tables: dict | None = None, routing: dict | None = None,
                 code: str | None = None) -> Ledger:
    """各格式共用相同约束。以版面原文作常规核算，以逻辑表行作跨章节核算。"""
    ledger = Ledger(code or idx.project_code)
    add_carbon(ledger, idx)
    add_vocs_balance(ledger, idx)
    add_paint_balance(ledger, idx, tables)
    add_text_report(ledger, chapter_view(idx), routing)
    return ledger.prune()


def build_pdf_ledger(idx: AssetIndex, tables: dict | None = None, code: str | None = None) -> Ledger:
    from ecoaudit.parser.loader import pdf_routing
    return build_ledger(idx, tables, pdf_routing(idx), code)


def build_text_ledger(idx: AssetIndex, routing: dict | None = None, code: str | None = None) -> Ledger:
    return build_ledger(idx, None, routing, code)


def load_ledger(path: str | Path, code: str) -> Ledger:
    return build_ledger(*read_report(path, code), code=code)
