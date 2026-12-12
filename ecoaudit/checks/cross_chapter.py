"""场景二：长篇报告书跨章节对账（策划书 5.2）。

资产按“物料—工序—治理设施—废物”串起来后，各项对账都是确定性计算：
  A 漆料平衡（列向守恒）              B 漆雾去除量 vs 废过滤棉含漆雾量
  C 喷塑线活性炭（吸附比例、更换周期）  D 活性炭运行方式（脱附再生 vs 更换处置）关联复核
  E 同一危废在不同章节的代码            F 危废清单完整性与产生量（正文 vs 表格、第 3 章 vs 第 5 章）
"""
from __future__ import annotations

import re

from ecoaudit.calc.carbon import CarbonScenario, audit_activated_carbon, replacement_cycle_days
from ecoaudit.checks.common import ev, finding, load_kg
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.text_report import assets_at, joined_text, table_text

NUM = r"(\d+(?:\.\d+)?)"
KG_C = load_kg("carbon_params.json")
HW = load_kg("hazwaste.json")
HW_SYNONYM = {"废润滑油": "废机油", "废漆料罐、桶": "废漆料等包装桶", "废漆料桶": "废漆料等包装桶"}
REF_SRC = "《建设项目环境影响报告书（表）编制监督管理办法》第二十六条（源强核算、措施可行性论证）"


def _canon(name: str) -> str:
    return HW_SYNONYM.get(name, name)


def _tables_like(idx, kw_any):
    return sorted({a.table for a in idx.assets if a.table and a.table_title and any(k in a.table_title for k in kw_any)})


def _section_pages(routing, title_kw):
    for s in (routing or {}).get("core", []):
        if title_kw in s["title"]:
            return s["page_start"], s["page_end"]
    return None


# ---------------- A. 漆料平衡 ----------------
def check_paint_balance(idx: AssetIndex) -> dict | None:
    for t in _tables_like(idx, ["漆料平衡", "涂料平衡"]):
        rows = [a for a in idx.assets if a.table == t and a.kind == "TBL" and not a.asset_id.endswith("_CAP")]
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
        if inp and outs:
            cols = ["固份", "VOCs", "水"]
            sums = [round(sum(o[1][i] for o in outs), 3) for i in range(3)]
            ok = all(abs(sums[i] - inp[0][i]) <= 0.001 * max(inp[0][i], 1) for i in range(3))
            return {"check": f"漆料平衡（表 {t}）列向守恒", "pass": ok,
                    "detail": {c: {"投入": inp[0][i], "出方之和": sums[i],
                                   "出方": {o[0]: o[1][i] for o in outs if o[1][i]}} for i, c in enumerate(cols)},
                    "asset_ids": [inp[1].asset_id] + [o[2].asset_id for o in outs]}
    return None


# ---------------- B. 漆雾去向 vs 废过滤棉 ----------------
def check_filter_mist(idx: AssetIndex, code: str) -> dict | None:
    removal = None
    for t in _tables_like(idx, ["漆料平衡", "涂料平衡"]):
        for a in idx.assets:
            if a.table == t and a.text.startswith("治理设施去除量") and re.search(NUM, a.text):
                removal = (float(re.findall(NUM, a.text)[0]), a)
                break
    buf, spans = joined_text([a for a in idx.assets if a.kind == "TXT"])
    m = re.search(r"废过滤棉量约为" + NUM + r"t/a[（(]含漆雾" + NUM + r"t/a", buf)
    m2 = re.search(r"所需的过滤棉约为" + NUM + "t", buf)
    if not removal or not m or removal[0] <= 0:
        return None
    mist = float(m.group(2))
    diff = removal[0] - mist
    if abs(diff) / removal[0] < 0.03:
        return None
    a_m = assets_at(spans, m.start(), m.end())
    concl = (f"漆料平衡表中治理设施去除固份 {removal[0]:g} t/a，固废章节废过滤棉 {float(m.group(1)):g} t/a 中含漆雾 {mist:g} t/a，"
             f"两处相差 {abs(diff):.3f} t/a（约 {abs(diff) / removal[0]:.0%}）。")
    if m2 and abs(float(m2.group(1)) + mist - float(m.group(1))) < 0.01:
        concl += f"废过滤棉量本身自洽（新棉 {float(m2.group(1)):g} + 漆雾 {mist:g} = {float(m.group(1)):g}），请检查漆雾量的统计范围。"
    concl += "请核实是否还有其他去除路径，并复核废过滤棉产生量。"
    evid = [ev(removal[1], f"治理设施去除量（固份）{removal[0]:g} t/a")] + [ev(a, f"废过滤棉含漆雾 {mist:g} t/a") for a in a_m]
    if m2:
        evid += [ev(a, "新过滤棉用量") for a in assets_at(spans, m2.start(), m2.end())]
    return finding(code, 0, "LOW", "漆雾去除量与废过滤棉含漆雾量不一致", "守恒对账", concl, evid, [REF_SRC],
                   {"tool": "mcp-env-calc::check_mass_balance", "inputs": {"mist_removed_t": removal[0], "mist_in_filter_t": mist},
                    "scenarios": [{"label": "差值", "diff_t": round(diff, 3), "pass": False}]},
                   ["漆料平衡表、固废源强章节"])


