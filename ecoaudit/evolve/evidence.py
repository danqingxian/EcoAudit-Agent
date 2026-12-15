"""逐项核验证据。只在范围和数据均可确认时给出可复核的疑点，缺一项就返回 UNKNOWN。"""
from __future__ import annotations

import re
from dataclasses import asdict, is_dataclass

from ecoaudit.parser.assets import AssetIndex

_PASS, _FLAG, _SKIP, _UNKNOWN = "PASS", "VIOLATION", "NOT_APPLICABLE", "UNKNOWN"
_PUBLIC = re.compile(r"拟批准|拟审批|审批决定公告|受理公示|信息公示表|环评公示表|项目公示表|拟审查")
_REPORT = re.compile(r"环境影响报告[书表]|环评报告[书表]")
_NAME = re.compile(r"^(?:\d+[、.．]?)?(?:建设)?项目名称[:：|]?([^|，。；]+)")
_MASS = re.compile(r"(?:一次[性]?|每次|单次)?(?:装填|填装|填充)(?:活性炭)?量?(?:为|按|[:：=])?(?:[（(](?:kg|t|吨|千克)[）)])?\d+(?:\.\d+)?(?:kg|千克|公斤|吨|t(?!/))", re.I)
_CYCLE = re.compile(r"(?:更换(?:周期|频次|频率)?(?:为|每|[:：=])?\d+(?:\.\d+)?(?:小时|天|个月|月|年|h)|(?:每|一|\d+)(?:个?月|年|天|小时|h)更换(?:一次|\d+次)|每?\d+(?:小时|个?月|天|h)更换)", re.I)
_NEGATED = re.compile(r"不含|无磷|未使用|未添加|不使用|不采用|无需|不涉及|仅供参考|未评价|漏评|未纳入|遗漏")
_FACTOR_ROW = re.compile(r"评价因子|污染因子|污染物(?:种类|名称|清单)?|水质指标|排放因子|产排污|源强|监测因子")


def compact(text):
    return re.sub(r"\s+", "", text or "")


def source_identity(idx: AssetIndex):
    """拒绝多项目公示摘要、缺页索引以及无正文身份的材料，不从文件名反推项目名称。"""
    lines = [(a, compact(a.text)) for a in idx.assets if a.kind != "CELL" and a.text.strip()]
    head = "".join(t for _, t in lines[:50])
    if _PUBLIC.search(head) or _PUBLIC.search(idx.source_pdf):
        return "", "公示或审批摘要不能替代单个项目的环评全本，请补充原报告及相关表格。"
    if not _REPORT.search(head):
        return "", "未识别到环评报告书或报告表的正文标题，请核对报告类型。"
    names = {m.group(1).split("项目代码")[0] for _, t in lines if (m := _NAME.match(t))}
    if len(names) != 1:
        return "", "项目名称缺失或包含多个项目，请按项目拆分并保留封面。"
    if idx.n_pages < 1 or len({a.page for a, _ in lines if 1 <= a.page <= idx.n_pages}) != idx.n_pages:
        return "", "报告存在未解析页或只索引了部分章节，不能据此判断遗漏。"
    return next(iter(names)), ""


def _hits(pairs):
    result, seen = [], set()
    for a, keyword in pairs:
        if a.asset_id not in seen:
            seen.add(a.asset_id)
            result.append({"asset_id": a.asset_id, "page": a.page, "keyword": keyword, "context": a.text[:200]})
    return result[:10]


