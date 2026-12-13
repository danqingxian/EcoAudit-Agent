"""Strict cross-document fact verification. Never issues a legal decision.

The caller resolves trusted indexes and originals by project_code. Each evidence
row cites the exact value-bearing asset. Rule-derived context, such as a table
header or a previous line specifying design assumptions, is returned separately.
"""
from __future__ import annotations

from itertools import combinations
import math
from pathlib import Path
import re

from ecoaudit.carbon_compare import extract
from ecoaudit.equipment import _inventory, paired_titles, norm
from ecoaudit.evidence_standards import review_clause
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.reconcile import UNIT, _fingerprint, _text, conflicting_periods, period_sources, project_numbers

_FIELDS = {"project_code", "evidence", "comparison_scope", "calculation",
           "standard_reference", "standard_context"}
_CLAIMS = {"project_code", "asset_id", "quote", "value", "unit", "field", "sha256",
           "version", "role", "stage", "scope", "facility_id", "outlet_id", "name", "model"}
_STAGES = {"eia": r"环境影响报告[表书]", "acceptance": r"(?:环境保护|环保)?验收(?:监测|调查)?报告",
           "procurement": r"采购(?:合同|技术协议|设备清单)", "permit": r"排污许可证"}
_CONCENTRATION = re.compile(
    r"(?P<outlet>DA[-_]?\d{1,6})工业涂装(?:车间|生产设施)排气筒有组织非甲烷总烃"
    r"(?:排放)?浓度(?:为|:)(?P<value>\d+(?:\.\d+)?)mg/m3(?=$|[，,。;])", re.I)


def _stage(idx: AssetIndex):
    cover = "".join(_text(a.text) for a in idx.page_assets(1) if a.kind in ("TXT", "TBL"))
    matches = [key for key, pattern in _STAGES.items() if re.search(pattern, cover)]
    return matches[0] if len(matches) == 1 else None


def _check_original(idx, path, code, row, hashes):
    declared = row.get("sha256")
    if not isinstance(declared, str) or not re.fullmatch("[a-f0-9]{64}", declared):
        return "每项证据都须给出小写原件 SHA-256 版本"
    if idx is None or not path or idx.project_code != code or Path(path).name != idx.source_pdf:
        return "原件或索引缺失，或文档编码、文件名不匹配"
    if code not in hashes:
        hashes[code] = fingerprint(Path(path))
    if not (declared == row.get("version", declared) == idx.source_sha256 == hashes[code]):
        return "声明版本、索引与原件 SHA-256 不一致"
    return None


def _carbon_facts(idx, stage, asset, quote, facts):
    """Require the quoted number to be the extracted fact, not a nearby one."""
    for r in facts:
        if r["ids"][-1] != asset.asset_id or r.get("derived") or r["role"] == "环评转引":
            continue
        if asset.kind == "CELL":
            if quote != asset.text.strip():
                continue
        else:
            # Full extracted phrase includes the cited amount and its *original*
            # unit. Never accept just a substring of a decimal, sign, or rate.
            phrase = _text(r["excerpt"])
            if (not phrase or len(r["excerpt"]) >= 95 or phrase not in _text(quote)
                    or re.search(re.escape(phrase) + r"[\d./%‰a-zA-Z³²]", _text(asset.text))):
                continue
        ids = r["ids"]
        # The process can be explicit on the preceding physical line of
        # the same sentence, e.g. “废气设计风量…VOCs 初始浓度约 / 52.9mg/m3”.
        first = idx.get(ids[0])
        if first.kind == "TXT" and (match := re.fullmatch(r"(.+_TXT_L)(\d+)", first.asset_id)):
            prev = idx.get(match[1] + str(int(match[2]) - 1).zfill(len(match[2])))
            if (prev and prev.page == first.page and prev.kind == "TXT"
                    and "废气" in re.split(r"[。;；!！?？]", prev.text)[-1]
                    and (not prev.bbox or not first.bbox or first.bbox[1] - prev.bbox[3] < 38)):
                ids = [prev.asset_id, *ids]
        role = {"procurement": "采购记载", "permit": "许可记载"}.get(stage, r["role"])
        yield dict(field=r["field"], value=r["value"], unit=r["unit"], scope=r["scope"],
                   role=role, context_ids=ids, identifier=r["facility"])


