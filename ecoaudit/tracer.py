"""mcp-evidence-tracer：溯源门禁 + 证据切片（策划书 4.7）。

跨档证据独立走 evidence_gate 的五项检查，禁止回退到以下单文档兼容逻辑。

门禁规则：
  1. 疑点至少绑定 2 个在当前索引中真实存在的 Asset_ID；给出引文的，引文必须与原文一致（忽略空格标点但保留小数点与正负号，允许跨相邻行和省略号）；
  2. 涉及计算的疑点必须带工具名、输入参数与计算结果（智能体可用一段文字说明）；
  3. 必须带标准/文件依据；
不满足任一条 → 拦截（不输出）。
证据可以写成 traceable_evidence=[{asset_id, quote}]、evidence=[ID 或含 ID 的字符串]、asset_ids=[ID] 等多种形式，统一由 normalize_finding 归一。
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from ecoaudit.parser.assets import AssetIndex, norm_text

EV_KEYS = ("traceable_evidence", "evidence", "asset_ids", "evidence_ids", "ids", "证据")
STD_KEYS = ("standard_reference", "standard_references", "standards", "basis", "legal_basis", "依据")
CALC_KEYS = ("calculation_trace", "calculation", "calc", "计算过程")
QUOTE_KEYS = ("quote", "原文", "text", "excerpt")
_PUNCT = set("，。；：、,.;:!?！？“”‘’\"'()（）[]【】<>《》—-－·…~～ ")
# 将数字作为一个整体保留，先识别数值再忽略普通的空白、标点。
_TOKEN = re.compile(
    r"(?P<number>(?:[+−-]\s*)?(?:(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?|\.\d+)"
    r"(?:[Ee][+−-]?\d+)?(?:\s*[%‰])?)|\S"
)

EXAMPLE = {
    "project_code": "HN2024",
    "asset_ids": ["HN2024_P130_TXT_L007", "HN2024_P227_TXT_L011"],
    "standard_reference": "《建设项目环境影响报告书（表）编制监督管理办法》第二十六条",
    "calculation": "（有计算时填）工具名 + 输入参数 + 结果",
    "quotes": {"HN2024_P130_TXT_L007": "装填活性炭按 0.4 t 计，一年更换 1 次"},
}


def _canon(s: str) -> str:
    s = unicodedata.normalize("NFKC", norm_text(str(s))).replace("\0", "")
    out = []
    for m in _TOKEN.finditer(s):
        if m.lastgroup == "number":
            number = re.sub(r"[\s,]", "", m[0]).replace("−", "-")
            # 原文与引文使用相同的内部边界，防止将 0.389 中的 389 引为独立值。
            out.append("\0" + number + "\0")
        elif m[0] not in _PUNCT:
            out.append(m[0])
    return "".join(out)


def _find_ids(text: str, idx: AssetIndex) -> list[str]:
    """从任意字符串里找出 Asset_ID（容忍后面紧跟页码、冒号、引文等）。"""
    rx = re.compile(re.escape(idx.project_code) + r"_P\d{3}_[A-Za-z0-9_.\-]+")
    out = []
    for m in rx.finditer(text):
        raw = m.group(0).rstrip("._-")
        aid = raw
        out.append(aid)
    return out


def _foreign_ids(text: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9]+_P\d{3}_[A-Za-z0-9_.\-]+", text)


def normalize_finding(f: dict, idx: AssetIndex) -> dict:
    """把智能体传来的各种写法统一成门禁使用的结构：
    evidence: [(asset_id, quote|None)]、standard_reference: [str]、calculation: dict|str|None。"""
    items: list[tuple[str, str | None]] = []

    def add_any(v):
        if v is None:
            return
        if isinstance(v, dict):
            aid = v.get("asset_id") or v.get("id") or v.get("assetId") or v.get("Asset_ID")
            quote = next((v[k] for k in QUOTE_KEYS if v.get(k)), None)
            if aid:
                items.append((str(aid).strip(), str(quote) if quote else None))
            else:
                for x in v.values():
                    add_any(x)
        elif isinstance(v, (list, tuple)):
            for x in v:
                add_any(x)
        else:
            ids = _find_ids(str(v), idx) or _foreign_ids(str(v))
            items.extend((i, None) for i in ids)

    for k in EV_KEYS:
        add_any(f.get(k))
    quotes = f.get("quotes") or {}
    if isinstance(quotes, dict):
        items = [(a, q or quotes.get(a)) for a, q in items]
        for a, q in quotes.items():
            if a not in {x for x, _ in items}:
                items.append((a, q))
    std = None
    for k in STD_KEYS:
        if f.get(k):
            std = f[k]
            break
    std = [std] if isinstance(std, str) else [str(x) for x in (std or []) if str(x).strip()]
    calc = next((f[k] for k in CALC_KEYS if f.get(k)), None)
    return {"evidence": items, "standard_reference": std, "calculation": calc,
            "parameter_sources": f.get("parameter_sources")}


def _window_text(idx: AssetIndex, aid: str, span: int = 2) -> tuple[str, int, int]:
    """返回同页上下文和被引用资产在规范化文本中的半开区间。"""
    a = idx.get(aid)
    same = idx.page_assets(a.page)
    i = next(k for k, x in enumerate(same) if x.asset_id == aid)
    # 逐行规范化，避免上一行末尾和下一行开头的数字合成新的数值。
    left = "".join(_canon(x.text) for x in same[max(0, i - span):i])
    right = "".join(_canon(x.text) for x in same[i + 1:i + span + 1])
    anchor = _canon(a.text)
    return left + anchor + right, len(left), len(left) + len(anchor)


def _quote_ok(quote: str, idx: AssetIndex, aid: str) -> bool:
    anchor = _canon(idx.get(aid).text)
    if not anchor:
        return False
    if _canon(quote) == anchor:
        return True
    parts = [p for p in map(_canon, re.split(r"……|\.\.\.|…|⋯", str(quote))) if p]
    hay, left, right = _window_text(idx, aid)
    # 省略号两侧按顺序匹配。记录最早的可行终点，以及已命中目标行的最早终点。
    # 仅在相邻行找到整段引文时不能将它算作目标行的证据。
    cursor, linked = 0, -1
    for needle in parts:
        start = hay.find(needle, cursor)
        if start < 0:
            return False
        overlap = hay.find(needle, max(cursor, left - len(needle) + 1))
        if 0 <= overlap < right:
            linked = overlap + len(needle)
        elif linked >= 0:
            following = hay.find(needle, linked)
            linked = following + len(needle) if following >= 0 else -1
        cursor = start + len(needle)
    return linked >= 0


def is_cross_document(f: dict) -> bool:
    if "domain_id" in f or "comparison_scope" in f or "standard_context" in f:
        return True
    for key in EV_KEYS:
        raw = f.get(key)
        for item in raw if isinstance(raw, (list, tuple)) else [raw]:
            if isinstance(item, dict) and ("project_code" in item or "sha256" in item):
                return True
    return False


def check_finding(f: dict, idx: AssetIndex | None = None, *, indices=None, originals=None) -> dict:
    """门禁详细结果（MCP 工具直接返回给智能体）。"""
    if indices is not None or originals is not None or is_cross_document(f):
        from ecoaudit.evidence_gate import check_cross_document
        return check_cross_document(f, indices or {}, originals or {})
    if idx is None:
        return {"passed": False, "errors": ["单文档核验缺少索引"]}
    n = normalize_finding(f, idx)
    errs = []
    real, fake, seen = [], [], set()
    for aid, q in n["evidence"]:
        if aid in seen and not q:
            continue
        seen.add(aid)
        (real if idx.exists(aid) else fake).append((aid, q))
    if fake:
        errs.append(f"不存在的 Asset_ID: {sorted({a for a, _ in fake})}（请用 search_assets / get_table 返回的原样 ID，项目编码 {idx.project_code}）")
    real_ids = list(dict.fromkeys(a for a, _ in real))
    if len(real_ids) < 2:
        errs.append(f"真实证据不足 2 条（当前识别到 {len(real_ids)} 个真实 Asset_ID：{real_ids}）")
    for aid, q in real:
        if q and not _quote_ok(q, idx, aid):
            errs.append(f"{aid} 引文与原文不符（原文：{idx.get(aid).text[:80]}）")
    ct = n["calculation"]
    calc_kind = None
    if isinstance(ct, dict):
        calc_kind = "trace"
        if "tool" not in ct:
            errs.append("计算过程缺少 tool（工具名）")
        if not any(k in ct for k in ("inputs", "formula", "scenarios", "result")):
            errs.append("计算过程缺少输入参数或结果")
        if not n["parameter_sources"] and not real_ids:
            errs.append("缺少参数出处")
    elif ct:
        calc_kind = "text"
    from ecoaudit.calculation_check import verify_legacy
    for key in CALC_KEYS:
        if key in f and f[key] is not None and f[key] != "":
            errs.extend(verify_legacy(f[key]))
    if not n["standard_reference"]:
        errs.append("缺少法规/标准依据（standard_reference）")
    res = {"passed": not errs, "mode": "legacy_single", "errors": errs, "real_asset_ids": real_ids,
           "asset_texts": {a: idx.get(a).text for a in real_ids},
           "standard_reference": n["standard_reference"], "calculation": calc_kind}
    if errs:
        res["how_to_fix"] = ("按 errors 修正后最多再调用 1 次；仍不通过就不要输出这条疑点，并在“核查过程说明”里写明原因。"
                             "最简传参示例见 example（asset_ids 填 ≥2 个真实 ID；quotes 可选，填了就必须与 asset_texts 原文逐字一致）。")
        res["example"] = EXAMPLE
    else:
        res["next_step"] = "证据格式和引用已检查，仍须复核公式、适用条件和结论。"
    return res


def verify_finding(f: dict, idx: AssetIndex | None = None, *, indices=None, originals=None) -> tuple[bool, list[str]]:
    r = check_finding(f, idx, indices=indices, originals=originals)
    return r["passed"], r["errors"]


def crop_pdf_evidence(pdf_path: str | Path, idx: AssetIndex, asset_ids: list[str],
                      out_dir: str | Path, scale: float = 2.0, pad_lines: int = 3, prefix: str | None = None) -> list[str]:
    """把证据所在页渲染为 PNG，高亮证据行，并裁出上下文区域。返回图片路径。"""
    import pypdfium2 as pdfium
    from PIL import ImageDraw

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    by_page: dict[int, list] = {}
    for aid in asset_ids:
        a = idx.get(aid)
        if a:
            by_page.setdefault(a.page, []).append(a)
    paths = []
    with pdfium.PdfDocument(str(pdf_path)) as pdf:
        for page, assets in sorted(by_page.items()):
            img = pdf[page - 1].render(scale=scale).to_pil().convert("RGB")
            overlay = img.copy()
            d = ImageDraw.Draw(overlay)
            for a in assets:
                x0, t, x1, b = [v * scale for v in a.bbox]
                d.rectangle([x0 - 4, t - 3, x1 + 4, b + 3], fill=(255, 220, 0))
            from PIL import Image
            img = Image.blend(img, overlay, 0.35)
            d = ImageDraw.Draw(img)
            for a in assets:
                x0, t, x1, b = [v * scale for v in a.bbox]
                d.rectangle([x0 - 4, t - 3, x1 + 4, b + 3], outline=(220, 30, 30), width=3)
            tops = [a.bbox[1] for a in assets]
            bots = [a.bbox[3] for a in assets]
            lh = 15 * pad_lines
            crop = (0, max(0, (min(tops) - lh) * scale), img.width,
                    min(img.height, (max(bots) + lh) * scale))
            p = out_dir / f"{prefix or idx.project_code}_P{page:03d}.png"
            img.crop(crop).save(p)
            paths.append(str(p))
    return paths
