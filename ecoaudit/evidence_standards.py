"""Closed set of clause references for cross-document engineering review.

The registry licenses a *question* to investigate. It never returns a legal
finding. Only explicit, supported sector and indicator combinations qualify.
"""
from __future__ import annotations

from datetime import date
import re
import unicodedata

from ecoaudit.parser.assets import AssetIndex
from ecoaudit.ontology.standard_resolver import resolve_standard

LIST_SOURCE = "https://www.mee.gov.cn/xxgk2018/xxgk/xxgk06/202012/t20201216_813415.html"
LIST_GUIDE = "https://www.mee.gov.cn/xxgk2018/xxgk/xxgk15/202012/t20201230_815443.html"
COATING_SOURCE = "https://std.samr.gov.cn/db/search/stdDBDetailed?id=F35F7B9AAC1FA394E05397BE0A0A1FBB"
LIST_TITLE = "环办环评函〔2020〕688号"
COATING_TITLE = "DB32/4439-2022"
CLAUSES = {
    LIST_TITLE + "第6条": (LIST_SOURCE, {"equipment_count"}),
    LIST_TITLE + "第8条": (LIST_SOURCE, {"fill_kg", "times_per_year", "cycle_hours", "cycle_days"}),
    COATING_TITLE + "第4.1.1条": (COATING_SOURCE, {"nmhc_mg_m3"}),
}

# Refuse to infer a province from ambiguous names (e.g. 泰州 vs 台州).
_PROVINCES = {
    "浙江省": "杭州市|宁波市|温州市|嘉兴市|湖州市|绍兴市|金华市|衢州市|舟山市|台州市|丽水市",
    "江苏省": "南京市|无锡市|徐州市|常州市|苏州市|南通市|连云港市|淮安市|盐城市|扬州市|镇江市|泰州市|宿迁市",
}
_LOCATION = re.compile(r"^(?:建设地点|项目所在地|建设地址|项目地址|建设项目地点):?(.+)")
_INDUSTRY = re.compile(r"^(?:国民经济行业类别|行业类别|所属行业)(?:\([^()]+\))?:?(?:[A-Z]?\d{2,4})?([\u4e00-\u9fff、]{2,50})")
_DATE_TRANSLATE = str.maketrans("〇零O○一二三四五六七八九", "0000123456789")
_EXCLUDED = re.compile("家具|汽车|工程机械|钢结构|船舶")
# Limited to explicitly reviewed categories. A negative assertion about
# sector-specific checklists in the request cannot enroll another industry.
_REVIEWED = re.compile(
    r"(?:金属|木质|塑料|竹、藤|其他)?家具制造业?|化学原料和(?:化学)?制品制造业?|"
    r"煤化工|铁合金(?:冶炼)?|铸造|固体废物利用及处置|城镇生活垃圾集中处置"
)


def _clean(s: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s))


def _metadata(idx: AssetIndex):
    regions, sectors, proof = set(), set(), []
    cover = ""
    # A bordered row can also appear as several incomplete TXT fragments.
    sector_rows = {a.page for a in idx.assets
                   if a.kind == "ROW" and a.page <= 12 and _INDUSTRY.match(_clean(a.text))}
    for a in idx.assets:
        if a.kind not in ("TXT", "ROW", "TBL"):
            continue
        line = _clean(a.text)
        if a.page == 1:
            cover += line
        if a.page > 12:
            continue
        if address := _LOCATION.match(line):
            for province, cities in _PROVINCES.items():
                if re.match(f"(?:{province}|{cities})", address[1]):
                    regions.add(province)
                    proof.append(a.asset_id)
                    break
            else:
                explicit = re.match(
                    r"(?:(?:河北|山西|辽宁|吉林|黑龙江|安徽|福建|江西|山东|河南|湖北|湖南|广东|海南|"
                    r"四川|贵州|云南|陕西|甘肃|青海)省|(?:北京|天津|重庆|上海)市|"
                    r"(?:广西壮族|新疆维吾尔|宁夏回族|内蒙古|西藏)自治区)", address[1])
                if explicit:
                    regions.add(explicit[0])
                    proof.append(a.asset_id)
        if (a.kind == "ROW" or a.page not in sector_rows) and (industry := _INDUSTRY.match(line)):
            sectors.add(re.split(r"建设项目行业类别|建设性质|项目类别|行业代码", industry[1])[0])
            proof.append(a.asset_id)
    return regions, sectors, proof, cover


def _cover_months(cover: str):
    # Year and month are common on report covers. Do not guess an exact day.
    text = cover.translate(_DATE_TRANSLATE).replace("年十月", "年10月").replace("年十", "年1")
    for y, m in re.findall(r"(20\d\d)年(\d{1,2})月", text):
        if 1 <= int(m) <= 12:
            yield date(int(y), int(m), 1)