def _factor(r, lines, result):
    scope = r["scope"]
    processes = scope.get("process_any", [])
    materials = scope.get("material_any", [])
    if not processes or not materials or "material" not in r.get("needs", []):
        return result(_UNKNOWN, "仅有工序关键词，须核实原辅料成分和对应废水污染物表。")
    linked = []
    for proc in processes:
        anchors = [(a, m) for a, t in lines if proc in t and not _NEGATED.search(t)
                   for m in materials if m in t and any(k in t for k in ("剂", "组分", "成分", "原料"))]
        # 只比较同一工序的明确因子行，禁止把材料表、生活污水或其他工序中的词当作评价证据。
        rows = [(a, t) for a, t in lines if proc + "废水" in t and
                _FACTOR_ROW.search(t + compact(a.table_title)) and
                re.search(r"COD|氨氮|总磷|总氮|SS|pH|悬浮物|石油类|氟化物|总镍|TP", t, re.I)]
        if anchors and rows:
            linked.append((proc, anchors, rows))
    if not linked:
        if not any(proc in t for _, t in lines for proc in processes):
            return result(_SKIP, "未识别到目标工序。")
        return result(_UNKNOWN, "缺少同一工序的成分证据或可辨认的废水评价因子清单。")
    pairs, found, missing = [], set(), []
    for proc, anchors, rows in linked:
        pairs.extend(anchors[:1])
        pairs.extend((a, proc + "废水") for a, _ in rows)
        flags = []
        for a, t in rows:
            if _NEGATED.search(t) or len(re.findall(r"[\u4e00-\u9fff]{2}废水", t)) > 1:
                return result(_UNKNOWN, "同一行涉及否定或多股废水，需逐项复核。", pairs)
            # 材料中的磷酸盐与出水总磷是不同的概念。
            after = t.partition(proc + "废水")[2]
            matched = {w for w in r["require_any"] if w != "磷酸盐" and (
                re.search(r"(?<![a-zA-Z])TP(?![a-zA-Z])", after, re.I) if w == "TP" else w in after)}
            flags.append(bool(matched))
            found.update(matched)
        if any(flags) != all(flags):
            return result(_UNKNOWN, "同一工序的不同因子行不一致，请核对表格及续表。", pairs, found)
        if not all(flags):
            missing.append(proc)
    if missing:
        return result(_FLAG, "在" + "、".join(missing) + "废水因子行中未见目标因子，请复核成分和表格。", pairs, found)
    return result(_PASS, "同一工序的废水评价因子行中已列目标因子。", pairs, found)


def _carbon(lines, result):
    # 只覆盖可明确归属的单套设施。多装置、替换与再生混合时不能跨装置拼接参数。
    candidates = [(a, t) for a, t in lines if "活性炭" in t or "活性炭" in compact(a.table_title)]
    if not candidates:
        return result(_SKIP, "未识别到活性炭设施。")
    equipment = [(a, t) for a, t in candidates if re.search(r"活性炭(?:纤维)?(?:吸附|处理|装置|箱)", t)
                 and not _NEGATED.search(t)]
    waste = [(a, t) for a, t in candidates if "废活性炭" in t and re.search(
        r"\d+(?:\.\d+)?(?:t|吨|kg|千克)/(?:年|a)", t, re.I)]
    if not equipment or not waste:
        return result(_UNKNOWN, "缺少明确的活性炭吸附设施或废活性炭年产生量。")
    pairs = [(equipment[0][0], "活性炭设施"), (waste[0][0], "废活性炭年产生量")]
    if (not any(re.search(r"(?:共|设置|配套|采用|设有)?(?<!\d)[1一]套.{0,8}活性炭", t) for _, t in equipment)
            or any(re.search(r"多套|(?:[2-9]|[1-9]\d+|两|二|三|四|五|六|七|八|九|十)套.{0,8}活性炭|脱附|再生|原址|类比项目", t)
                   for _, t in candidates)
            or len(set(re.findall(r"DA\d{3,}", " ".join(t for _, t in candidates)))) > 1):
        return result(_UNKNOWN, "需核对设施数量、取值归属及是否再生，暂不按单台装置核算。", pairs)
    fields = set()
    for field, rx in (("一次装填量", _MASS), ("更换周期", _CYCLE)):
        matches = [a for a, t in candidates if rx.search(t) and not _NEGATED.search(t)]
        if matches:
            fields.add(field)
            pairs.append((matches[0], field))
    absent = sorted({"一次装填量", "更换周期"} - fields)
    if absent:
        # 遇到疑似漏抽的参数，不能把解析失败直接当成报告遗漏。
        for _, t in lines:
            if ("一次装填量" in absent and re.search(r"(装填|填装|填充|活性炭用量)", t)
                    or "更换周期" in absent and "更换" in t and ("活性炭" in t or "周期" in t)):
                return result(_UNKNOWN, "识别到相关字段，但取值或设施归属待核实。", pairs, fields)
        return result(_FLAG, "已核算废活性炭年产生量，未检出" + "、".join(absent) + "，请复核计算依据。", pairs, fields)
    return result(_PASS, "已识别一次装填量和更换周期，数值合理性另行核算。", pairs, fields)


