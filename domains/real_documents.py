"""Trusted, local replay of public documents. Raw quotes stay inside the verifier."""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal
from functools import lru_cache
import re

from ecoaudit.core.domain_registry import digest, load_domain
from ecoaudit.core.declarative_dsl import evaluate_rule, required_fields
from ecoaudit.core.table_adapter import TableAdapter
from ecoaudit.evidence_gate import _check_bound


def compact(text):
    return re.sub(r"\s+", "", text)


def unique(items, label):
    values = list(items)
    if len(values) != 1:
        raise ValueError(f"{label} 锚点数为 {len(values)}，不能唯一定位")
    return values[0]


def line(idx, pattern, *, page=None, kind="TXT"):
    return unique((a for a in idx.assets if a.kind == kind and (page is None or a.page == page)
                   and re.search(pattern, compact(a.text))), idx.project_code + " " + pattern)


def field(asset, pattern):
    match = re.search(pattern, compact(asset.text))
    if not match:
        raise ValueError(f"{asset.asset_id} 缺少指定字段")
    return match[1]


NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?"


def number(text):
    if not re.fullmatch(NUM, text):
        raise ValueError("金额或数量格式无法确认")
    return float(Decimal(text.replace(",", "")))


def tables(idx):
    result = {}
    for a in idx.assets:
        if a.kind != "CELL":
            continue
        cols = result.setdefault(a.table, {}).setdefault(a.row, {})
        if a.col in cols:
            raise ValueError("单元格位置重复")
        cols[a.col] = a
    return result


@dataclass(frozen=True)
class Source:
    index: object
    stage: str
    # Per-document identity, including the time period or package where applicable.
    scope: tuple
    # Original heading / applicability terms, including cross-page headers.
    basis: tuple

    def fact(self, asset, value, unit, *context, subject="total"):
        if not self.scope or not all(self.scope) or not self.basis:
            raise ValueError("原件缺少范围或表头依据")
        idx = self.index
        if any(idx.get(a.asset_id) is not a for a in (asset, *self.basis, *context)):
            raise ValueError("禁止引用另一原件的上下文")
        return dict(asset_id=asset.asset_id, project_code=idx.project_code, stage=self.stage,
                    page=asset.page, quote=asset.text, sha256=idx.source_sha256, subject=subject,
                    identity=self.scope, value=value, unit=unit,
                    context={a.asset_id: a.text for a in context},
                    basis={a.asset_id: a.text for a in self.basis})


@dataclass(frozen=True)
class Probe:
    rule: dict
    facts: dict
    cross_document: bool


def probe(rule_id, label, lhs, rhs, facts, *, cross=False, op="eq", atol=0, when=None):
    """Only repository readers construct these rules, never incoming JSON or PDF text."""
    rule = dict(id=rule_id, label=label, lhs=lhs, rhs=rhs, op=op, atol=atol,
                type=("CONDITION_EXCLUSION" if when else "SUM_BALANCE" if op == "eq"
                      else "RATIO_CAPACITY_BOUND"), when=when or {})
    if set(required_fields(rule)) != set(facts):
        raise ValueError(f"{rule_id} 规则与事实绑定不符")
    rule["bindings"] = {k: k for k in facts}
    return Probe(rule, {k: dict(v, field=k) for k, v in facts.items()}, cross)


@lru_cache(maxsize=2)
def _domain(domain_id):
    return load_domain(domain_id)


def _bound_domain(domain_id, check):
    domain = _domain(domain_id)
    version = digest([domain.version, check.rule, check.cross_document])
    return replace(domain, rules={check.rule["id"]: check.rule}, version=version)