def review_clause(reference, context, documents: list[AssetIndex], records: list[dict]):
    """Return a verified clause, a proof trail, and specific missing prerequisites."""
    ref = _clean(reference).replace("—", "-") if isinstance(reference, str) else ""
    if ref not in CLAUSES:
        return {}, ["未登记的法规版本、条款或不唯一的依据"]
    source, fields = CLAUSES[ref]
    result = {"reference": ref, "source": source, "purpose": "工程事实复核", "legal_determination": None}
    if not isinstance(context, dict) or not documents or not records:
        return result, ["缺少条款适用上下文或已核实原件"]
    errors = []
    allowed = {"medium", "region", "industry", "as_of"}
    allowed.update({"sector_list"} if ref.startswith(LIST_TITLE) else {"mode", "process"})
    if set(context) - allowed:
        errors.append("条款上下文含未能核实的附加断言")
    region, industry = context.get("region"), context.get("industry")
    try:
        when = date.fromisoformat(context.get("as_of", ""))
    except (TypeError, ValueError):
        return result, ["缺少有效的评价日期 as_of（YYYY-MM-DD）"]
    evidence = [_metadata(doc) for doc in documents]
    regions = set().union(*(row[0] for row in evidence))
    sectors = set().union(*(row[1] for row in evidence))
    result["context_ids"] = [aid for row in evidence for aid in row[2]]
    if not isinstance(region, str) or regions != {region}:
        errors.append("建设地点与申报地域不一致，或原件未标明可核验的省市")
    if not isinstance(industry, str) or not industry or sectors != {industry}:
        errors.append("行业与原件明确标注的行业类别不一致或缺证")
    if any(when < dt for row in evidence for dt in _cover_months(row[3])):
        errors.append("评价日期早于引证报告月份")
    if context.get("medium") != "废气" or any(r["field"] not in fields for r in records):
        errors.append("所引条款与介质、指标或工艺不对应")

    if ref.startswith(LIST_TITLE):
        result["interpretation"] = LIST_GUIDE
        if when < date(2020, 12, 16):
            errors.append("评价日期早于所引文件公开日期")
        if not any("污染影响类" in row[3] for row in evidence):
            errors.append("缺少污染影响类项目依据")
        if context.get("sector_list") is not False or not _REVIEWED.fullmatch(str(industry)):
            errors.append("未排除行业专项重大变动清单适用，需先核对行业清单")
        if ref.endswith("第8条"):
            if any("废气" not in r["context"] for r in records):
                errors.append("未能将各项活性炭证据定位到废气治理工序")
            result["missing_for_determination"] = [
                "治理措施实际变化与第6条排放后果，或无组织大气污染物排放量增幅达到10%的证据",
                "无组织改为有组织、措施强化或改进等除外情形的核实材料",
            ]
        else:
            result["missing_for_determination"] = ["生产工艺、主要设备变化及第6条所列排放后果的实证"]
    else:
        # DB32/4439-2022 §§1, 3.10–3.11, 4.1.1 table 1. Other indicators,
        # monitor locations and exclusions need independent checks.
        if region != "江苏省" or _EXCLUDED.search(str(industry)):
            errors.append("不在江苏省适用地域或属于第1章排除行业")
        if context.get("process") != "工业涂装" or context.get("mode") != "有组织":
            errors.append("第4.1.1条仅核对工业涂装有组织排放")
        if any(r["scope"] != "车间或生产设施排气筒" or not r["outlet_id"] for r in records):
            errors.append("缺少排气筒监控位置或排口编号")
        if when < date(2023, 9, 28):
            errors.append("现有企业尚未执行，需另核新建企业环评审批或备案时间")
        result["missing_for_determination"] = ["采样、监测方法与工况证明，其他适用标准和排放速率核查"]
    # Preserve the source-specific gate; only pass evidence-bound scope to
    # the common resolver. A general clause match cannot override a mismatch.
    standard = LIST_TITLE if ref.startswith(LIST_TITLE) else COATING_TITLE
    criteria = dict(context)
    if standard == LIST_TITLE:
        criteria.update(pollution_impact=any("污染影响类" in row[3] for row in evidence))
    else:
        criteria.update(pollutant="NMHC", monitor="排气筒")
    resolved = resolve_standard(criteria, standard)
    selected = resolved["candidates"]
    result.update(seed_hash=resolved["seed_hash"], seed_version=resolved["seed_version"],
                  steps=selected[0]["steps"] if selected else [])
    if resolved["status"] != "applicable" or not any(
            clause.startswith(ref[len(standard):]) for clause in selected[0]["clauses"]):
        errors.append("六步适用性校核未通过或缺少所引条款")
    result["applicable_for_review"] = not errors
    if not errors:
        result["verified_context"] = dict(context)
    return result, errors
