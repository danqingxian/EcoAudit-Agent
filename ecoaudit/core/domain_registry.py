"""The repository, never a request or a document, decides what can be loaded."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
from typing import Protocol

import yaml

ROOT = Path(__file__).resolve().parents[2] / "domains"


class DomainAdapter(Protocol):
    fields: set[str]
    claims: set[str]
    def stage(self, idx) -> str | None: ...
    def record(self, idx, stage, row, cache) -> dict | None: ...
    def scope_problems(self, scope, rows, records, documents) -> list[str]: ...
    def verify_math(self, finding, records) -> tuple[dict, list[str]]: ...
    def review(self, finding, documents, records) -> tuple[dict, list[str]]: ...
    def limits(self, scope, records) -> list[str]: ...


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


@dataclass(frozen=True)
class Domain:
    id: str
    schema: dict
    rules: dict
    version: str
    path: Path

    def adapter(self) -> DomainAdapter:
        if self.schema["adapter"] == "table":
            from .table_adapter import TableAdapter
            return TableAdapter(self)
        if self.schema["adapter"] == "environmental" and self.id == "eco_eia":
            from domains.eco_eia.adapter import Environmental
            return Environmental(self)
        raise ValueError("未注册的领域证据适配器")


def load_domain(domain_id="eco_eia") -> Domain:
    if not isinstance(domain_id, str) or not re.fullmatch("[a-z][a-z0-9_]{0,47}", domain_id):
        raise ValueError("领域编码无效")
    path = (ROOT / domain_id).resolve()
    if path.parent != ROOT.resolve() or not (path / "schema.yaml").is_file():
        raise ValueError("未注册的领域")
    schema, catalog = (yaml.safe_load((path / name).read_text(encoding="utf8"))
                       for name in ("schema.yaml", "constraints.yaml"))
    if schema["domain_id"] != domain_id or not schema.get("fields"):
        raise ValueError("领域配置不一致")
    rules = {}
    from .declarative_dsl import required_fields
    for rule in catalog["rules"]:
        if (rule["id"] in rules or not rule.get("bindings")
                or set(rule["bindings"]) != set(required_fields(rule))
                or not set(rule["bindings"].values()) <= schema["fields"].keys()):
            raise ValueError("规则重复或引用了未声明的指标")
        rules[rule["id"]] = rule
    return Domain(domain_id, schema, rules, digest([schema, catalog]), path)


def describe_domain(domain_id: str) -> dict:
    domain = load_domain(domain_id)
    return dict(domain_id=domain.id, version=domain.version, fields=domain.schema["fields"],
                rules=[{k: r[k] for k in ("id", "type", "label", "bindings")} for r in domain.rules.values()])
