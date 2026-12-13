"""Resolve references for fact review. This module never decides legal compliance."""
from __future__ import annotations

from datetime import date
from math import isfinite
import re
import unicodedata

import yaml

from ecoaudit.core.domain_registry import ROOT, digest

SEED = ROOT / "eco_eia" / "ontology_seed.yaml"
STEPS = ("region", "industry_process_facility", "time", "monitoring", "exclusions", "precedence")
PROVINCES = ({name+"省" for name in
              "河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西 山东 河南 湖北 湖南 广东 海南 四川 贵州 云南 陕西 甘肃 青海".split()}
             | set("内蒙古自治区 广西壮族自治区 西藏自治区 宁夏回族自治区 新疆维吾尔自治区 北京市 天津市 上海市 重庆市".split()))


def load_seed():
    return yaml.safe_load(SEED.read_text(encoding="utf8"))


def _clean(value):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value))).replace("—", "-")


def _date(value):
    try:
        return date.fromisoformat(value)
    except (ValueError, TypeError):
        return None


def _timing(doc, c, passed, missing, reject):
    when, start = _date(c.get("as_of")), _date(doc["start"])
    built = _date(c.get("approval_date"))
    if not when or ("approval_date" in c and not built):
        return missing("评价或审批日期缺失或无效")
    if built and built > when:
        return missing("审批时间晚于评价时间，需确认建设阶段")
    if when < start:
        return reject("尚未达到所查版本起始日期")
    if doc["kind"] == "general" and not built:
        return missing("需环评批准日期确定表1或表2")
    if "existing" in doc and c.get("mode") not in doc.get("immediate_modes", []):
        if when < _date(doc["existing"]):
            if not built:
                return missing("过渡期需环评审批或备案日期")
            if built < start:
                if doc["kind"] == "fugitive" and c.get("early_implementation") is not False:
                    return missing("核实地方提前实施规定及日期")
                return reject("现有设施仍处过渡期")
    return passed("已进入所查时段")


def _candidate(doc, c):
    kind, sid = doc["kind"], doc["id"]
    steps, missing, exclusions = [], [], []
    industry, process = str(c.get("industry") or ""), str(c.get("process") or "")
    mode, monitor = c.get("mode"), c.get("monitor")
    pollutant = c.get("pollutant")
    medium = c.get("medium")
    nmhc = pollutant in ("NMHC", "非甲烷总烃")
    clauses = doc["clauses"]
    air = kind not in ("waste", "change")

    def mark(step, status, reason):
        steps.append(dict(step=step, code=STEPS[step-1], status=status, reason=reason))
        if status == "needs_evidence":
            missing.append(reason)
        if status == "excluded":
            exclusions.append(reason)

    def check(step, test, reason):
        mark(step, "needs_evidence" if test is None else "match" if test else "excluded", reason)

    region = c.get("region")
    check(1, (doc["region"] in (region, "全国")) if str(region) in PROVINCES else None,
          f"核对地域范围 {doc['region']}")
    if not industry.strip() or not medium:
        check(2, None, "行业及介质")
    elif kind == "change":
        check(2, c.get("pollution_impact") if type(c.get("pollution_impact")) is bool else None,
              "污染影响类项目依据")
    elif kind == "waste":
        check(2, (medium in ("固废", "固体废物", "危险废物") and c.get("waste") == "废活性炭"
                  and process in ("VOCs治理", "烟气治理", "化学原料和化学制品脱色", "化学原料和化学制品除杂",
                                  "化学原料和化学制品净化")) if process and c.get("waste") else None,
              "废活性炭产生环节及来源")
    elif medium != "废气":
        check(2, False, "限废气")
    elif kind == "furniture":
        check(2, "家具制造" in industry, "家具制造行业")
    elif kind == "coating":
        check(2, process in ("涂装", "工业涂装", "喷涂", "喷漆", "喷塑", "浸漆", "涂装烘干")
              if process else None, "工业涂装工序")
    elif kind == "general":
        check(2, bool(c.get("facility") or process) or None, "污染源设备或工序")
    else:
        check(2, True, "挥发性有机物无组织排放")

    _timing(doc, c, lambda x: check(3, True, x), lambda x: check(3, None, x), lambda x: check(3, False, x))

    if air:
        clauses = [r for r in clauses if (not mode or mode == r["scope"]) and
                   (not monitor or monitor == r["monitor"])]
        if not clauses:
            check(4, False, "排放方式或监测位置不在已核查条款内")
        elif not mode or not monitor or not pollutant:
            check(4, None, "排放方式、监测位置及污染物")
        elif kind in ("coating", "furniture", "fugitive") and not nmhc and pollutant != "VOCs":
            check(4, None, "其他污染物需另查相应子项")
        elif kind == "furniture" and nmhc:
            check(4, None, "不可将VOCs直接替换为NMHC")
        else:
            period = c.get("period")
            clauses = [r for r in clauses if not period or r.get("period", period) == period]
            check(4, bool(clauses), "监测位置与取样时间口径")
    else:
        mark(4, "not_applicable", "按工程变化或废物来源复核，无排气筒浓度比较")

    if kind == "change":
        check(5, _absent(c, "sector_list"), "优先排查行业专项清单")
    elif kind == "general":
        if c.get("facility") in ("锅炉", "工业炉窑", "炼焦炉", "火电厂", "水泥厂"):
            check(5, False, "第1.2条行业标准优先")
        elif mode == "无组织" and c.get("local_unorganized_enabled") is not True:
            check(5, None, "第9.2条需本地区实施决定")
        else:
            check(5, _absent(c, "national_sector_standard"), "国家行业标准适用排查")
    elif kind == "fugitive":
        check(5, _absent(c, "national_sector_standard"), "其他国家行业标准已管控时从其规定")
    elif kind == "waste":
        code = c.get("waste_code")
        if any(v in (process, code) for v in doc["exclusions"]) or "餐饮" in industry:
            check(5, False, "核查附表排除的来源或代码")
        else:
            check(5, code == "900-039-49" if code else None, "核查废物代码及豁免清单")
    elif sid == "DB33/2146-2018":
        special = c.get("special_area")
        if type(special) is bool:
            clauses = [r for r in clauses if r.get("special", special) == special]
        if c.get("provincial_sector_standard") is True:
            check(5, False, "浙江省行业型标准已有规定")
        elif mode == "有组织" and type(special) is not bool:
            check(5, None, "核实特别限值区域及执行时段")
        else:
            check(5, _absent(c, "provincial_sector_standard"), "浙江省行业标准优先")
    elif kind == "coating":
        check(5, not any(name in industry for name in doc["exclusions"]), "核对工业涂装排除行业")
    else:
        check(5, True, doc["note"])

    selected = [r["id"] + r.get("table", "") for r in clauses]
    if kind == "general" and _date(c.get("approval_date")):
        selected.append("表1" if _date(c["approval_date"]) < _date(doc["start"]) else "表2")
    limits = []
    if not missing and not exclusions and nmhc:
        for r in clauses:
            if "nmhc" in r:
                value = r.get("auto_nmhc", r["nmhc"]) if "汽车制造" in industry else r["nmhc"]
                limits.append(dict(value=value, unit="mg/m³", pollutant="NMHC", monitor=monitor,
                                   period=r["period"], mode=mode, clause=r["id"]+r["table"]))
    return dict(id=sid, status="excluded" if exclusions else "needs_evidence" if missing else "applicable",
                steps=steps, missing=missing, exclusions=exclusions, limits=limits, source=doc["source"],
                clauses=list(dict.fromkeys(selected)) if not exclusions else [], note=doc["note"])


