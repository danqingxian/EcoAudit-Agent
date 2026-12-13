"""Offline invariants only. Never call the platform or add synthetic study rows here."""
import copy
import re

import pytest

from scripts.natural_revision import revised
from scripts.nexent_natural_spec import BUDGET, COMMON, QUESTIONS, policy, skills
from scripts.nexent_team_spec import CHIEF, TEAM
from scripts.run_natural import read, save, schedule
from scripts.score_natural import CHECKS, gate, invalid, measure, summary, terminal


def test_natural_questions_are_business_only():
    assert len(QUESTIONS) == 9 and len(COMMON) == 6
    for text in QUESTIONS.values():
        assert not re.search(r"[a-zA-Z_]|工具|智能体|委托|偏移|步骤|终审|先查|再查|[①-⑨]", text)
        assert not re.search(r"\d{3}", text.replace("2025", ""))


@pytest.mark.parametrize("rerun", [False, True])
def test_equal_questions_and_tools(rerun):
    frozen = copy.deepcopy(TEAM)
    arm = schedule(rerun)
    assert arm == schedule(rerun) and len(set(arm)) == len(arm) == (18 if rerun else 24)
    assert {q for q, name in arm if name == "legacy"} == (set() if rerun else set(COMMON))
    for name in ("team", "flat"):
        assert {q for q, a in arm if a == name} == QUESTIONS.keys()
    roles, flat = revised() if rerun else policy()
    assert len(roles) == 5 and "v2_locate" in roles[CHIEF]["tools"]
    assert {t for spec in roles.values() for t in spec["tools"]} == set(flat["tools"])
    assert len(flat["tools"]) == 36 and "knowledge_base_search" in flat["tools"]
    assert {s for spec in roles.values() for s in spec["skills"]} == set(flat["skills"]) == set(skills())
    assert TEAM == frozen
    for role in [flat, *roles.values()]:
        assert not re.search(r"AEIA|GEIA|HN266|offset\s*=\s*\d+|4332|2700|664580", role["prompt"])


def test_results_create_only(tmp_path):
    path = tmp_path / "run.json"
    save(path, {"first": True})
    with pytest.raises(FileExistsError):
        save(path, {"first": False})
    assert read(path) == {"first": True}


def tool(name, **data):
    return dict(name=name, data=data, args={}, success=True, sha256="x")


def certificate():
    return dict(checks=dict.fromkeys(CHECKS, True), passed=True)


def test_matching_gate_required():
    call = tool("v2_verify_review", **certificate(), project="G1", rule="G-EXECUTION",
                cross_document=True, subject="total")
    assert gate("budget", [call])
    assert not gate("purchase", [call])
    assert gate("standard", [call]) is None
    call["data"]["subject"] = "206"
    assert not gate("budget", [call])
    call["data"]["subject"] = "total"
    call["data"]["checks"]["version"] = False
    assert not gate("budget", [call])


def test_fill_has_to_bind_both_verified_sources():
    call = tool("verify_finding", **certificate())
    evidence = [dict(project_code="AEIA", asset_id="AEIA_P034_TXT_L015")]
    call["args"] = dict(finding=dict(evidence=evidence))
    assert not gate("fill", [call])
    evidence.append(dict(project_code="ASPEC", asset_id="ASPEC_P059_TXT_L011"))
    assert gate("fill", [call])
    call["success"] = False
    assert not gate("fill", [call])


def test_infeasible_is_valid_but_not_the_wrong_scenario():
    call = tool("v2_sandbox", case="huainan", status="infeasible", gate=certificate())
    assert not invalid(call) and gate("balance", [call])
    assert not gate("repair", [call])
    assert not invalid(tool("v2_locate", status="matched", matches=[]))
    assert invalid(tool("v2_locate", status="not_found"))


def test_subagents_usage_mistakes_and_missing_metering():
    run = dict(case="outlets", status="completed", seconds=1.5,
               events=[dict(type="final_answer", text="first"), dict(type="final_answer", text="last"),
                       dict(type="final_answer", invocation="child", text="not a final answer"),
                       dict(type="tool", name="read_skill_md"), dict(type="subagent_start")],
               tools=[tool("v2_search", items=[]), tool("v2_checks"), tool("v2_checks")],
               ledger=[dict(input=5, output=1), dict(input=7, output=2)])
    grade = dict(business=True, wrong=[1], reason="test")
    assert terminal(run) == "last"
    first = measure(run, grade)
    assert first["business"] and not first["success"]  # No terminal certificate
    assert first["bad"] == first["wrong"] == first["invalid"] == first["duplicate"] == 1
    assert first["delegations"] == 1 and first["calls"] == 4
    run["ledger"][1]["input"] = None
    other = measure(run, grade)
    assert other["input"] is other["output"] is None
    report = summary([first, other])
    assert report["input_n"] == report["output_n"] == 1 and report["mean_tokens"] == 15
    assert report["known_tokens"] == 21 and report["tokens_per_task_floor"] == 10.5
    assert report["bad_pct"] == 25 and report["usage_missing"] == 1
    with pytest.raises(ValueError):
        measure(run, dict(grade, wrong=[5]))
    run["ledger"] *= BUDGET["model_calls"]
    with pytest.raises(ValueError):
        measure(run, grade)

@pytest.mark.parametrize("phase", ["", "revision-"])
def test_published_aggregates_reconcile_to_redacted_runs(phase):
    from scripts.nexent_natural_spec import ROOT
    from scripts.score_natural import summary
    stem = ROOT / "docs" / ("day11-12-" + phase)
    report = read(stem.with_name(stem.name + "metrics.json"))
    labels = read(stem.with_name(stem.name + "judgments.json"))
    assert set(report["records"]) == set(labels) == {f"{q}-{arm}" for q, arm in schedule(bool(phase))}
    assert len({row["sha256"] for row in labels.values()}) == len(labels)
    for name, record in report["records"].items():
        label = labels[name]
        assert re.fullmatch("[a-f0-9]{64}", label["sha256"])
        assert record["business"] == label["business"]
        assert record["success"] == (label["business"] and record["gate"] is not False)
        assert record["bad"] == len(set(label["wrong"]) | set(record["invalid_calls"]))
    for group, metrics in report["aggregates"].items():
        subset, arm = group.split("-")
        runs = [report["records"][f"{case}-{arm}"] for case in (COMMON if subset == "common" else QUESTIONS)]
        assert summary(runs) == metrics