def _equipment_fact(asset, quote, entries, stage):
    if stage not in ("eia", "acceptance") or asset.kind != "CELL" or quote != asset.text.strip():
        return None
    selected = [r for r in entries if r["quantity_id"] == asset.asset_id]
    if len(selected) != 1:
        return None
    item = selected[0]
    if (not item["unit"] or item["value"] is None or item.get("scope") or item.get("scope_ids")
            or sum(norm(r["name"]) == norm(item["name"]) for r in entries) != 1):
        return None
    return dict(field="equipment_count", value=item["value"], unit=item["unit"], name=item["name"],
                model=item.get("model") or "", process=item.get("process") or "",
                scope="项目设备数量", role="验收实际数量" if stage == "acceptance" else "环评记载",
                context_ids=item["ids"], identifier="")


def _record(idx, stage, row, cache):
    aid, quote = row.get("asset_id"), row.get("quote")
    if (not isinstance(aid, str) or not aid.startswith(idx.project_code + "_P")
            or not (asset := idx.get(aid)) or not isinstance(quote, str)
            or not quote.strip() or quote.strip() not in asset.text):
        return None
    quote = quote.strip()
    field = row.get("field")
    value = row.get("value")
    if (not isinstance(field, str) or type(value) not in (int, float)
            or (isinstance(value, float) and not math.isfinite(value))):
        return None
    if field == "equipment_count":
        if "inventory" not in cache:
            cache["inventory"] = _inventory(idx, stage == "acceptance")
        item = _equipment_fact(asset, quote, cache["inventory"], stage)
        if not item or row.get("name") != item["name"]:
            return None
    elif field == "nmhc_mg_m3":
        match = _CONCENTRATION.fullmatch(_text(asset.text).rstrip("。;,"))
        if not match or match[0] not in _text(quote):
            return None
        item = dict(field=field, unit="mg/m³", value=float(match["value"]), context_ids=[aid],
                    scope="车间或生产设施排气筒", role="排放浓度记载", identifier=match["outlet"].upper())
    else:
        if "carbon" not in cache:
            cache["carbon"] = extract(idx, stage == "acceptance", preserve_sources=True)
        matches = [r for r in _carbon_facts(idx, stage, asset, quote, cache["carbon"])
                   if r["field"] == field and r["value"] == value]
        if len(matches) != 1:
            return None
        item = matches[0]
    if value != item["value"] or row.get("unit") != item["unit"]:
        return None
    identifier = item.pop("identifier").upper()
    context = "".join(_text(idx.get(k).text) for k in item["context_ids"])
    item.update(asset_id=aid, page=asset.page, quote=quote, project_code=idx.project_code,
                stage=stage, sha256=idx.source_sha256, context=context,
                facility_id="" if identifier.startswith("DA") else identifier,
                outlet_id=identifier if identifier.startswith("DA") else "")
    return item


def _scope_problems(scope, rows, records, documents):
    errors = []
    if scope not in ("project", "facility", "outlet"):
        errors.append("须明确选择 project、facility 或 outlet 核验范围")
    if len(documents) < 2 or len({_fingerprint(d) for d in documents}) != len(documents):
        errors.append("至少需要两份不同原件，副本不能互证")
    for first, second in combinations(documents, 2):
        a, b = paired_titles(first, second)
        if len(a) != 1 or a.keys() != b.keys():
            errors.append("项目名称、建设单位不匹配或缺乏唯一项目身份")
            break
    if len(project_numbers(documents)) > 1:
        errors.append("原件中的建设项目代码不同")
    sources = {doc.project_code: doc for doc in documents}
    periods = []
    for record in records:
        doc = sources[record["project_code"]]
        positions = {a.asset_id: n for n, a in enumerate(doc.assets)}
        parts = period_sources(doc, record["context_ids"], positions)
        record["period_ids"] = [p["asset_id"] for p in parts if p["asset_id"] not in record["context_ids"]]
        periods.append({"source_parts": parts})
    if conflicting_periods(periods):
        errors.append("原件统计年份、分期或技改前后范围冲突")
    if len({r["stage"] for r in records}) < 2 or any(not r["stage"] for r in records):
        errors.append("原件封面无法证明不同阶段")
    if len({(r["field"], r["scope"], r["unit"]) for r in records}) != 1:
        errors.append("不同指标、计量单位或统计范围不能直接比较")
    if len({r["project_code"] for r in records}) != len(records):
        errors.append("单一指标在同一文档中须唯一绑定，不能重复计数")
    for row, r in zip(rows, records):
        if any(key in row and row[key] != r.get(key)
               for key in ("stage", "scope", "role", "facility_id", "outlet_id", "name", "model")):
            errors.append(f"{r['asset_id']} 声明的阶段、角色、身份或范围与原件不符")
        ids = set(UNIT.findall(r["context"].upper()))
        if ids and ids != {r["facility_id"] or r["outlet_id"]}:
            errors.append(f"{r['asset_id']} 原件出现其他编号，设施或排口归属不唯一")
    if scope == "project":
        if any(r["facility_id"] or r["outlet_id"] or r["scope"] not in ("合计", "项目设备数量")
               for r in records):
            errors.append("仅可核对项目合计或唯一设备数量，局部或未知口径不能作为项目总量")
    else:
        key = "facility_id" if scope == "facility" else "outlet_id"
        identities = {r[key] for r in records}
        if any(r["role"] == "设计估算" for r in records):
            errors.append("验收转引的设计估算只可用于项目层对照")
        if len(identities) != 1 or "" in identities:
            errors.append("缺少唯一共同的同类原件编号，排口不能替代设施")
        if any(r["scope"] not in ("合计", "车间或生产设施排气筒") for r in records):
            errors.append("无法证实各编号下均为整套或同一排放监控口径")
    if any(r.get("name") for r in records):
        if len({(norm(r.get("name", "")), norm(r.get("process", ""))) for r in records}) != 1:
            errors.append("设备或工序不一致")
        if len({norm(r["model"]) for r in records if r.get("model")}) > 1:
            errors.append("设备型号不一致")
    return errors


