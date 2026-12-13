from copy import deepcopy
import json

import pytest

from ecoaudit.core.operations import bind_subject, demo_documents, run_demo
from ecoaudit.core.domain_registry import load_domain
from ecoaudit.tracer import check_finding

DOMAINS = ("mfg_bom_audit", "gov_budget_audit")


@pytest.mark.parametrize("domain_id", DOMAINS)
def test_three_files_through_the_actual_tracer(domain_id):
    rows = run_demo(domain_id)
    assert all(r["passed"] and all(r["checks"].values()) and r["status"] == r["expected"] for r in rows)
    assert {"consistent", "conflict"} <= {r["status"] for r in rows}
    assert len({e["project_code"] for r in rows for e in r["evidence"]}) == 3
    json.dumps(rows, allow_nan=False)


@pytest.mark.parametrize("domain_id", DOMAINS)
def test_independent_version_quote_object_calculation_and_contract_verification(domain_id):
    domain, plan, paths, indices = demo_documents(domain_id)
    sample = plan["examples"][0]
    _, f = bind_subject(domain, sample["rule_id"], sample["subject"], indices)
    def gate(finding):
        return check_finding(finding, indices=indices, originals=paths)
    assert gate(f)["passed"]
    for check, change in (("version", {"sha256": "0"*64}), ("quote", {"quote": "9"}),
                          ("quote", {"unit": "不匹配"}), ("quote", {"value": True})):
        fake = deepcopy(f)
        fake["evidence"][0].update(change)
        assert not gate(fake)["checks"][check]
    other = plan["examples"][1]
    _, alternate = bind_subject(domain, other["rule_id"], other["subject"], indices)
    mixed = deepcopy(f)
    mixed["evidence"][0] = alternate["evidence"][0]
    result = gate(mixed)
    assert result["checks"]["quote"] and not result["checks"]["scope"]
    assert not gate(dict(f, calculation="0+1=9"))["checks"]["calculation"]
    assert not gate(dict(f, standard_reference="编造"))["checks"]["standard"]
    assert not gate(dict(f, domain_id="../eco_eia"))["passed"]


def test_same_generic_adapter_handles_both_new_domains():
    a, b = (load_domain(k) for k in DOMAINS)
    assert type(a.adapter()) is type(b.adapter())
    assert len({a.version, b.version, load_domain().version}) == 3
    assert run_demo(a.id)[0]["calculation"]["lhs"] == 60
    assert run_demo(b.id)[0]["calculation"]["lhs"] == 150000
    assert run_demo(b.id)[-1]["status"] == "not_applicable"