# ---------------- C. 喷塑线活性炭 ----------------
def _powder_source(idx):
    """只关联喷塑固化工序。多条源强候选时不自动选第一条。"""
    rows = [a for a in idx.assets if a.kind == "TBL" and "活性炭" in a.text
            and "非甲烷总烃" in a.text and re.search(r"喷塑|塑粉", a.text)]
    # 识别典型源强行的列顺序（风量、产生量、速率、浓度、收集率、治理设施、去除率）。
    pattern = re.compile(r"非甲烷总烃\s+" + NUM + r"\s+[\d.]+\s+[\d.]+\s+" + NUM
                      + r"\s+[\d.]+\s*%[^%]{0,25}活性炭\s*" + NUM + r"\s*%")
    candidates = [(row, m) for row in rows if (m := pattern.search(row.text))]
    if len(candidates) != 1:
        return None
    row, match = candidates[0]
    flow, conc, percent = map(float, match.groups())
    if min(flow, conc, percent) <= 0 or percent > 100:
        return None
    following = [a for a in idx.assets if row.row and a.kind == "TBL" and a.table == row.table
                 and a.page == row.page and a.row and row.row < a.row <= row.row + 6]
    hours, hrow = None, None
    for part in [row, *following]:
        if part is not row and "非甲烷总烃" in part.text:
            break
        m = re.search(r"DA\d+\s+(\d{2,4})(?!\d)", part.text)
        if m and 0 < int(m.group(1)) <= 8784:
            hours, hrow = float(m.group(1)), part
            break
    return {"Q": flow, "c_gen": conc, "eff": percent / 100, "hours": hours,
            "asset": row, "hours_asset": hrow}


