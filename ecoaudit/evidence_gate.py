"""Strict cross-document fact verification. Never issues a legal decision.

The caller resolves trusted indexes and originals by project_code. Each evidence
row cites the exact value-bearing asset. Rule-derived context, such as a table
header or a previous line specifying design assumptions, is returned separately.
"""
from __future__ import annotations

from pathlib import Path
import re

from ecoaudit.core.domain_registry import load_domain
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.loader import fingerprint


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


def check_cross_document(finding: dict, indices: dict[str, AssetIndex], originals: dict[str, Path]) -> dict:
    """Five non-compensating checks, preserving source order for e0, e1, …."""

    try:
        domain = load_domain(finding.get("domain_id", "eco_eia"))
        adapter = domain.adapter()
    except ValueError as exc:
        return {"passed": False, "checks": dict.fromkeys(_CHECKS, False), "errors": [str(exc)]}
    return _check_bound(finding, indices, originals, domain, adapter)


_CHECKS = ("version", "quote", "scope", "calculation", "standard")


def _check_bound(finding, indices, originals, domain, adapter, *, minimum_sources=2):
    """Trusted adapters only. The public cross-document gate always requires two originals."""
    if minimum_sources not in (1, 2):
        raise ValueError("无效的原件数下限")
    problems = {k: [] for k in _CHECKS}
    calculation = {}
    rows = finding.get("evidence")
    scope = finding.get("comparison_scope")
    if not isinstance(rows, list) or not 2 <= len(rows) <= 64:
        problems["version"].append("跨文档核验需要 2 至 64 项结构化证据")
        rows = []
    if set(finding) - adapter.fields - {"domain_id"}:
        problems["scope"].append("包含超出核查范围的附加声明")
    hashes, docs, stages, caches = {}, {}, {}, {}
    records = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(code := row.get("project_code"), str) or not code:
            problems["version"].append(f"e{i} 缺少文档编号 project_code")
            continue
        if set(row) - adapter.claims:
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
            stages[code] = adapter.stage(idx)
            caches[code] = {}
        item = adapter.record(idx, stages[code], row, caches[code])
        if item is None:
            problems["quote"].append(f"e{i} Asset_ID、完整逐字引文、数值、单位或表头绑定未通过")
        else:
            records.append(item)
    if len(set(hashes.values())) < minimum_sources:
        problems["version"].append("至少需要两份不同版本的原件" if minimum_sources == 2 else "缺少原件")
    if finding.get("project_code") is not None and finding["project_code"] not in list(docs):
        problems["version"].append("主文档编号未出现在证据中")
    if not rows or len(records) != len(rows):
        problems["quote"].append("存在未经原件核实的证据")
        for name in ("scope", "calculation", "standard"):
            problems[name].append("证据不完整，不能核验")
        standard = {}
    else:
        documents = list(docs.values())
        problems["scope"].extend(adapter.scope_problems(scope, rows, records, documents))
        calculation, issues = adapter.verify_math(finding, records)
        problems["calculation"].extend(issues)
        standard, issues = adapter.review(finding, documents, records)
        problems["standard"].extend(issues)
    limits = adapter.limits(scope, records)
    checks = {k: not errors for k, errors in problems.items()}
    return {"passed": all(checks.values()), "checks": checks,
            "errors": [f"{k}: {message}" for k, errors in problems.items() for message in errors],
            "verified_scope": scope if checks["scope"] and checks["version"] else None,
            "verified_evidence": [{k: v for k, v in row.items() if k != "context"} for row in records],
            "standard": standard, "limitations": limits, "domain_id": domain.id,
            "domain_version": domain.version, "calculation": calculation}