class OriginalAdapter(TableAdapter):
    """Match claims against fresh trusted extractions, then replay the public DSL."""
    def __init__(self, domain, check):
        super().__init__(domain)
        self.check = check

    def stage(self, idx):
        stages = {v["stage"] for v in self.check.facts.values() if v["project_code"] == idx.project_code}
        return next(iter(stages)) if len(stages) == 1 else None

    def record(self, idx, stage, row, cache):
        if not isinstance(row.get("field"), str):
            return None
        fact = self.check.facts.get(row["field"])
        if not fact or fact["stage"] != stage or type(fact["value"]) is not type(row.get("value")):
            return None
        if any(fact[key] != row.get(key) for key in self.claims - {"version"}):
            return None
        anchors = {fact["asset_id"]: fact["quote"], **fact["context"]}
        if any(not text or not idx.get(k) or idx.get(k).text != text for k, text in anchors.items()):
            return None
        return fact

    def scope_problems(self, scope, rows, records, documents):
        if scope != "subject" or len({(r["identity"], r["subject"]) for r in records}) != 1:
            return ["跨原件主体、统计口径或科目不一致"]
        if len({r["field"] for r in records}) != len(records):
            return ["计算项重复引用"]
        if len(documents) != (2 if self.check.cross_document else 1):
            return ["原件数量与单档或跨档规则不一致"]
        return []

    def review(self, finding, documents, records):
        if finding.get("standard_reference") != self.check.rule["id"]:
            return {}, ["适用依据与核查规则不符"]
        sources = {d.project_code: d for d in documents}
        anchors = {}
        for r in records:
            idx = sources[r["project_code"]]
            if not r["basis"] or any(not text or not idx.get(k) or idx.get(k).text != text
                                     for k, text in r["basis"].items()):
                return {}, ["缺少适用表头或合同、声明原文"]
            anchors.update(r["basis"])
        return dict(reference=self.check.rule["id"], context_ids=sorted(anchors),
                    legal_determination=None), []


def claim(check):
    result = evaluate_rule(check.rule, check.facts)
    rows = [{k: fact[k] for k in OriginalAdapter.claims - {"version"}}
            for fact in check.facts.values()]
    return dict(rule_id=check.rule["id"], comparison_scope="subject", evidence=rows,
                standard_reference=check.rule["id"],
                calculation={k: result[k] for k in ("status", "lhs", "rhs")})


def verify(domain_id, check, indices, paths, finding=None):
    domain = _bound_domain(domain_id, check)
    return _check_bound(claim(check) if finding is None else finding, indices, paths, domain,
                        OriginalAdapter(domain, check), minimum_sources=2 if check.cross_document else 1)


def audit(domain_id, checks, indices, paths):
    """The distributed report contains no OCR text, file names, identities or signatures."""
    rows = []
    for check in checks:
        proof = verify(domain_id, check, indices, paths)
        row = {k: proof[k] for k in ("passed", "checks", "calculation", "domain_version", "errors")}
        row.update(rule=check.rule["id"], label=check.rule["label"], cross_document=check.cross_document,
                   subject=next(iter(check.facts.values()))["subject"],
                   evidence={k: {name: f[name] for name in ("asset_id", "value", "unit")
                                 if name != "value" or type(f[name]) in (float, int)}
                             for k, f in check.facts.items()},
                   basis=proof["standard"].get("context_ids", []))
        rows.append(row)
    if not rows:
        raise ValueError("未发现可重放的核查项")
    return rows



def review_page(report: dict, project: str, *, offset: int = 0, limit: int = 1) -> dict:
    """Page a trusted, already validated report. No file reads or client-supplied paths."""
    if not isinstance(report, dict) or not isinstance(report.get("projects"), dict):
        raise ValueError("请传入已完成实档核验的报告对象")
    if not isinstance(project, str) or project not in ("M1", "M2", "M3_quote", "M3_contract", "G1"):
        raise ValueError("未注册的实档项目")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("offset 须为非负整数，limit 应在 1 至 10 之间")
    data = report["projects"].get(project)
    if not isinstance(data, dict) or not isinstance(data.get("checks"), list):
        raise ValueError("报告中缺少该项目")
    entries = data["checks"]
    keys = ("rule", "label", "subject", "domain_version", "cross_document", "passed", "checks",
            "calculation", "evidence", "basis", "errors")
    rows = [{k: item[k] for k in keys} for item in entries[offset:offset+limit]]
    return dict(project=project, domain=data["domain"], total=len(entries), offset=offset,
                next_offset=offset+limit if offset+limit < len(entries) else None,
                rows=rows, limitations=data.get("limitations", []))