def check_powder_carbon(idx: AssetIndex, code: str) -> tuple[dict | None, dict]:
    buf, spans = joined_text([a for a in idx.assets if a.kind == "TXT"])
    # 在描述同一工艺的局部段落内取值，避免把某装置的用量与另一装置的更换次数组合。
    anchors = list(re.finditer(r"(?:单位重量活性炭吸附|每吨活性炭(?:可)?吸附)" + NUM + r"(?:吨|t)(?:有机)?废气", buf))
    if len(anchors) != 1:
        return None, {}
    anchor = anchors[0]
    end = anchor.end() + 300
    def field(rx):
        return re.compile(rx).search(buf, anchor.end(), end)
    ms = {"s": anchor, "R": field(r"(?:需要|需)被?吸附的有机废气量(?:约为|为|约)?" + NUM + r"(t/a|吨/年|kg/a|千克/年)"),
          "boxes": field(r"(\d+)(?:个|只)活性炭箱"), "fill": field(r"(?:一次性)?装填活性炭(?:按|为|约为)?" + NUM + r"(t|吨|kg|千克)"),
          "n": field(r"(?:一年|每年|年)更换(\d+)次"), "waste": field(r"废活性炭产生量共约" + NUM + "t/a")}
    if not all(ms[k] for k in ("R", "fill", "n")):
        return None, {}
    snippets = assets_at(spans, anchor.start(), ms["n"].end())
    if not snippets or max(a.page for a in snippets) - min(a.page for a in snippets) > 1:
        return None, {}
    def kg(m):
        return float(m.group(1)) * (1000 if m.group(2).startswith(("t", "吨")) else 1)
    s_rep, R = float(anchor.group(1)), kg(ms["R"])
    boxes = int(ms["boxes"].group(1)) if ms["boxes"] else 1
    if boxes > 1 and not re.search(r"每(?:个|只|箱)", buf[anchor.end():ms["fill"].start()]):
        return None, {}  # 尚不能区分单箱与全套装填量。
    m_fill, n = kg(ms["fill"]) * boxes, float(ms["n"].group(1))
    if min(m_fill, s_rep, n, R) <= 0 or s_rep > 1:
        return None, {}
    powder = bool(re.search(r"喷塑|塑粉", buf[anchor.start():ms["n"].end()]))
    src = _powder_source(idx) if powder else None
    default = KG_C["adsorption_ratio_default"]
    granular = KG_C["adsorption_ratio"]["颗粒活性炭"]
    scen = [(s_rep, f"报告取值（{anchor.group(0)}）"), (default["s"], default["source"]),
            (granular["s"], granular["source"])]
    res = []
    for s, src_s in scen:
        r = audit_activated_carbon(CarbonScenario(f"s={s:.1%}", m_fill, s, src_s, n, R))
        hrs = (round(replacement_cycle_days(m_fill, s, src["c_gen"] * src["eff"], src["Q"], 1.0))
               if src else None)
        res.append({"s": s, "source": src_s, "carbon_needed_kg": r.annual_carbon_min_kg, "fill_kg": m_fill,
                    "supports": r.supports_reduction, "cycle_hours": hrs})
    info = {"inputs": {"R_kg": R, "m_fill_kg": m_fill, "n": n, "s_report": s_rep,
                       **({k: src[k] for k in ("Q", "c_gen", "eff", "hours")} if src else {})}, "scenarios": res}
    threshold = KG_C["adsorption_ratio_needs_justification_above"]["s"]
    bounds = KG_C["replacement_cycle_upper_bound"]
    limit_h, limit_m = bounds["hours"], bounds["days"] / 30
    flags = []
    if s_rep > threshold:
        flags.append(f"报告吸附比例 {s_rep:.2%} 高于知识库参考值 {threshold:.0%}，请核对炭型和取值依据")
    if not res[0]["supports"]:
        flags.append(f"按报告数据年吸附上限 {m_fill*n*s_rep:g} kg 低于拟削减量 {R:g} kg")
    if 12 / n > limit_m:
        flags.append(f"按均匀更换估计，平均间隔 {12/n:g} 个月，长于参考间隔 {limit_m:g} 个月")
    if src and src["hours"] and src["hours"] / n > limit_h:
        flags.append(f"平均每次更换前运行 {src['hours']/n:g} 小时，超过参考值 {limit_h:g} 小时")
    info["review_reasons"] = flags
    if not flags:
        return None, info
    label = "喷塑线活性炭" if powder else "活性炭"
    concl = (f"{label}每次装填 {m_fill:g} kg，每年更换 {n:g} 次，按报告吸附比例 {s_rep:.2%} "
             f"计算，年需炭量为 {res[0]['carbon_needed_kg']:g} kg。" + "。".join(flags)
             + "。外地参数仅用于敏感性分析，需核实项目所在地的要求和实际运行记录。")
    evid = [ev(a, "用炭量与更换依据") for a in snippets]
    if src:
        evid.append(ev(src["asset"], "喷塑固化源强"))
        if src["hours_asset"]:
            evid.append(ev(src["hours_asset"], f"年运行 {src['hours']:g} h"))
    f = finding(code, 0, "LOW", label + "参数与运行周期待核实", "守恒对账", concl, evid,
                [REF_SRC, KG_C["adsorption_ratio_needs_justification_above"]["source"], bounds["source"]],
                {"tool": "mcp-env-calc::audit_activated_carbon",
                 "formula": "年需炭量 = R ÷ s，年吸附上限 = m × n × s，平均间隔（月）= 12 ÷ n，吸附周期（小时）= m × s ÷ (c产生 × 去除效率 × 10⁻⁶ × Q)",
                 "inputs": info["inputs"], "scenarios": res}, [x[1] for x in scen])
    return f, info


