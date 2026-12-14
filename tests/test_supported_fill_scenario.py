"""Independent one-control trials from uploaded design evidence."""

from copy import deepcopy
import hashlib

import pytest

from ecoaudit.intake import analyse
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.ontology.intake_graph import compile_review, review_snapshot
from ecoaudit.ontology.snapshots import SnapshotStore

BASE = [
    "建设项目环境影响报告表",
    "项目名称：新建环保涂装改造项目",
    "建设单位：测试机械有限公司",
    "TA017 活性炭一次装填量为120kg，年更换4次。",
    "TA017 动态吸附比例为20%",
    "TA017 年削减目标为140kg/年",
]
RUNS = "TA017 年更换次数上限为8次"
MAX = "TA017 整套装填量上限为220kg"
STEP = "TA017 装填步长为20kg"


def simulate(*extra, rows=BASE):
    lines = rows + list(extra)
    idx = AssetIndex(
        "anonymous",
        "anonymous.txt",
        len(lines),
        source_sha256=hashlib.sha256("\n".join(lines).encode()).hexdigest(),
    )
    for i, line in enumerate(lines, 1):
        idx.add(Asset(f"anonymous_P{i:03}_TXT_L001", i, "TXT", line, []))
    doc = analyse(idx)
    before = deepcopy(doc)
    graph, result = compile_review([doc], {idx.project_code: idx})
    assert doc == before
    return graph, result["sandbox"]


def test_two_independent_routes_replay_without_mutating_design(tmp_path):
    graph, sandbox = simulate(RUNS, MAX, STEP)
    assert sandbox["status"] == "feasible" and not sandbox["provenance_verified"]
    first, second = sandbox["plans"]
    assert first["id"] != second["id"] and first["verified"] and second["verified"]
    assert [(p["values"]["m"], p["values"]["n"]) for p in (first, second)] == [(120, 6), (180, 4)]
    for p in (first, second):
        assert p["values"]["capacity"] == 144 and p["values"]["annual"] == 720
        assert "未提供费用依据" in p["criterion"]
    assert {e["variable"] for e in second["edits"]} == {"m", "capacity", "annual"}
    (scenario,) = sandbox["scenarios"]
    assert scenario["routes"] == {"加密更换": "feasible", "增加单次装填量": "feasible"}
    assert scenario["original"]["m"] == 120 and scenario["original"]["n"] == 4
    assert {e["page"] for e in scenario["evidence"]} == {4, 5, 6, 7, 8, 9}
    store = SnapshotStore(tmp_path)
    version = store.save(graph, parent=None, actor="test", reason="replay")
    replay = review_snapshot(store.load(version))["sandbox"]
    assert [p["values"] for p in replay["plans"]] == [p["values"] for p in sandbox["plans"]]


def test_tonnes_and_original_step_offset_without_frequency_permission():
    _, s = simulate("TA017 整套装填量上限0.2t，装填调整步长0.025吨")
    (plan,) = s["plans"]
    assert (plan["values"]["m"], plan["values"]["n"]) == (195, 4)
    assert s["scenarios"][0]["routes"] == {"增加单次装填量": "feasible"}


@pytest.mark.parametrize(
    "extra",
    [
        [MAX],
        [STEP],
        [MAX, "TA056 装填步长为20kg"],
        [MAX, STEP, "TA017 装填量上限为300kg"],
        [MAX, "TA017 装填步长为0kg"],
        [STEP, "TA017 单箱最大装填量为220kg"],
        [STEP, "TA017 历史装填量上限为220kg"],
        [STEP, "TA017 建议装填量上限为220kg"],
        [MAX, "TA017和TA036装填调整步长为20kg"],
        [STEP, "TA017 最大装填量为2t/年"],
        [MAX, "TA017 装填步长为0.00001kg"],
    ],
)
def test_mass_permissions_require_unambiguous_bounded_device(extra):
    _, s = simulate(*extra)
    assert s["status"] == "needs_evidence" and not s["plans"]
    assert "装填" in s["reason"]


def test_stack_number_is_not_a_specific_adjustable_box():
    _, s = simulate(
        MAX.replace("TA017", "DA017"),
        STEP.replace("TA017", "DA017"),
        rows=[x.replace("TA017", "DA017") for x in BASE],
    )
    assert not s["plans"]


def test_underpowered_frequency_but_available_fill_and_infeasible_both():
    _, s = simulate(RUNS.replace("8次", "5次"), MAX, STEP)
    (plan,) = s["plans"]
    assert plan["action"] == "增加单次装填量"
    assert s["scenarios"][0]["routes"]["加密更换"] == "infeasible"
    _, s = simulate(RUNS.replace("8次", "5次"), MAX.replace("220kg", "170kg"), STEP)
    assert s["status"] == "infeasible" and not s["plans"]
    assert "未评估组合" in s["reason"]
