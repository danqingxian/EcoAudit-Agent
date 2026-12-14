from copy import deepcopy

import pytest

from ecoaudit.park_review import assessment, history, issue_id, queue, track
from ecoaudit.studio.review_request import presentation
from scripts.phase2_nexent import evidence


def record(project="厂甲", **attrs):
    row = dict(
        id="F7",
        category="standards",
        text="核对同日胶料",
        screen="basis_conflict",
        evidence=[dict(code="doc", ids=["raw"], page=3)],
    )
    row.update(attrs)
    return dict(
        company=project, project=project + "生产线", codes=["doc"], audit=dict(key=project, findings=[row])
    )


def proof(key, idx):
    return dict(
        id=idx,
        status="原文已核",
        text="核对同日胶料",
        checks=dict(version=True, quote=True, scope=True, calculation=True, standard=None),
    )


def test_park_issue_order_is_not_company_score():
    projects = [
        record("甲", screen="version"),
        record("乙", screen="annual", annual=dict(year=2025, point="DA001", value="11", limit="10")),
        record("丙"),
        record("丁", kind="capacity", status="conflict", screen=""),
        record("戊", screen="unit_scope"),
        record(""),
    ]
    data = queue(projects, proof)
    assert [r["key"] for r in data["items"][:3]] == list("乙丁丙")
    assert {r["key"] for r in data["items"][3:]} == {"戊", "甲"}
    assert data["companies"] == 5 and data["unassigned"] == 1
    assert data["items"][3]["level"] == data["items"][4]["level"] == "暂无可排序事项"
    assert data["items"][0]["pages"] == [dict(code="doc", page=3)]
    assert "2025" in data["items"][0]["action"]


@pytest.mark.parametrize("field", ["version", "quote", "scope", "calculation", "standard"])
def test_scope_and_proof_failure_does_not_publish(field):
    def invalid(*args):
        r = proof(*args)
        r["checks"][field] = False
        return r

    with pytest.raises(ValueError):
        queue([record()], invalid)


def test_prediction_not_prioritized_as_observed_and_no_false_positive_for_baseline():
    r = record(screen="concentration", comparison=dict(over=True, period_kind="环评预测折算浓度"))["audit"][
        "findings"
    ][0]
    assert assessment(r)[0] == 1
    r["comparison"]["period_kind"] = "验收表列折算浓度"
    assert assessment(r)[0] == 0
    r["comparison"]["over"] = False
    assert assessment(r) is None
    r["comparison"]["over"] = True
    r["evidence"] = []
    assert assessment(r) is None


def test_stable_issue_survives_new_number_not_unrelated_split_or_disappearance():
    old = record()
    current = deepcopy(old)
    current["codes"].append("new")
    row = current["audit"]["findings"][0]
    row["id"] = "F1"
    change = track([old], current, [row])[0]
    assert change["issue"] == issue_id(row) and change["state"] == "仍保留"
    row["text"] = "修订"
    assert track([old], current, [row])[0]["state"] == "依据或意见变化"
    assert "不能自动销项" in track([old], current, [])[0]["state"]
    old["codes"].append("unrelated")
    assert not track([old], current, [])


def test_timeline_has_four_stages_and_does_not_invent_receipt():
    p = record()
    d = dict(stage="procurement", kind="采购合同", year=2025, phase="一期", code="doc")
    t = history(p, [d])
    assert t["timeline"]["采购"][0]["kind"] == "采购合同"
    assert t["timeline"]["验收与运行"] == [] and t["timeline"]["许可"] == [] and t["timeline"]["环评"] == []
    assert "不代表" in t["boundary"]
    with pytest.raises(ValueError):
        history(p, [d], offset=-1)


def test_team_releases_only_linked_priority_and_validates_studio():
    project = record()
    state = dict(projects=[project], revision=2)
    result = queue([project], proof)
    trace = dict(
        status="completed",
        events=[],
        tools=[
            dict(name="review_priorities", args={}, success=True, data=result),
            dict(
                name="review_verify",
                args=dict(project="厂甲", finding="F7"),
                success=True,
                data=proof("厂甲", "F7"),
            ),
        ],
    )
    parsed = evidence(trace)
    assert parsed["checks"]["source_verified"] == 1
    assert len(presentation(state, parsed)["park_items"]) == 1
    tamper = deepcopy(parsed)
    tamper["park_items"][0]["action"] = "误导建议"
    with pytest.raises(ValueError):
        presentation(state, tamper)
    trace["tools"][1]["args"]["project"] = "另一个项目"
    assert evidence(trace)["checks"]["release_blocked"]
    trace["tools"][1]["args"]["project"] = "厂甲"
    trace["tools"][1]["data"]["text"] = "错行"
    assert evidence(trace)["checks"]["release_blocked"]


def test_pages_stable_and_key_ownership():
    many = [record(str(i)) for i in range(12)]
    assert queue(many, proof)["next_offset"] == 5
    assert queue(many, proof, offset=10)["next_offset"] is None
    with pytest.raises(ValueError):
        queue(many, proof, -1)
