"""Isolated protocol tests. No timings from these tests enter a real reviewer report."""
import json
from types import SimpleNamespace

import pytest
from fastmcp import FastMCP
from starlette.testclient import TestClient

from ecoaudit.studio import effort as ui

API = "/api/benchmark/effort"
HEAD = {"X-EcoAudit-Request": "effort"}


def test_gold_is_an_order_independent_set_with_evidence():
    task = ui.TASKS["ASPEC"]
    gold = task["gold"]
    assert ui.edge_digest(task, gold) == ui.edge_digest(task, list(reversed(gold)))
    assert ui.edge_digest(task, gold) != ui.edge_digest(task, gold[:-1] + [("稀释剂", "四甲苯", 4)])
    assert ui.edge_digest(task, gold) != ui.edge_digest(dict(task, relation="OTHER"), gold)
    for invalid in ([], gold + [gold[0]], [("金油", "乙苯", True)], [("x", "y", 1)], [[]]):
        with pytest.raises(ValueError):
            ui.edge_digest(task, invalid)


@pytest.mark.parametrize("reverse", [True, False])
def test_each_reviewer_has_both_orderings(reverse):
    schedule = ui.schedule(reverse)
    assert [code for code, _ in schedule] == ["ASPEC", "GEIA"] * 2
    assert {mode for _, mode in schedule[:2]} == {"manual", "assisted"}
    for task in ui.TASKS:
        assert sorted(mode for code, mode in schedule if code == task) == ["assisted", "manual"]


@pytest.fixture
def client(tmp_path, monkeypatch):
    # Simulate the storage boundary only. Live indices and genuine timing records are never opened.
    monkeypatch.setattr(ui, "load_slice", lambda *args: None)
    monkeypatch.setattr(ui, "prepare", lambda idx, code, arm:
                        {"task": code, **({"candidates": []} if arm == "assisted" else {})})
    clock = [1000000]
    monkeypatch.setattr(ui, "time", type("TestClock", (), {"monotonic_ns": lambda: clock[0]}))
    mcp = FastMCP("study-test")
    ui.register(mcp, tmp_path, tmp_path, {"home": "/", "effort": "/benchmark/effort"})
    with TestClient(mcp.http_app(transport="sse"), base_url="http://127.0.0.1:8900") as tc:
        yield tc, clock


def send(tc, op, **args):
    return tc.post(API, json=dict(op=op, **args), headers=HEAD)


def test_entry_has_no_answers_or_trial_side_effects(client, tmp_path):
    tc, _ = client
    page = tc.get("/benchmark/effort")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    for word in ("真人建图计时", "isTrusted", "pointerdown", "sessionStorage", "点击次数", "下载对照结果"):
        assert word in page.text
    assert "仿古漆" not in page.text and "TA004" not in page.text
    assert not (tmp_path / "day11-12").exists()
    assert tc.post(API, json={"op": "join", "consent": True}).status_code == 403
    foreign = dict(HEAD, Origin="http://somewhere.test")
    assert tc.post(API, headers=foreign, json={"op": "join", "consent": True}).status_code == 403
    assert send(tc, "join", consent=False).status_code == 400
    assert send(tc, "join", consent=True, token="bad").status_code == 400
    assert send(tc, "join", consent="true").status_code == 400
    assert send(tc, "view", token="x" * 20000).status_code == 413
    assert send(tc, "view", token="unknown").status_code == 403


def test_reject_injected_counts_time_duplicate_clicks_and_cross_session(client):
    tc, _ = client
    left, right = (send(tc, "join", consent=True).json()["token"] for _ in range(2))
    assert left != right
    current = dict(token=left, round=0)
    assert send(tc, "begin", token=left, round=1).status_code == 400
    assert send(tc, "begin", **current, arm="manual").status_code == 400
    assert send(tc, "begin", **current).status_code == 200
    assert send(tc, "begin", **current).status_code == 400
    assert send(tc, "click", **current, sequence=2).status_code == 400
    assert send(tc, "click", **current, sequence=1).status_code == 200
    assert send(tc, "click", **current, sequence=1).status_code == 400
    assert send(tc, "view", token=left).json()["sequence"] == 1
    assert "material" not in send(tc, "view", token=right).json()
    form = dict(current, sequence=1, edges=ui.TASKS["ASPEC"]["gold"], finish_unmatched=False)
    for key in ("gold", "result", "elapsed_ms", "clicks", "reviewer"):
        assert send(tc, "submit", **form, **{key: 42}).status_code == 400
    assert send(tc, "submit", **form).status_code == 400