# ---------------- D. 再生与更换可能并存，只提示核实运行及副产物去向 ----------------
def check_carbon_regen(idx: AssetIndex, code: str, routing: dict) -> dict | None:
    text, spans = joined_text([a for a in idx.assets if a.kind == "TXT"])
    regen = re.search(r"活性炭[^。；]{0,55}(?:水蒸气|蒸汽)?脱附法?再生", text)
    replace = re.search(r"活性炭(?:箱|装置)?[^。；]{0,40}(?:一年|每年|年)更换(\d+)次", text)
    if not (regen and replace):
        return None
    cond = re.compile(r"回收有机相[^。]{0,35}|下层废水送入污水处理站").search(text, regen.end(), regen.end() + 200)
    if not cond:
        return None
    hw_tables = _tables_like(idx, ["危险废物", "固体废物"])
    has_org = any(re.search(r"有机相|废溶剂|冷凝液|回收溶剂", table_text(idx, t)[0]) for t in hw_tables)
    has_water = bool(re.search(r"脱附废水|冷凝废水|蒸汽冷凝水", text))
    if has_org and has_water:
        return None
    concl = (f"报告同时描述活性炭脱附再生及每年更换 {replace.group(1)} 次。两种操作可以并存，"
             "请先核实是否涉及同一套设施，以及再生工艺是否实际采用。"
             "如采用，请核对回收物与废水去向是否已计入相应物料及水平衡。")
    evidence = [ev(a, label) for m, label in ((regen, "脱附再生"), (cond, "回收物与废水去向"), (replace, "更换频率"))
                for a in assets_at(spans, m.start(), m.end())]
    return finding(code, 0, "INFO", "活性炭运行方式与再生副产物去向待核实", "守恒对账", concl, evidence, [REF_SRC])


# ---------------- E/F. 危废清单跨章节 ----------------
ROW_RE = re.compile(r"(?<![\d\-.])(\d{1,2})([一-鿿A-Za-z、]{2,14}?)(?:危险废物)?HW(\d{2}) ?(\d{3}-\d{3}-\d{2}) ?(\d+(?:\.\d+)?)?")


def hazwaste_rows(idx: AssetIndex, table: str) -> list[dict]:
    buf, spans = table_text(idx, table)
    out = []
    ms = list(ROW_RE.finditer(buf))
    for i, m in enumerate(ms):
        tail = buf[m.end(): ms[i + 1].start() if i + 1 < len(ms) else m.end() + 60]
        period = re.search(r"(\d+次/\d+个月|\d+次/\d+周|\d+年|\d+个月)", tail)
        out.append({"name": m.group(2), "canon": _canon(m.group(2)), "code": m.group(4), "qty": m.group(5),
                    "period": period.group(1) if period else None, "table": table,
                    "assets": assets_at(spans, m.start(), m.end())})
    return out


