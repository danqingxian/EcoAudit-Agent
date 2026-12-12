"""活性炭参数抽取：从资产索引中找出每个参数的“全部出现位置”。

关键设计：同一参数在报告中往往出现多次（公式、参数表、固废章节、风险章节），
抽取器不做取舍，而是保留全部候选及其 Asset_ID，交给核查层做一致性比对。
这正是发现“一处 1080 kg、另一处 300 kg”这类矛盾的前提。

MVP 用规则抽取（确定、可复现）；`llm_extract_prompt()` 给出同一任务的大模型
抽取提示词，接入 Nexent 模型后用于格式不规范的报告，两路结果互相校验
（策划书 4.6 创新一：多源抽取 + 守恒约束）。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, asdict

from ecoaudit.parser.assets import AssetIndex, Asset

NUM = r"(\d+(?:\.\d+)?)"


@dataclass
class Mention:
    param: str            # carbon_type | m_fill_kg | s | c_mg_m3 | Q_m3_h | t_h_d | n_per_a | waste_t_per_a | R_t_per_a | G_t_per_a | E_t_per_a | cycle_days_reported | max_storage_t
    value: object
    asset_id: str
    page: int
    snippet: str
    context: str          # 出现语境：formula | param_table | text | emission_table | hazwaste_table | risk_table
    method: str = "rule"

    def to_dict(self):
        return asdict(self)


def _windows(idx: AssetIndex):
    """逐行产出 (asset, 本行+下一行拼接文本)，以处理跨行断句。"""
    assets = idx.assets
    for i, a in enumerate(assets):
        nxt = assets[i + 1] if i + 1 < len(assets) and assets[i + 1].page == a.page and a.kind == assets[i + 1].kind == "TXT" else None
        yield a, a.text + (nxt.text if nxt else ""), len(a.text)


def _clean(s: str) -> str:
    return re.sub(r"\s+", "", s)


CARBON_TYPES = {"活性炭纤维": "活性炭纤维", "纤维状活性炭": "活性炭纤维", "蜂窝活性炭": "蜂窝活性炭",
                "蜂窝状活性炭": "蜂窝活性炭", "颗粒活性炭": "颗粒活性炭", "颗粒状活性炭": "颗粒活性炭"}


def extract_carbon_params(idx: AssetIndex) -> list[Mention]:
    out: list[Mention] = []
    seen = set()

    def add(param, value, a: Asset, ctx, snippet=None):
        key = (param, str(value), a.asset_id)
        if key in seen:
            return
        seen.add(key)
        out.append(Mention(param, value, a.asset_id, a.page, (snippet or a.text)[:120], ctx))

    carbon_tables = {a.table for a in idx.assets if a.kind == "TBL" and a.table
                     and re.search(r"活性炭(?:装置|吸附|箱|种类|填充量|装填量)", a.text)}
    for a, win, cut in _windows(idx):
        t = _clean(a.text)
        w = _clean(win)
        cut = len(t)
        in_tbl = a.kind == "TBL"
        title = a.table_title or ""

        # 同表和正文可能各自提供装填量，不取过滤棉、催化剂等邻近设备的量。
        carbon_tbl = in_tbl and ("活性炭" in title or a.table in carbon_tables)
        if a.kind == "CELL":
            continue  # 同一行另有行级记录，避免单元格重复投票和脱离列标题解释数字。
        # ---- 炭型 ----
        if in_tbl and "活性炭种类" in t:
            for k, v in CARBON_TYPES.items():
                if k in t:
                    add("carbon_type", v, a, "param_table")
        else:
            m = re.search(r"本项目(?:采用|使用|选用)(活性炭纤维|纤维状活性炭|蜂窝(?:状)?活性炭|颗粒(?:状)?活性炭)", w)
            if m and m.start() < cut:
                add("carbon_type", CARBON_TYPES[m.group(1)], a, "text", m.group(0))

        # ---- 装填量 ----
        m = re.search(r"m[—\-－:：]*活性炭的?用量.*?" + NUM + r"kg", t)
        if m:
            add("m_fill_kg", float(m.group(1)), a, "formula")
        m = re.search(r"T=" + NUM + r"[×x*]" + NUM + r"%÷[（(]" + NUM + r"[×x*]10-6[×x*]" + NUM + r"[×x*]" + NUM + r"[）)]≈?" + NUM + "?", t)
        if m:
            add("m_fill_kg", float(m.group(1)), a, "formula", m.group(0))
            add("s", float(m.group(2)) / 100, a, "formula", m.group(0))
            add("c_mg_m3", float(m.group(3)), a, "formula", m.group(0))
            add("Q_m3_h", float(m.group(4)), a, "formula", m.group(0))
            add("t_h_d", float(m.group(5)), a, "formula", m.group(0))
            if m.group(6):
                add("cycle_days_reported", float(m.group(6)), a, "formula", m.group(0))
        if carbon_tbl and re.search(r"(一次)?(?:装填|填装|填充)量", t) and not re.search(r"过滤棉|催化剂", t):
            m = re.search(r"(?:装填|填装|填充)量[（(]?(kg|t|吨|千克)[）)]?" + NUM, t)
            if m:
                v = float(m.group(2)) * (1000 if m.group(1) in ("t", "吨") else 1)
                add("m_fill_kg", v, a, "param_table")
        m = re.search(r"(?:活性炭(?:箱|吸附装置)?(?:单次|一次)?(?:装填量|填装量|填充量|安装量)|(?:一次|单次)装填活性炭)(?:为|约为|约|按|[:：])?" + NUM + r"(kg|千克|吨|t)(?!/)", w)
        if m and m.start() < cut:
            add("m_fill_kg", float(m.group(1)) * (1000 if m.group(2) in ("t", "吨") else 1), a, "text", m.group(0))

        if carbon_tbl:
            density_pair = re.search(r"活性炭(?:填装|装填|填充)量[^。；;]{0,18}m[3³][；;,，/]" + NUM + r"(kg|千克|吨|t)", t)
            if density_pair:
                value = float(density_pair.group(1)) * (1000 if density_pair.group(2) in ("吨", "t") else 1)
                add("m_fill_kg", value, a, "param_table")
        if "活性炭" in t or re.search(r"DA\d{2,4}", t):
            mass = re.search(r"(?:单次|一次|整套|总)(?:装填|填装|填充)量(?:为|约为|约|[:：])?" + NUM + r"(t|吨|kg|千克)(?!/)", t)
            if mass and not re.search(r"过滤棉|催化剂", t):
                add("m_fill_kg", float(mass.group(1)) * (1000 if mass.group(2) in ("吨", "t") else 1),
                    a, "text", mass.group(0))
        # ---- 动态吸附量 ----
        m = re.search(r"(?:[sS][—\-－:：]*|活性炭)(?:动态吸附量|吸附比例)[，,；;%：:取值约为按(（]*" + NUM + "%", t)
        if m:
            add("s", float(m.group(1)) / 100, a, "formula")
        if in_tbl and "动态吸附量" in t:
            m = re.search(r"动态吸附量[（(]%[）)]" + NUM, t)
            if m:
                add("s", float(m.group(1)) / 100, a, "param_table")

        ratio = re.search(r"1g活性炭吸附(?:有机物|有机废气)?(?:约|为)?" + NUM + r"g", w)
        if ratio and ratio.start() < cut:
            add("s", float(ratio.group(1)), a, "text", ratio.group(0))

        # ---- c, Q, t（公式图例）----
        m = re.search(r"c[—\-－:：]*活性炭削减的VOCs浓度.*?" + NUM + r"mg/m3", t)
        if m:
            add("c_mg_m3", float(m.group(1)), a, "formula")
        m = re.search(r"Q[—\-－:：]*风量.*?" + NUM + r"m3/h", t)
        if m:
            add("Q_m3_h", float(m.group(1)), a, "formula")
        m = re.search(r"t[—\-－:：]*运行时间.*?" + NUM + r"h/d", t)
        if m:
            add("t_h_d", float(m.group(1)), a, "formula")
        if in_tbl and "活性炭" in title and re.match(r"^风量", t):
            m = re.match(r"^风量[（(]?m3/h[）)]?" + NUM, t)
            if m:
                add("Q_m3_h", float(m.group(1)), a, "param_table")

        # 仅取同句明确提及活性炭或同表注明处理对象的更换频次，防止误取机油、过滤棉周期。
        if "活性炭" in t or carbon_tbl:
            context = "param_table" if in_tbl else "text"
            for phrase in re.split(r"[。；;]", t):
                if ("活性炭" not in phrase and not carbon_tbl) or re.search(r"(?:过滤棉|催化剂|润滑油)[^，。]{0,8}更换", phrase):
                    continue
                month = re.search(r"(\d+|一|二|两|三|四|五|六|十二)个?月(?:更换|换)(?:一|1)次", phrase)
                month = month or re.search(r"更换(?:频次|频率|周期)(?:为|[:：])?(\d+|一|二|两|三|四|五|六|十二)个?月", phrase)
                annual = re.search(r"(?:一年|每年|年)(?:需|应|共)?更换(\d+)次", phrase)
                quarterly = re.search(r"每季(?:度)?更换(?:[一1]次|活性炭|$|[，,])", phrase)
                if month:
                    count = month.group(1)
                    months = int(count) if count.isdigit() else {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
                                                                  "五": 5, "六": 6, "十二": 12}[count]
                    if months:
                        add("n_per_a", 12 / months, a, context, month.group(0))
                if annual and int(annual.group(1)):
                    add("n_per_a", float(annual.group(1)), a, context, annual.group(0))
                if quarterly:
                    add("n_per_a", 4.0, a, context, quarterly.group(0))

        # ---- 废活性炭产生量 ----
        m = None
        if "活性炭" in w:
            m = re.search(r"废活性炭的?(?:合计)?产生量(?:为|约为|约)?" + NUM + r"t/a", w)
        if m and m.start() < cut:
            add("waste_t_per_a", float(m.group(1)), a, "text", m.group(0))
        if in_tbl and "废活性炭" in t:
            nums = [float(x) for x in re.findall(NUM, a.text.replace("900-039-49", "").replace("HW49", ""))]
            if "临界量" in title or "危险物质" in title:
                if nums:
                    add("max_storage_t", nums[0], a, "risk_table")
            elif "贮存" in title or "暂存" in title:
                pass  # 贮存能力表，非产生量
            else:
                big = [x for x in nums if x > 0.05 and not float(x).is_integer()]
                if big:
                    add("waste_t_per_a", big[-1], a, "hazwaste_table")

        # 只接收明确关联活性炭的年吸附量，保留乘法表达式的最终结果及其来源。
        if "活性炭" in t:
            annual_r = re.search(r"活性炭[^。；;]{0,18}?(?:废气处理量|吸附量)(?:约为|为|约)?"
                                 r"(?:[\d.×*%（）()\-]+[=＝])?" + NUM + r"(t|吨|kg|千克)/(?:a|年)", w)
            if annual_r and annual_r.start() < cut and "活性炭" in annual_r.group(0) and "活性炭" not in annual_r.group(0)[3:]:
                scale = 0.001 if annual_r.group(2) in ("kg", "千克") else 1.0
                add("R_t_per_a", float(annual_r.group(1)) * scale, a, "text", annual_r.group(0))
        # ---- 年工作天数（用于参数自洽性检查）----
        m = re.search(r"年工作(?:天数|日)?(?:为|约)?(\d{2,3})(?:天|d)?", w)
        if m and m.start() < cut and not in_tbl:
            add("days_per_a", float(m.group(1)), a, "text", m.group(0))

        # ---- 削减量（排放总量表 / 源强表中的 VOCs 行）----
        if in_tbl and ("总量" in title or "源强" in title or "排放量" in title) and \
                re.search(r"非甲烷总烃|VOCs|挥发性有机物", t):
            nums = [float(x) for x in re.findall(NUM, a.text)]
            # 守恒约束过滤：只接受满足 产生量 − 削减量 = 排放量 的行（容差 2%），
            # 既排除误匹配的限值表，也是“守恒约束自监督抽取”的最小实例
            if len(nums) >= 3 and nums[0] > 0 and \
                    abs(nums[0] - nums[1] - nums[-1]) <= 0.02 * nums[0]:
                g, r, e = nums[0], nums[1], nums[-1]
                add("G_t_per_a", g, a, "emission_table")
                add("R_t_per_a", r, a, "emission_table")
                add("E_t_per_a", e, a, "emission_table")
    return out


def group(mentions: list[Mention]) -> dict[str, list[Mention]]:
    g: dict[str, list[Mention]] = {}
    for m in mentions:
        g.setdefault(m.param, []).append(m)
    return g


LLM_SCHEMA_HINT = {
    "carbon_type": "活性炭纤维|蜂窝活性炭|颗粒活性炭",
    "m_fill_kg": "每次装填量，kg", "s": "动态吸附量（小数）", "c_mg_m3": "削减浓度",
    "Q_m3_h": "风量", "t_h_d": "日运行时间", "n_per_a": "年更换次数",
    "waste_t_per_a": "废活性炭产生量", "R_t_per_a": "VOCs/非甲烷总烃削减量",
}


LLM_SYSTEM = ("你是环评报告参数抽取器。只从用户给出的带编号原文行中抽取活性炭吸附装置及其削减量参数。"
              "同一参数在不同位置出现多次必须全部列出；每条必须给出原文行编号 asset_id 和原文片段 snippet；"
              "不得计算、不得推断、不得改写数字。只输出 JSON 对象。")


def llm_extract_prompt(page_blocks: list[Asset]) -> str:
    """供大模型调用的抽取提示词（大模型只抽取、不计算）。"""
    lines = "\n".join(f"[{a.asset_id}] {a.text}" for a in page_blocks)
    return (f"参数表（param: 含义与单位）：{json.dumps(LLM_SCHEMA_HINT, ensure_ascii=False)}\n"
            "单位要求：m_fill_kg 用 kg；s 用小数（15% 写 0.15）；n_per_a 为每年更换次数（3个月一换写 4）；"
            "waste_t_per_a、R_t_per_a 用 t/a。\n"
            '输出格式：{"items": [{"param": "...", "value": ..., "asset_id": "...", "snippet": "..."}]}\n\n原文：\n' + lines)


def _value_in_text(param: str, value, text: str) -> bool:
    """防编造：抽取值必须能在该行原文中找到（允许 % / kg↔t / 次数↔月份 的换算）。"""
    t = text.replace(" ", "")
    if param == "carbon_type":
        return any(k in t for k, v in CARBON_TYPES.items() if v == value or k == value)
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    if isinstance(value, bool) or not math.isfinite(v) or v <= 0:
        return False
    cands = {v}
    if param == "s":
        if v > 1:
            return False
        if "%" in t:
            return any(math.isclose(v * 100, float(n)) for n in re.findall(NUM + "%", t)) or bool(
                re.search(r"[%％][)）]?" + re.escape(f"{v*100:g}") + r"(?![\d.])", t))
    if param == "m_fill_kg" and re.search(r"(?<![A-Za-z])(?:t|吨)(?!/)", t):
        cands.add(v / 1000)
    if param in ("waste_t_per_a", "R_t_per_a") and re.search(r"kg|千克", t, re.I):
        cands.add(v * 1000)
    if param == "n_per_a" and "月" in t:
        cands |= {12 / v}
        if abs(12 / v - 3) < 1e-6 and ("三个月" in t or "3个月" in t):
            return True
    nums = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", t)}
    return any(abs(c - n) <= 1e-6 * max(1, abs(n)) for c in cands for n in nums)


def llm_extract_carbon(idx: AssetIndex, llm, max_chars: int = 9000) -> tuple[list[Mention], dict]:
    """大模型抽取（第二路）。只送入含活性炭/排放总量的页，结果逐条核对 Asset_ID 与原文。"""
    pages = sorted({a.page for a in idx.assets if a.kind != "CELL" and
                    ("活性炭" in a.text or (a.table_title and "总量" in a.table_title))})
    blocks = [a for a in idx.assets if a.kind != "CELL" and a.page in pages]
    chunks, cur, n = [], [], 0
    for a in blocks:
        if n + len(a.text) > max_chars and cur:
            chunks.append(cur); cur, n = [], 0
        cur.append(a); n += len(a.text) + 20
    if cur:
        chunks.append(cur)
    out, stats = [], {"pages": pages, "calls": 0, "proposed": 0, "accepted": 0, "rejected": []}
    for ch in chunks:
        try:
            data = llm.chat_json(LLM_SYSTEM, llm_extract_prompt(ch))
            stats["calls"] += 1
        except Exception as e:  # 网络或格式错误不影响规则抽取主路
            stats.setdefault("errors", []).append(str(e)[:200])
            continue
        items = data.get("items", []) if isinstance(data, dict) else data
        if not isinstance(items, list):
            stats.setdefault("errors", []).append("模型返回的 items 必须为列表")
            continue
        chunk_ids = {asset.asset_id for asset in ch}
        for it in items:
            if not isinstance(it, dict):
                continue
            stats["proposed"] += 1
            a = idx.get(str(it.get("asset_id", "")))
            p = it.get("param")
            if not a or a.asset_id not in chunk_ids or not isinstance(p, str) or p not in LLM_SCHEMA_HINT or not _value_in_text(p, it.get("value"), a.text):
                stats["rejected"].append({k: it.get(k) for k in ("param", "value", "asset_id")})
                continue
            v = it["value"] if p == "carbon_type" else float(it["value"])
            if p == "carbon_type":
                v = CARBON_TYPES.get(v, v)
            out.append(Mention(p, v, a.asset_id, a.page, a.text[:120], "llm", method="llm"))
            stats["accepted"] += 1
    return out, stats


def merge_dual(rule_ms: list[Mention], llm_ms: list[Mention]) -> tuple[list[Mention], dict]:
    """双路互校：两路都找到的标记为 rule+llm；只有大模型找到的补入（其 Asset_ID 已核对）；统计一致率。"""
    def key(m):
        return (m.param, str(round(m.value, 6)) if isinstance(m.value, float) else str(m.value), m.asset_id)
    rk = {key(m): m for m in rule_ms}
    both, only_llm = 0, []
    for m in {key(m): m for m in llm_ms}.values():
        if key(m) in rk:
            rk[key(m)].method = "rule+llm"
            both += 1
        else:
            only_llm.append(m)
    merged = rule_ms + only_llm
    core = {"m_fill_kg", "carbon_type", "s", "n_per_a", "R_t_per_a", "waste_t_per_a"}
    rule_core = [m for m in rule_ms if m.param in core]
    return merged, {"both": both, "only_rule": len(rule_ms) - both, "only_llm": len(only_llm),
                    "only_llm_items": [m.to_dict() for m in only_llm],
                    "core_agreement": round(sum(1 for m in rule_core if m.method == "rule+llm") / len(rule_core), 3) if rule_core else None}