def _park_fill_scope(idx, doc, result):
    """A positive documentary discrepancy, not an absence inferred by keyword."""
    from ecoaudit.ontology.intake_graph import compile_review

    if doc["stage"] != "eia" or doc["kind"] in ("环评批复", "验收意见"):
        return result(_SKIP if doc["stage"] != "unknown" else _UNKNOWN, "仅核对项目环评正文。")
    if not doc["project"] or not doc["company"] or not doc["identity_ids"] or not idx.source_sha256:
        return result(_UNKNOWN, "请先核对环评项目与企业身份、原件指纹。")
    if len({a.page for a in idx.assets if a.kind != "OCR_RAW" and a.text.strip()
            and 1 <= a.page <= idx.n_pages}) != idx.n_pages:
        return result(_UNKNOWN, "部分页面未读，请对照原件核实。")
    if not any(f["field"] == "fill_kg" for f in doc["facts"]):
        return result(_UNKNOWN, "未取得可核对的装填质量，请先确认处理工艺和排口。")

    _, view = compile_review([doc], {doc["code"]: idx})
    for row in view["diagnostics"]:
        if row["kind"] == "scope_review":
            pairs = [(idx.get(e["ids"][-1]), "装填量") for e in row["evidence"]]
            if len({a.page for a, _ in pairs}) >= 2:
                return result(_FLAG, row["text"], pairs)
    for row in view["checks"]:
        if row["status"] == "consistent" and row["kind"] in {"spent", "fresh"}:
            return result(_PASS, row["text"] + " 仅核对该组装填和更换依据。",
                          [(idx.get(e["ids"][-1]), e["field"]) for e in row["evidence"]])
    return result(_UNKNOWN, "请先核实设施编号、单箱和整套装填口径及逐次更换台账。")


def run_rule(rule, idx: AssetIndex) -> dict:
    """只有经过约束的模板可自动执行，模型给出的自由关键词只能作为人工复核线索。"""
    r = asdict(rule) if is_dataclass(rule) else rule
    name, reason = source_identity(idx)

    def result(status, why, pairs=(), found=()):
        return {"rule_id": r["rule_id"], "report": idx.project_code, "project_name": name,
                "status": status, "reason": why, "scope_hits": _hits(pairs), "required_found": sorted(found)}

    source = r.get("source", {})
    if r["scope"].get("check") == "carbon_fill_scope":
        if (source.get("generator") != "template" or source.get("review_only")
                or source.get("derived_check") != "carbon_fill_scope"):
            return result(_UNKNOWN, "只接受有明确来源的园区衍生核查模板。")
        # Use the identity resolver of the same graph that supplies the facts.
        from ecoaudit.intake import analyse

        doc = analyse(idx)
        name = compact(doc["project"])
        return _park_fill_scope(idx, doc, result)
    if reason:
        return result(_UNKNOWN, reason)
    if source.get("generator") == "llm" or source.get("review_only"):
        return result(_UNKNOWN, "仅供人工核实的线索，尚未建立完整、可执行的证据条件。")
    lines = [(a, compact(a.text)) for a in idx.assets if a.kind != "CELL" and a.text.strip()]
    if r["scope"].get("check") == "carbon_basis":
        return _carbon(lines, result)
    return _factor(r, lines, result)