def check_hazwaste_cross(idx: AssetIndex, code: str, routing: dict) -> list[dict]:
    tabs = [t for t in _tables_like(idx, ["固体废物", "危险废物", "固废"])]
    by_t = {t: hazwaste_rows(idx, t) for t in tabs}
    by_t = {t: r for t, r in by_t.items() if r}
    if not by_t:
        return []
    ch = lambda t: t.split(".")[0]
    out = []
    # E. 同名危废代码不一致
    codes: dict[str, list[dict]] = {}
    for t, rows in by_t.items():
        for r in rows:
            codes.setdefault(r["canon"], []).append(r)
    diffs = {k: v for k, v in codes.items() if len({r["code"] for r in v}) > 1}
    if diffs:
        parts, evid = [], []
        for k, rows in diffs.items():
            by_code: dict[str, list[dict]] = {}
            for r in rows:
                by_code.setdefault(r["code"], []).append(r)
            seg = " 与 ".join(f"{c}（表 {'、'.join(r['table'] for r in rs)}）" for c, rs in by_code.items())
            names = "/".join(sorted({r["name"] for r in rows}))
            parts.append(f"{names}：{seg}")
            for c, rs in by_code.items():
                for r in rs:
                    evid += [ev(a, f"表 {r['table']} {r['name']} {r['code']}") for a in r["assets"]]
        all_codes = sorted({r["code"] for rows in diffs.values() for r in rows})
        known = [f"{c} 为“{HW['entries'][c]['desc'][:60]}”" for c in all_codes if c in HW["entries"]]
        tail = ("知识库条目摘要：" + "；".join(known) + "。") if known else ""
        out.append(finding(code, 0, "LOW", "相同或近似名称的危废代码不一致", "危废定性",
                           "；".join(parts) + "。请核实产生工序、成分和年份，确认是否为同一种废物及应采用的名录版本。" + tail, evid,
                           ["《国家危险废物名录（2025年版）》"]))
    # F. 完整性：第 3 章与第 5 章清单互缺；正文与表格产生量不一致；周期口径
    ch_names: dict[str, dict[str, dict]] = {}
    for t, rows in by_t.items():
        for r in rows:
            cur = ch_names.setdefault(ch(t), {}).setdefault(r["canon"], dict(r))
            if not cur.get("period") and r["period"]:
                cur["period"], cur["assets"] = r["period"], cur["assets"] + r["assets"]
    msgs, evid = [], []
    # 工程分析（源强）章 vs 固体废物影响分析章：从章节路由结果取章号
    sa = next((s_["num"].split(".")[0] for s_ in (routing or {}).get("core", []) if "工程分析" in s_["title"]), None)
    sb = next((s_["num"].split(".")[0] for s_ in (routing or {}).get("core", []) if "固体废物" in s_["title"] and s_["num"].split(".")[0] != sa), None)
    if sa in ch_names and sb in ch_names:
        a, b = sa, sb
        only_b = [n for n in ch_names[b] if n not in ch_names[a]]
        only_a = [n for n in ch_names[a] if n not in ch_names[b]]
        if only_b:
            msgs.append("、".join(only_b) + f" 只出现在第 {b} 章，第 {a} 章已识别表格中未匹配")
            for n in only_b:
                evid += [ev(x, f"仅第 {b} 章：{n}") for x in ch_names[b][n]["assets"]]
        if only_a:
            msgs.append("、".join(only_a)
                        + f" 已在第 {a} 章识别，第 {b} 章已识别表格中未匹配")
            for n in only_a:
                evid += [ev(x, f"仅第 {a} 章：{n}") for x in ch_names[a][n]["assets"]]
    if msgs:
        out.append(finding(code, 0, "LOW", "危废清单范围差异待核实", "危废定性", "；".join(msgs) + "。请核实储存与产生清单的统计边界、别名和实际去向。",
                           evid, ["《国家危险废物名录（2025年版）》", "《危险废物贮存污染控制标准》（GB 18597-2023）"]))
    # 某些表是贮存能力或库存，不能用于比对年产生量。优先使用明确列出年产生量单位的表。
    sec = _section_pages(routing, "工程分析")
    mism, evidence, seen = [], [], set()
    for table, rows in by_t.items():
        head = table_text(idx, table)[0][:130]
        units = re.search(r"(?:产生量|年产生量|产生规模)[（(：:]?(kg/a|kg/年|千克/年|t/a|t/年|吨/年)", head, re.I)
        if not units or (sa and sa != ch(table)):
            continue
        table_scale = _tonne_factor(units.group(1))
        # 产生量表与正文按同一项目阶段、同一物料配对。跳过历史表及多口径对照表。
        scope = _near_table_quantity(idx, table, sec, head)
        if not scope:
            continue
        txt, spans = scope
        for row in rows:
            name = row["name"]
            if not row["qty"] or name in seen:
                continue
            value = float(row["qty"]) * table_scale
            body_qty = _body_quantity(name, txt)
            if not body_qty:
                continue
            body_value, begin, end = body_qty
            if abs(body_value - value) <= 1e-6 * max(body_value, value, 1):
                continue
            seen.add(name)
            mism.append(f"{name}正文为 {body_value:g} t/a、表 {table} 为 {value:g} t/a")
            evidence += [ev(x, f"正文 {name} {body_value:g} t/a") for x in assets_at(spans, begin, end)]
            evidence += [ev(x, f"表 {table} {name} {value:g} t/a") for x in row["assets"]]
    if mism:
        out.append(finding(code, 0, "INFO", "固废产生量正文与表格不一致", "守恒对账",
                           "；".join(mism) + "。请核对年度和工序的统计范围。", evidence, [REF_SRC]))
    return out