def check_cross_document(finding: dict, indices: dict[str, AssetIndex], originals: dict[str, Path]) -> dict:
    """Five non-compensating checks, preserving source order for e0, e1, …."""
    from ecoaudit.calculation_check import verify_calculations

    problems = {k: [] for k in ("version", "quote", "scope", "calculation", "standard")}
    rows = finding.get("evidence")
    scope = finding.get("comparison_scope")
    if not isinstance(rows, list) or not 2 <= len(rows) <= 64:
        problems["version"].append("跨文档核验需要 2 至 64 项结构化证据")
        rows = []
    if set(finding) - _FIELDS:
        problems["scope"].append("包含未核实的附加声明，禁止用事实核查签发合规或重大变动结论")
    hashes, docs, stages, caches = {}, {}, {}, {}
    records = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(code := row.get("project_code"), str) or not code:
            problems["version"].append(f"e{i} 缺少文档编号 project_code")
            continue
        if set(row) - _CLAIMS:
            problems["scope"].append(f"e{i} 含未核实的附加证据属性")
        idx = indices.get(code)
        try:
            issue = _check_original(idx, originals.get(code), code, row, hashes)
        except OSError:
            issue = "无法读取原件以复核 SHA-256"
        if issue:
            problems["version"].append(f"e{i} {issue}")
            continue
        if code not in docs:
            docs[code] = idx
            stages[code] = _stage(idx)
            caches[code] = {}
        item = _record(idx, stages[code], row, caches[code])
        if item is None:
            problems["quote"].append(f"e{i} Asset_ID、完整逐字引文、数值、单位或表头绑定未通过")
        else:
            records.append(item)
    if len(set(hashes.values())) < 2:
        problems["version"].append("至少需要两份不同版本的原件")
    if finding.get("project_code") is not None and finding["project_code"] not in list(docs):
        problems["version"].append("主文档编号未出现在证据中")
    if not rows or len(records) != len(rows):
        problems["quote"].append("存在未经原件核实的证据")
        for name in ("scope", "calculation", "standard"):
            problems[name].append("证据不完整，不能核验")
        standard = {}
    else:
        documents = list(docs.values())
        problems["scope"].extend(_scope_problems(scope, rows, records, documents))
        values = [dict(value=r["value"], unit=r["unit"]) for r in records]
        problems["calculation"].extend(verify_calculations(finding.get("calculation"), values))
        standard, issues = review_clause(finding.get("standard_reference"), finding.get("standard_context"),
                                         documents, records)
        problems["standard"].extend(issues)

    limits = ["仅核验文件中明确记载的工程事实与算式，不作重大变动或达标认定。"]
    if scope == "project":
        limits.append("项目层对照不能证明同一设施、排口或各工序的分配。")
    if any(r["role"] == "设计估算" for r in records):
        limits.append("验收文件转引的设计估算不能替代建成实测，需补充装填记录和运行台账。")
    checks = {k: not errors for k, errors in problems.items()}
    return {"passed": all(checks.values()), "checks": checks,
            "errors": [f"{k}: {message}" for k, errors in problems.items() for message in errors],
            "verified_scope": scope if checks["scope"] and checks["version"] else None,
            "verified_evidence": [{k: v for k, v in row.items() if k != "context"} for row in records],
            "standard": standard, "limitations": limits}
