"""The assistant cannot substitute a different local checklist or a stale approval version."""

import pytest

from ecoaudit.studio.review_request import presentation, replay_sections
from ecoaudit.park_review import assessment
from scripts.phase2_nexent import evidence
from mcp_servers import review_mcp


def test_sections_are_replayed_only_with_original_arguments(monkeypatch):
    data = {"version": "KB1", "can_approve": False, "items": [{"status": "excluded"}]}

    def read(self, keyword):
        assert keyword == "换炭"
        return data

    monkeypatch.setattr(review_mcp.ReviewTools, "review_backscan", read)
    event = dict(name="review_backscan", success=True, args=dict(keyword="换炭"), data={"result": data})
    trace = dict(status="completed", tools=[event, event], events=[dict(type="final_answer", text="已查阅")])
    result = evidence(trace)
    panels = replay_sections("test", result)
    assert panels == [dict(name="review_backscan", data=data)]
    data["version"] = "KB2"
    with pytest.raises(ValueError):
        replay_sections("test", result)
    result["readbacks"][0]["name"] = "review_verify"
    with pytest.raises(ValueError):
        replay_sections("test", result)


def test_blocked_finding_cannot_disclose_candidate_panels():
    trace = dict(
        status="completed",
        events=[],
        tools=[
            dict(name="review_learning", args={"project": "P"}, success=True, data={"total": 1}),
            dict(name="review_verify", args={"project": "P", "finding": "X"}, success=False),
        ],
    )
    assert evidence(trace)["readbacks"] == []


@pytest.mark.parametrize("draft", ["这是同一套设备。", "现场已达标。", "企业尚未交齐材料。"])
def test_drafts_with_unverified_assumptions_hidden(draft):
    view = presentation(dict(projects=[], revision=1), dict(answer=draft, verified_items=[], tools=[]))
    assert view["draft_warning"]


def test_basis_crossing_table_threshold_is_urgent_but_not_a_verdict():
    row = dict(
        screen="basis_conflict", basis_replay=dict(reported_over=False, trial_over=True), evidence=[{}]
    )
    assert assessment(row)[0] == 0
    row["basis_replay"]["trial_over"] = False
    assert assessment(row)[0] == 2


def test_first_check_does_not_make_a_consistent_calculation_an_alert():
    from ecoaudit.park_review import first_check

    ok = dict(
        category="graph",
        id="F3",
        kind="fresh",
        status="consistent",
        text="单次装填乘更换次数相符",
        evidence=[{"page": 3}],
    )
    materials = {"audit": {"findings": [ok]}, "action": "按实际装填记录查证"}
    result = first_check(materials)
    assert "不能据此排除" in result["focus"]
    assert result["findings"][0]["id"] == "F3" and result["next_step"] == materials["action"]
    materials["audit"]["findings"].append(dict(ok, kind="capacity", id="F4", status="conflict"))
    assert first_check(materials)["findings"][0]["id"] == "F4"
    assert first_check({"audit": {"findings": []}})["findings"] == []


def test_v5_keeps_prior_releases_and_preview_boundary():
    from scripts import phase2_nexent_spec as spec

    v4 = spec.bounded_prompts()
    v5 = spec.review_prompts()
    assert v4 == spec.bounded_prompts() and set(v4) == set(v5) == set(spec.TEAM)
    assert "绝不调用review_verify" in v5[spec.CHIEF]
    assert "review_checklist" in v5["eco_review_indexer"]
    for role in (spec.CHIEF, "eco_review_indexer", "eco_review_revision"):
        assert spec.TEAM[role]["skills"][0] in v5[role]


def test_air_question_cannot_be_answered_by_unrelated_verified_charcoal_ledger():
    trace = dict(
        status="completed",
        question="厂里排放浓度算对了吗？",
        events=[dict(type="final_answer", text="全年用炭量相符")],
        tools=[
            dict(
                name="review_graph",
                success=True,
                args={"project": "P"},
                data=dict(key="P", findings=[dict(id="F1")]),
            ),
            dict(
                name="review_verify",
                success=True,
                args={"project": "P", "finding": "F1"},
                data=dict(
                    id="F1",
                    status="已核",
                    text="用炭量",
                    checks=dict(version=True, quote=True, scope=True, calculation=True, standard=None),
                ),
            ),
        ],
    )
    blocked = evidence(trace)
    assert blocked["checks"]["wrong_subject"] and not blocked["answer"] and not blocked["verified_items"]
    trace["question"] = "全年活性炭够吗？"
    assert evidence(trace)["answer"]
    from scripts.phase2_nexent_spec import CHIEF, scoped_prompts

    assert "废气折算表" in scoped_prompts()[CHIEF]


def test_transport_normalizes_only_one_exact_title_key_pair():
    from scripts.phase2_nexent_worker import bound_arguments, priority_postcheck

    record = {"project": "厂甲一期工程", "key": "Pa12345678901"}
    raw = dict(project="厂甲一期工程；项目key：Pa12345678901；核对记录", offset=0)
    envelope = {"projects": [record]}
    assert bound_arguments(raw, envelope) == dict(project=record["key"], offset=0)
    assert bound_arguments(raw, {"projects": []}) == raw
    for text in (
        "厂乙一期工程；项目key：Pa12345678901；核对",
        raw["project"] + " P0123456789aa",
        "厂甲一期工程",
    ):
        assert bound_arguments(dict(project=text), envelope) == dict(project=text)
    calls = [
        dict(
            name="review_priorities",
            success=True,
            data=dict(items=[dict(record, id="F3", verification="复查通过")]),
        )
    ]
    assert priority_postcheck(calls) == dict(project=record["key"], finding="F3")
    calls.append(dict(name="review_verify", success=False))
    assert priority_postcheck(calls) is None


def test_search_short_city_never_merges_two_project_keys(monkeypatch):
    projects = [
        dict(company=name, project="一期", audit=dict(key=key), codes=[])
        for name, key in [
            ("中山市甲乙有限公司", "P1"),
            ("中山甲乙有限公司", "P2"),
            ("佛山市甲乙有限公司", "P3"),
        ]
    ]
    state = dict(projects=projects, documents=[], revision=1)
    monkeypatch.setattr(review_mcp, "authorized", lambda _: (None, state))
    tools = review_mcp.ReviewTools("test")
    assert [r["key"] for r in tools.review_projects("中山甲乙")["projects"]] == ["P1", "P2"]
    assert [r["key"] for r in tools.review_projects("中山市甲乙")["projects"]] == ["P1"]