def _tonne_factor(unit):
    return 0.001 if unit.lower().startswith(("kg", "千克", "公斤")) else 1.0


_OLD_SCOPE = re.compile(r"现有(?:项目|工程|厂区|企业)|原(?:有)?(?:项目|工程|厂区|厂址|环评)|"
                        r"(?:迁建|搬迁|改建|扩建|技改|改扩建|实施)前|原审批|现状工程|已建工程")
_NEW_SCOPE = re.compile(r"本项目|本工程|拟建(?:项目|工程)|(?:迁建|搬迁|改建|扩建|技改|改扩建|实施|建成)后")


def _near_table_quantity(idx, table, section, head):
    """在表题附近找产生量正文。没有章节路由时也不回退到全书首次命中。"""
    refs = [a for a in idx.assets if a.table == table]
    first = min(a.page for a in refs)
    caption = next((a.table_title for a in refs if a.table_title), "")
    if _OLD_SCOPE.search(caption + head) or re.search(r"三本账|以新带老|增减量|前后对比|贮存能力", caption + head):
        return None
    # 合并表可能在几页后才出现目标废物行，以首个表头而非续表页为基点。
    nearby = [a for a in idx.assets if a.kind == "TXT" and first - 5 <= a.page <= first
              and (not section or section[0] <= a.page <= (section[1] or idx.n_pages))]
    if not nearby:
        return None
    return joined_text(nearby)


def _body_quantity(name: str, text: str) -> tuple[float, int, int] | None:
    """只收集与废物名紧邻的年度产生量，不从并列废物或另一工序借用数字。"""
    pattern = re.compile(
        r"(?<![干湿])" + re.escape(name) + r"[，,：:]?(?:的)?"
        r"((?:每年|全年|年)?(?:产生量?|产出量?|生成量?|约产生)|量约为)"
        r"(?:合计|约为|约|为|共计|共|大约|约有|约计|[:：]){0,2}" + NUM +
        r"(千克|公斤|kg|吨|t)(/a|/年|每年)?(?![/a-zA-Z])", re.I)
    candidates = []
    for m in pattern.finditer(text):
        prefix = text[:m.start()]
        if not (m.group(4) or "年" in m.group(1) or prefix.endswith("年")):
            continue
        # “原项目……。本项目……”可同页出现。最后一个明确阶段标记决定本句归属。
        prior_old = max((a.start() for a in _OLD_SCOPE.finditer(prefix)), default=-1)
        prior_new = max((a.start() for a in _NEW_SCOPE.finditer(prefix)), default=-1)
        if prior_old > prior_new:
            continue
        if re.search(r"(?:干基|干重|不含水|折干|含水前)[，,:：）)]{0,2}$", prefix):
            continue
        candidates.append((float(m.group(2)) * _tonne_factor(m.group(3)), m.start(), m.end()))
    # 多个年度值可能分别对应不同产线、干湿口径或项目阶段，不能任取第一个。
    if len({round(c[0], 9) for c in candidates}) != 1:
        return None
    return candidates[-1]
