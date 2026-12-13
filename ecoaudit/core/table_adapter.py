"""Declarative four-column evidence. The caller cannot supply executable rules."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
import re

from .declarative_dsl import evaluate_rule

_METADATA = {"项目编号": "project", "统计期间": "period", "文档编号": "document",
             "阶段": "stage", "条款编号": "clause", "条款正文": "text"}


def metadata(idx):
    result = {}
    for asset in idx.assets:
        if asset.kind != "TXT":
            continue
        m = re.fullmatch(r"([^：:]+)[：:](.+)", asset.text.strip())
        if m and m[1] in _METADATA:
            key = _METADATA[m[1]]
            if key in result:
                return {}
            result[key] = m[2].strip()
            result[key + "_id"] = asset.asset_id
    if result.get("document") != idx.project_code or not all(result.get(k) for k in ("stage", "project", "period")):
        return {}
    return result


def cells(domain, idx):
    """Reconstruct the entire header and row. Refuse ambiguous duplicates."""
    meta = metadata(idx)
    if not meta:
        return
    tables = defaultdict(lambda: defaultdict(dict))
    for a in idx.assets:
        if a.kind == "CELL":
            cols = tables[a.page, a.table][a.row]
            cols[a.col] = None if a.col in cols else a
    fields = domain.schema["fields"]
    for rows in tables.values():
        header = rows.get(1, {})
        if [a.text if a else "" for _, a in sorted(header.items())] != ["对象编码", "指标", "数值", "单位"]:
            continue
        for n, cols in rows.items():
            if n == 1 or set(cols) != {1, 2, 3, 4} or not all(cols.values()):
                continue
            subject, label, value, unit = (cols[k].text.strip() for k in range(1, 5))
            if not subject or not re.fullmatch(r"-?[0-9]{1,15}(?:\.[0-9]{1,10})?", value):
                continue
            keys = [k for k, spec in fields.items() if spec == dict(label=label, unit=unit, stage=meta["stage"])]
            if len(keys) != 1:
                continue
            anchors = [a.asset_id for a in (*header.values(), *cols.values())]
            anchors += [meta[k+"_id"] for k in ("project", "period", "document", "stage")]
            yield dict(field=keys[0], subject=subject, scope="subject", value=float(Decimal(value)),
                       quote=value, unit=unit, project_code=idx.project_code, sha256=idx.source_sha256,
                       asset_id=cols[3].asset_id, context_ids=anchors, stage=meta["stage"], page=cols[3].page,
                       project=meta["project"], period=meta["period"], role="原件列示")


class TableAdapter:
    fields = {"project_code", "evidence", "rule_id", "comparison_scope", "calculation", "standard_reference"}
    claims = {"project_code", "asset_id", "quote", "field", "unit", "value", "sha256", "subject", "version"}

    def __init__(self, domain):
        self.domain = domain

    @staticmethod
    def stage(idx):
        return metadata(idx).get("stage")

    def record(self, idx, stage, row, cache):
        if "facts" not in cache:
            cache["facts"] = list(cells(self.domain, idx))
        matches = [r for r in cache["facts"] if r["field"] == row.get("field")
                   and r["subject"] == row.get("subject")]
        if (len(matches) != 1 or type(row.get("value")) not in (float, int)
                or any(matches[0][k] != row.get(k) for k in self.claims - {"version"})
                or Decimal(str(row["value"])) != Decimal(matches[0]["quote"])):
            return None
        return matches[0]

    @staticmethod
    def scope_problems(scope, rows, records, documents):
        if scope != "subject" or len({(r["subject"], r["period"], r["project"]) for r in records}) != 1:
            return ["对象、项目或期间不一致"]
        if len({r["field"] for r in records}) != len(records):
            return ["指标在核算范围内重复"]
        return []

    def verify_math(self, finding, records):
        rule = self.domain.rules.get(str(finding.get("rule_id")))
        lookup = {r["field"]: r for r in records}
        if not rule or set(rule["bindings"].values()) != set(lookup):
            return {}, ["证据未与领域规则一一绑定"]
        result = evaluate_rule(rule, {key: lookup[field] for key, field in rule["bindings"].items()})
        if result["status"] == "unknown":
            return result, ["规则无法求值"]
        expected = {key: result.get(key) for key in ("status", "lhs", "rhs")}
        declared = finding.get("calculation")
        if declared != expected or any(type(v) is bool for v in declared.values()):
            return result, ["声明的状态或结果与按原件重算的结果不同"]
        return result, []

    def review(self, finding, documents, records):
        rule = self.domain.rules.get(str(finding.get("rule_id")), {})
        clause = rule.get("clause")
        if not clause or clause["code"] != finding.get("standard_reference"):
            return {}, ["条款与规则不匹配"]
        sources = [metadata(doc) for doc in documents]
        valid = [s for s in sources if s.get("stage") == clause["stage"] and s.get("clause") == clause["code"]
                 and s.get("text") == clause["text"]]
        if len(valid) != 1:
            return {}, ["缺少本批次适用的唯一原件条款"]
        return dict(reference=clause["code"], source=valid[0]["document"],
                    context_ids=[valid[0]["clause_id"], valid[0]["text_id"]], legal_determination=None), []

    @staticmethod
    def limits(scope, records):
        return ["仅核对原件约定的对象、范围和算术。冲突结果通过溯源检查仍须复核。"]
