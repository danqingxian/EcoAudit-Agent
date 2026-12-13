"""Exercise domain-neutral arithmetic independently of the adapters and the examples."""
import json

import pytest

from ecoaudit.core.declarative_dsl import compile_rule, evaluate_rule, required_fields
from ecoaudit.reason.ledger import Ledger


def _fact(value, unit="1"):
    return dict(value=value, unit=unit)


def _ledger(rule, facts):
    ledger = Ledger("DSL")
    aliases = {}
    for name in required_fields(rule):
        f = facts[name]
        key = ledger.var("field_" + name, name, f["unit"])
        aliases[name] = key
        ledger.observe(key, f["value"], name, 1, "text")
    assert compile_rule(ledger, rule, aliases, cid="test") == "test"
    return ledger


def test_capacity_and_quota_normalization():
    rule = dict(type="RATIO_CAPACITY_BOUND", lhs="m * n * s", op="ge", rhs="r")
    facts = dict(m=_fact(3.5, "t"), n=_fact(1, "次/年"), s=_fact(15, "%"), r=_fact(521, "kg/年"))
    result = evaluate_rule(rule, facts)
    assert result == dict(status="consistent", lhs=525, rhs=521, unit="kg/年")
    facts["s"] = _fact(150, "kg/t")
    assert evaluate_rule(rule, facts) == result
    facts["r"] = _fact(525.1, "kg/年")
    assert evaluate_rule(rule, facts)["status"] == "conflict"
    bom = dict(type="SUM_BALANCE", lhs="(a + b) * q", op="eq", rhs="total")
    rows = dict(a=_fact(0.1, "kg/件"), b=_fact(200, "g/件"), q=_fact(1000, "件"), total=_fact(0.3, "吨"))
    assert _ledger(bom, rows).checks()[0]["lhs"] == 300
    rows["q"] = _fact(1000, "台")
    assert evaluate_rule(bom, rows)["status"] == "unknown"


@pytest.mark.parametrize("direction,actual,expected", [
    ("decrease", 90, "conflict"), ("decrease", 90.1, "consistent"),
    ("both", 110, "conflict"), ("increase", 70, "consistent"),
])
def test_threshold_inclusive_in_replay_and_hs_tree(direction, actual, expected):
    rule = dict(type="CROSS_DOC_DRIFT", lhs="a", rhs="b", threshold=.1, direction=direction)
    facts = dict(a=_fact(actual, "kg"), b=_fact(.1, "t"))
    ledger = _ledger(rule, facts)
    assert ledger.checks()[0]["status"] == expected
    assert ledger.evaluate(frozenset())[0] == (expected == "consistent")
    for baseline in (0, -1):
        changed = dict(facts, b=_fact(baseline, "kg"))
        assert _ledger(rule, changed).checks()[0]["status"] == "unknown"


def test_conditions_do_not_become_violations_or_free_passes():
    rule = dict(type="CONDITION_EXCLUSION", lhs="out", op="le", rhs="budget",
                when={"signed": 1}, exclude={"exempt": 1})
    facts = dict(out=_fact(10200, "元"), budget=_fact(1, "万元"), signed=_fact(1))
    assert evaluate_rule(rule, facts)["status"] == "unknown"
    exempt = _ledger(rule, dict(facts, exempt=_fact(1)))
    assert exempt.checks()[0]["status"] == "not_applicable"
    assert exempt.evaluate(frozenset())[-1][0][1] is None
    result = _ledger(rule, dict(facts, exempt=_fact(0))).checks()[0]
    assert result["status"] == "conflict" and result["rhs"] == 10000
    facts["signed"] = _fact(0)
    assert evaluate_rule(rule, facts)["status"] == "not_applicable"


def test_snapshot_bindings_replay_and_missing_claims():
    rule = dict(id="sum", type="SUM_BALANCE", lhs="a + b", rhs="c")
    facts = dict(a=_fact(1), b=_fact(2), c=_fact(3))
    ledger = _ledger(rule, facts)
    rule["lhs"] = "b - a"
    spec = json.loads(json.dumps(ledger.constraints["test"].spec))
    assert spec["rule"]["lhs"] == "a + b"
    assert compile_rule(ledger, **spec, cid="again") == "again"
    assert ledger.evaluate(frozenset())[0]
    assert compile_rule(ledger, rule, {}, cid="incomplete") is None
    ledger.observe("field_a", 12, "a2", 2, "text")
    assert all(item["status"] == "unknown" for item in ledger.checks())
    assert not ledger.evaluate(frozenset())[0]


@pytest.mark.parametrize("lhs", ["a / b", "a ** b", "__import__('os')", "a[0]", "f(a)", "a.b", "a + True",
                                 "a//b", "a" + "+1"*70])
def test_invalid_expressions_never_pass(lhs):
    result = evaluate_rule(dict(type="SUM_BALANCE", lhs=lhs, rhs="a"), dict(a=_fact(7), b=_fact(0)))
    assert result["status"] == "unknown"
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("value", [float("inf"), float("nan"), True, "100", None])
def test_invalid_numeric_inputs(value):
    rule = dict(type="SUM_BALANCE", lhs="a", rhs="b")
    result = evaluate_rule(rule, dict(a=_fact(value), b=_fact(100)))
    assert result["status"] == "unknown"
    json.dumps(result, allow_nan=False)