@pytest.mark.parametrize("keep_error", [False, True])
def test_paired_comparison_includes_correction_time_and_excludes_mismatches(client, tmp_path, keep_error):
    tc, clock = client
    init = send(tc, "join", consent=True).json()
    token = init["token"]
    path = tmp_path / "day11-12/effort" / (init["reviewer"] + ".json")
    for i, (code, arm) in enumerate(init["order"]):
        start = send(tc, "begin", token=token, round=i).json()
        assert ("candidates" in start["material"]) == (arm == "assisted")
        assert not ({"report", "gold", "trials", "result"} & start.keys())
        assert send(tc, "click", token=token, round=i, sequence=1).status_code == 200
        clock[0] += 4_000_000
        args = dict(token=token, round=i, sequence=1, finish_unmatched=False)
        edges = ui.TASKS[code]["gold"]
        if i == 0:
            mismatch = send(tc, "submit", **args, edges=edges[:-1]).json()
            assert mismatch["mismatch"] and not path.exists()
            clock[0] += 3_000_000
            if keep_error:
                args["finish_unmatched"] = True
                edges = edges[:-1]
        response = send(tc, "submit", **args, edges=edges)
        assert response.status_code == 200
        assert send(tc, "submit", **args, edges=edges).status_code == 400
        partial = json.loads(path.read_text("utf8"))
        assert partial["completed"] == (i == 3)
        assert len(partial["trials"]) == i + 1
        assert token not in path.read_text("utf8")
    report = response.json()["report"]
    assert report == partial == send(tc, "view", token=token).json()["report"]
    assert report["trials"][0]["elapsed_ms"] == 7 and report["trials"][0]["attempts"] == 2
    assert all(t["clicks"] == 1 for t in report["trials"])
    assert report["comparison"]["pairs"] == 2 - int(keep_error)
    assert report["comparison"]["outcome_mismatches"] == int(keep_error)
    assert report["comparison"] == ui.compare_effort(report["trials"])


def test_missing_source_has_no_new_run(tmp_path):
    study = ui.Study(tmp_path, tmp_path)
    with pytest.raises(FileNotFoundError):
        study.act({"op": "join", "consent": True})
    assert not study.sessions and not study.folder.exists()


def test_manual_arm_cannot_mine_or_receive_candidates(monkeypatch):
    task = ui.TASKS["GEIA"]
    idx = SimpleNamespace(get=lambda aid: SimpleNamespace(asset_id=aid, text="test row"))
    monkeypatch.setattr(ui, "mine_candidates", lambda *_: pytest.fail("unexpected mining"))
    data = ui.prepare(idx, "GEIA", "manual")
    assert len(data["rows"]) == task["end"]
    assert not set(data).intersection({"gold", "candidates", "pdf", "slice"})
    assert [x["n"] for x in data["rows"]] == list(range(1, 9))


def test_assisted_candidates_come_from_selected_cells_without_gold_filtering(monkeypatch):
    task = ui.TASKS["ASPEC"]
    selected = task["prefix"] + "ROW02_COL03"
    ids = [selected, selected, "unrelated_page", task["prefix"] + "ROW06_COL03"]

    def get(aid):
        return SimpleNamespace(asset_id=aid, text="乙醇", kind="CELL", col=3, row=2 if aid == selected else 6)

    idx = SimpleNamespace(get=get)
    graph = object()
    monkeypatch.setattr(ui, "build_graph", lambda indices: graph if indices == {"acceptance": idx} else None)

    def extract(indices, actual_graph, max_chunks):
        assert indices == {"ASPEC": idx} and actual_graph is graph and max_chunks == 0
        items = [dict(source="水性漆", target=target, relation=relation, ids=ids)
                 for target, relation in (("乙醇", task["relation"]), ("乙苯", task["relation"]), ("乙醇", "OTHER"))]
        return {"candidates": items}

    monkeypatch.setattr(ui, "mine_candidates", extract)
    data = ui.prepare(idx, "ASPEC", "assisted")
    assert data["candidates"] == [["水性漆", "乙醇", 2]]
    assert tuple(data["candidates"][0]) not in task["gold"]
    assert "gold" not in data


def test_source_verification_binds_pdf_and_slice(tmp_path, monkeypatch):
    task = ui.TASKS["ASPEC"]
    idx = SimpleNamespace(source_pdf="source.pdf", project_code="ASPEC", source_sha256=task["pdf"], assets=[])
    monkeypatch.setattr(ui.AssetIndex, "from_json", lambda _path: idx)
    monkeypatch.setattr(ui, "fingerprint", lambda _path: "other")
    with pytest.raises(ValueError, match="原件版本"):
        ui.load_slice(tmp_path, tmp_path, "ASPEC")
    monkeypatch.setattr(ui, "fingerprint", lambda _path: task["pdf"])
    with pytest.raises(ValueError, match="表格证据"):
        ui.load_slice(tmp_path, tmp_path, "ASPEC")