def _absent(c, field):
    return not c[field] if type(c.get(field)) is bool else None


def _precedence(doc, row, c, selected):
    """A location-specific, period-specific displacement has no effect on other indicators."""
    edges = []
    if row["status"] == "applicable":
        if doc.get("supersedes"):
            edges.append(dict(type="SUPERSEDES", source=doc["id"], target=doc["supersedes"], scope="版本"))
        if doc.get("displaces") and row["limits"]:
            edges.append(dict(type="SUPERSEDES", source=doc["id"], target=doc["displaces"], scope="同口径NMHC"))
        for limit in row["limits"]:
            permit = c.get("permit_limit")
            # The caller supplies the verified permit's terms, never a free-floating number.
            if not isinstance(permit, dict) or not permit.get("asset_id"):
                continue
            value = permit.get("value")
            if (type(value) in (int, float) and 0 <= value < limit["value"] and isfinite(value)
                    and all(permit.get(k) == limit[k] for k in ("unit", "pollutant", "mode", "monitor", "period"))
                    and permit.get("basis") == c.get("basis") and c.get("basis")
                    and permit.get("facility") == c.get("facility") and c.get("facility")):
                edges.append(dict(type="STRICTER_THAN", source=permit["asset_id"], target=row["id"],
                                  clause=limit["clause"], scope="同口径NMHC", value=value))
    if doc["kind"] == "general" and selected and row["status"] != "excluded":
        row.update(status="excluded", clauses=[], limits=[])
        row["exclusions"].append("浙江已定限的同口径项目不重复执行综合标准")
    row["steps"].append(dict(step=6, code=STEPS[-1], status=row["status"],
                             reason="比较相同口径下的替代和从严关系" if edges else "无可确认的更严格或替代关系"))
    return edges


def resolve_standard(context: dict, standard_id: str | None = None):
    """Use one request per pollutant and monitoring point. A match enables review only."""
    return resolve_catalog(load_seed(), context, standard_id)


def resolve_catalog(seed, context, standard_id=None):
    docs = seed["standards"]
    candidates, relations = [], []
    ctx = context if isinstance(context, dict) else {}
    displaced = False
    for doc in docs:
        row = _candidate(doc, ctx)
        if doc.get("displaces") and row["limits"]:
            displaced = True
        candidates.append(row)
    kept = []
    for row, doc in zip(candidates, docs):
        if standard_id is not None and _clean(standard_id) != _clean(doc["id"]):
            continue
        relations.extend(_precedence(doc, row, ctx, displaced))
        kept.append(row)
    status = next((s for s in ("applicable", "needs_evidence", "excluded")
                   if any(row["status"] == s for row in kept)), "unknown")
    return dict(status=status, candidates=kept, relations=relations, seed_version=seed["version"],
                seed_hash=digest(seed), legal_determination=None)
