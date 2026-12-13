"""Atomic JSON-facing operations and a deterministic three-document migration runner."""
from __future__ import annotations

import json

from .domain_registry import load_domain, digest
from .table_adapter import cells, TableAdapter
from .declarative_dsl import compile_rule, evaluate_rule
from ecoaudit.parser.loader import index_any
from ecoaudit.reason.ledger import Ledger


def evaluate(domain_id, rule_id, facts):
    domain = load_domain(domain_id)
    result = evaluate_rule(domain.rules[rule_id], facts)
    return dict(domain_id=domain_id, domain_version=domain.version, rule_id=rule_id, **result)


def bind_subject(domain, rule_id, subject, indices):
    """No target label, expected value or proposed result enters extraction."""
    rule = domain.rules[rule_id]
    facts = [fact for idx in indices.values() for fact in cells(domain, idx)
             if fact["subject"] == subject and fact["field"] in rule["bindings"].values()]
    if len({(r["project"], r["period"]) for r in facts}) != 1:
        raise ValueError("缺少唯一项目和统计期间")
    if len(facts) != len(set(rule["bindings"].values())) or {r["field"] for r in facts} != set(rule["bindings"].values()):
        raise ValueError("对象指标缺失或重复")
    ledger = Ledger(domain.id)
    fields = {}
    for r in facts:
        address = {k: r[k] for k in ("project", "subject", "period", "stage", "field", "unit", "project_code", "sha256")}
        vid = "v_" + digest(address)[:24]
        ledger.var(vid, domain.schema["fields"][r["field"]]["label"], r["unit"])
        ledger.vars[vid].address = address
        fields[r["field"]] = vid
        ledger.observe(vid, r["value"], r["asset_id"], r["page"], "param_table", r["quote"])
    if not compile_rule(ledger, rule, {k: fields[f] for k, f in rule["bindings"].items()}, cid=rule_id):
        raise ValueError("约束编译失败")
    result = ledger.checks()[0]
    finding = dict(domain_id=domain.id, rule_id=rule_id, comparison_scope="subject",
                   calculation={k: result.get(k) for k in ("status", "lhs", "rhs")},
                   standard_reference=rule["clause"]["code"],
                   evidence=[{k: r[k] for k in TableAdapter.claims - {"version"}} for r in facts])
    return ledger, finding


def demo_documents(domain_id):
    domain = load_domain(domain_id)
    plan = json.loads((domain.path / "demo.json").read_text(encoding="utf8"))
    docs = {code: (domain.path / filename).resolve() for code, filename in plan["documents"].items()}
    if not all(p.parent == domain.path for p in docs.values()):
        raise ValueError("样例文件必须属于本领域")
    indices = {code: index_any(path, code)[0] for code, path in docs.items()}
    return domain, plan, docs, indices


def review_page(report, project, *, offset=0, limit=1):
    """Read a bounded result page from a server-validated audit, without accepting paths."""
    from domains.real_documents import review_page as page
    return page(report,project,offset=offset,limit=limit)


def run_demo(domain_id):
    from ecoaudit.evidence_gate import check_cross_document
    domain, plan, docs, indices = demo_documents(domain_id)
    output = []
    for sample in plan["examples"]:
        rid, subject = sample["rule_id"], sample["subject"]
        ledger, finding = bind_subject(domain, rid, subject, indices)
        result = check_cross_document(finding, indices, docs)
        output.append(dict(rule_id=rid, subject=subject, evidence=finding["evidence"],
                           passed=result["passed"], checks=result["checks"], errors=result["errors"],
                           status=ledger.checks()[0]["status"], calculation=result["calculation"],
                           expected=sample["expected"], domain_version=domain.version))
    return output
