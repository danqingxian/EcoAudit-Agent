import pytest

from scripts.phase2_nexent import stalled_before_read
from ecoaudit.park_review import first_check
from ecoaudit.parser.table_learning import discover, observations
from ecoaudit.parser.assets import Asset, AssetIndex
from hashlib import sha256


@pytest.mark.parametrize(
    "flag", ["read", "verification_called", "invalid_calls", "release_blocked", "observed_findings", None]
)
def test_never_retry_a_rejected_answer(flag):
    checks = dict(
        read=False,
        invalid_calls=0,
        verification_called=False,
        release_blocked=False,
        observed_findings=0,
        completed=True,
        scope=True,
        delegated=True,
        located=True,
    )
    if flag:
        checks[flag] = True
    result = dict(checks=checks, tools=["review_projects"])
    evt = dict(name="read_skill_md", args=dict(skill_name="example"))
    assert stalled_before_read(dict(events=[evt] * 8), result) == (flag is None)
    assert not stalled_before_read(dict(events=[evt] * 2), result)
    result["tools"].append("review_verify")
    assert not stalled_before_read(dict(events=[evt] * 8), result)


def test_waste_question_selects_same_scope_evidence():
    rows = [
        dict(kind="equipment_volume", text="台数变更", category="materials", id="F1", evidence=[dict(page=2)])
    ]
    project = dict(audit=dict(findings=rows))
    question = "这家厂的固废产生量和处置量对得上吗？"
    assert first_check(project, question)["findings"] == []
    rows.append(dict(kind="waste_columns", text="废油", category="graph", id="F2", evidence=[dict(page=7)]))
    assert first_check(project, question)["findings"][0]["id"] == "F2"
    assert first_check(project, "帮我看下有什么问题")["findings"][0]["id"] == "F1"


@pytest.mark.parametrize(
    "table,units,second,count",
    [("A", "t/月", 2, 2), ("A", "kg/月", 2, 1), ("B", "t/月", 2, 1), ("A", "t/月", 3, 1)],
)
def test_only_same_table_headers_may_share_column_mapping(tmp_path, table, units, second, count):
    path = tmp_path / "source.pdf"
    path.write_bytes(b"paper")
    sha = sha256(path.read_bytes()).hexdigest()
    idx = AssetIndex("P", str(path), 3, source_sha256=sha)
    d = dict(code="P", sha256=sha, stage="acceptance")
    for p, t, u, name, v in [(1, "A", "t/月", "废木材", "5"), (second, table, units, "废铁", "22")]:
        for r, values in enumerate(
            [
                ["固废名称", f"监测月产生量({u})", "折算年产生量(t/a)", "处理处置量(t/a)"],
                [name, v, str(int(v) * 12), v],
            ],
            1,
        ):
            for c, text in enumerate(values, 1):
                idx.add(Asset(f"P_{p}_{r}_{c}", p, "CELL", text, [0, 0, 1, 1], table=t, row=r, col=c))

    class Reader:
        def chat_json(self, system, user):
            if "废铁" in user:
                return {"choices": []}
            return {
                "choices": [
                    dict(
                        kind="annualized", name="R1C1", monthly="R1C2", projected="R1C3", year_handled="R1C4"
                    )
                ]
            }

    assert discover(idx, path, d, Reader())["rows"] == count
    values = [r["value"] for r in observations(d, idx) if r["column_role"] == "monthly"]
    assert values == [5000, 22000][:count]
