"""Routing invariants only. Synthetic rows are not empirical generalization results."""

from types import SimpleNamespace

import pytest

from ecoaudit.park_review import review_order, review_plan
from mcp_servers.review_mcp import _read_scope
from scripts import phase2_nexent as release, phase2_nexent_spec as spec


def row(n, *, kind="series_mean", unit="mg/m3", label="浓度", pages=(1,), status="consistent"):
    return dict(
        id=f"F{n}",
        text=label,
        evidence=[dict(code="X", unit=unit, page=p) for p in pages],
        category="graph",
        kind=kind,
        status=status,
        series_label=label,
        series_origin="rule",
    )


def plan(rows, question="", count=1):
    return review_plan({"audit": {"findings": rows}}, [{} for _ in range(count)], question)


def test_emphasis_on_discrepancies_and_independent_measured_series():
    rows = [
        row(1, label="风量", unit="m3/h"),
        row(2, label="折算浓度"),
        row(3),
        row(4, pages=(2,)),
        row(5, kind="series_sum", unit="kg", pages=(3, 4)),
        row(6, kind="series_rate", unit="kg/h", status="conflict"),
    ]
    result = plan(rows, "帮我看看资料有没有问题")
    assert [r["id"] for r in result["findings"]] == ["F6", "F3", "F5"]
    assert result["findings"][0]["focus"] == "待核疑点"
    assert result["findings"][2]["pages"] == [3, 4]
    assert "监测单位" in result["next_step"]
    primary, rest = review_order(rows)
    assert [r["id"] for r in primary[:3]] == ["F6", "F3", "F5"]
    assert [r["id"] for r in rest] == ["F4"]
    assert len(primary) + len(rest) == len(rows)


def test_order_is_independent_of_selection_arm():
    rows = [row(1), row(2, status="conflict"), row(3, kind="series_sum", unit="kg")]
    expected = plan(rows)
    rows[0]["series_origin"] = "model"
    rows[1]["series_origin"] = "knowledge"
    assert plan(rows) == expected
    assert [item["id"] for item in expected["findings"]] == ["F2", "F3"]


def test_scoped_waste_query_never_pads_answer_with_an_unrelated_conflict():
    result = plan([row(1, status="conflict")], "固废的产生量和处置量对得上吗？")
    assert result["findings"] == []
    assert result["reviewable_topics"] == 0


def test_no_evidence_means_more_work_not_an_invented_finding():
    result = plan([], count=3)
    assert result["findings"] == []
    assert any("工程核算" in t for t in result["follow_up"])
    assert any("原档" in t for t in result["follow_up"])


def test_standard_concern_triggers_specialist_without_making_a_compliance_judgment():
    r = dict(row(1), category="standards", screen="comparison", comparison=dict(over=True))
    plan_data = plan([r])
    assert any("标准专家" in t for t in plan_data["follow_up"])
    assert "超标" not in plan_data["findings"][0]["focus"]


def test_coverage_has_page_totals_and_does_not_disclose_trial_arm():
    structure = dict(
        native_pages=90,
        ocr_only_pages=9,
        pages_without_text=[12],
        table_pages=34,
        recovery=dict(unrecognized_pages=list(range(1, 9)), recovered_columns=2),
    )
    info = dict(available=11, unresolved=3, calls=3, experience="TRIAL")
    report = _read_scope(dict(code="D", structure=structure, relations=info), SimpleNamespace(n_pages=100))
    assert report["total_pages"] == 100 and report["pages_without_text"] == 1
    assert report["unresolved_table_pages"] == 8 and len(report["unresolved_examples"]) == 5
    assert report["unresolved_relations"] == 3
    assert "calls" not in report and "TRIAL" not in str(report)


def test_multisite_actual_calls_not_number_of_documents_determine_coverage():
    def call(name, project, result):
        return dict(name=name, args=dict(project=project), success=True, data=result)

    trace = dict(
        events=[],
        status="completed",
        tools=[
            call("review_projects", "", {"projects": [{"key": "P1"}, {"key": "P2"}]}),
            call("review_checklist", "P1", {"key": "P1"}),
            call("review_checklist", "P1", {"key": "P1"}),
            call("review_graph", "P1", {"key": "P1"}),
            call("review_history", "P2", {"key": "other"}),
        ],
    )
    checks = release.evidence(trace)["checks"]
    assert checks["scope_projects"] == 2
    assert checks["inventoried_projects"] == checks["further_reviewed_projects"] == 1
    assert checks["not_inventoried"] == ["P2"]


def test_reversible_routing_keeps_prior_contract_and_tool_set(tmp_path, monkeypatch):
    scope = release.approved(["a" * 64], 2)
    v6 = release.config(1, scope)
    v7 = release.config(1, scope, routing=7)
    assert set(v7["adaptive"]) == set(spec.TEAM)
    assert "三项" in v7["adaptive"][spec.CHIEF]
    assert "只委托一次" in v7["scoped"][spec.CHIEF]
    assert {k: v for k, v in v7.items() if k != "adaptive"} == v6
    v8 = release.config(1, scope, routing=8)
    assert set(v8["evidence_first"]) == set(spec.TEAM)
    assert {k: v for k, v in v8.items() if k != "evidence_first"} == v7
    v9 = release.config(1, scope, routing=9)
    assert set(v9["risk_first"]) == set(spec.TEAM)
    assert {k: v for k, v in v9.items() if k != "risk_first"} == v8
    chief = v9["risk_first"][spec.CHIEF]
    order = ["review_projects", "review_standards", "review_history", "review_checklist", "review_verify"]
    assert sorted(order, key=chief.index) == order
    assert "has_history" in chief and "has_emission_evidence" in chief and "最多三项" in chief
    for version, cfg in ((6, v6), (7, v7), (8, v8), (9, v9)):
        path = tmp_path / f"release-{version}.json"
        monkeypatch.setattr(release, "ACTIVE", path)
        binding = dict(roles={spec.CHIEF: dict(version=version)})
        release.write(
            path,
            dict(
                **scope,
                knowledge_id=1,
                service=spec.SERVICE,
                binding=binding,
                binding_digest=release.sha(binding),
                team_digest=release.sha(cfg),
            ),
        )
        assert release.load_config() == (cfg, binding)
    with pytest.raises(ValueError):
        release.config(1, scope, routing=17)


@pytest.mark.parametrize("flag,version,publish", [("--upgrade-v9", 9, True), ("--use-v8", 8, False)])
def test_select_routing_keeps_authorization(monkeypatch, flag, version, publish):
    scope = release.approved(["a" * 64], 2)
    calls = []
    monkeypatch.setattr("sys.argv", ["phase2_nexent.py", flag])
    monkeypatch.setattr(release, "load_config", lambda: (dict(scope, knowledge_id=5), {"ready": True}))
    monkeypatch.setattr(release, "worker", lambda mode, cfg: {"ready": mode == "inspect"})
    monkeypatch.setattr(release, "deploy", lambda *a, **k: calls.append((a, k)))
    release.main()
    assert calls == [((scope, 5, publish), dict(routing=version))]


def test_only_standard_reference_is_actionable_but_not_a_violation():
    r = dict(row(2), category="standards", kind=None, screen="version", text="复核适用版本")
    single = plan([r])
    assert [item["id"] for item in single["findings"]] == ["F2"]
    assert "暂不能判断" in single["next_step"]
    assert any("标准专家" in item for item in single["follow_up"])
    assert [item["id"] for item in plan([r, row(1)])["findings"]] == ["F1"]
    assert not plan([dict(r, evidence=[])])["findings"]
