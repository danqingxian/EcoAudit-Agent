"""No public originals or live model credentials required."""

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import time

import pytest
from starlette.testclient import TestClient

from ecoaudit.intake import analyse, review
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.review_emissions import assess
from ecoaudit.review_gate import verify
from ecoaudit.review_pipeline import build_reviews
from ecoaudit.studio import intake, review_request
from mcp_servers.review_mcp import ReviewTools
from scripts.phase2_bind import bind, prepare

BASE = "项目名称：示例塑料产品技改项目\n建设单位：新示例有限公司\n"
PLAN = "建设项目环境影响报告表\n" + BASE
HEADER = {"X-Intake": "1"}


def sample(text, code="a", stage="eia"):
    idx = AssetIndex(
        code, "anon.txt", len(text), source_sha256=hashlib.sha256(str(text).encode()).hexdigest()
    )
    for i, t in enumerate(text):
        idx.add(Asset(code + str(i), i + 1, "TXT", t, [0, 0, 1, 1]))
    return dict(analyse(idx), stage=stage), idx


def fixture_review(tmp_path):
    doc, x = sample(
        [
            "环境影响报告表",
            "项目名称：示例塑料产品技改项目",
            "建设单位：新示例有限公司",
            "TA055 活性炭一次装填量为120kg，年更换4次。",
            "TA055 动态吸附比例为20%",
            "TA055 年削减目标为140kg/年",
            "TA055 年更换次数上限为8次",
        ]
    )
    refs = {"a": x}
    projects, _ = review([doc], refs.__getitem__)
    build_reviews(projects, [doc], refs, tmp_path)
    return projects[0]["audit"], doc, refs


def test_plan_ids_may_change_on_snapshot_and_verified_operands(tmp_path):
    audit, doc, refs = fixture_review(tmp_path)
    assert audit["sandbox"]["plans"][0]["values"]["n"] == 6
    row = next(x for x in audit["findings"] if "formula" in x)
    r = verify(row, refs, [doc], {})
    assert r["checks"]["calculation"] and r["checks"]["standard"] is None
    assert r["legal_determination"] is None


@pytest.mark.parametrize("field", ["text", "id", "quote", "value", "formula", "result", "version"])
def test_reject_unbound_evidence_and_arithmetic(field, tmp_path):
    audit, doc, refs = fixture_review(tmp_path)
    row = deepcopy(next(x for x in audit["findings"] if "formula" in x))
    if field == "id":
        row["evidence"][0]["ids"] = ["unknown"]
    if field == "text":
        row["text"] = "已达标"
    if field == "quote":
        refs["a"].get(row["evidence"][0]["ids"][-1]).text += "0"
    if field == "formula":
        row["formula"]["expression"] = "0+1"
        row["formula"]["result"] = 9
    if field == "result":
        row["formula"]["result"] = 0
    if field == "version":
        doc["sha256"] = "9" * 64
    if field == "value":
        row["evidence"][0]["value"] = 900
    assert verify(row, refs, [doc], {})["status"] == "拒绝"


@pytest.mark.parametrize(
    "year,outlet,pol,expected",
    [
        ("2025", "DA007", "颗粒物", True),
        ("2023", "DA007", "颗粒物", False),
        ("2025", "DA008", "颗粒物", False),
        ("2025", "DA007", "氮氧化物", False),
    ],
)
def test_annual_quantities_require_compatible_basis(year, outlet, pol, expected):
    d1, x = sample(["2025年 DA007 颗粒物许可排放量 0.13t/年"], "p", "permit")
    d2, y = sample([year + "年 " + outlet + " " + pol + "实际排放量 140kg"], "r", "acceptance")
    issues, _, warnings = assess([d1, d2], {"p": x, "r": y})
    assert bool(issues) == expected
    if expected:
        assert "超过所列" in issues[0]["text"] and "130" in issues[0]["text"]
    else:
        assert any("不能判定年总量" in s for s in warnings)


def tables(v="9.9", process="硫化", declared=10):
    d, idx = sample(["GB 27632-2011"])
    head = "工序 排放口 t胶 基准排气量 浓度（mg/m3）标准限值"
    for i, t in enumerate([head, f"{process} DA021 10/20 非甲烷总烃 12 20 {v} {declared}"]):
        idx.add(Asset("r" + str(i), 2, "ROW", t, [], table="A", row=i + 1))
    return d, idx


def test_reference_is_not_a_legal_determination(tmp_path):
    doc, x = tables()
    refs = {"a": x}
    projects, _ = review([doc], refs.__getitem__)
    build_reviews(projects, [doc], refs, tmp_path)
    a = projects[0]["audit"]
    r = next(x for x in a["findings"] if x.get("screen") == "concentration")
    assert r["comparison"]["point"] == "DA021" and "仅 0.1" in r["text"]
    assert not r["comparison"]["over"]
    assert all(verify(r, refs, [doc], a["references"])["checks"].values())
    a["references"]["rubber"]["limit_mg_m3"] = 99
    assert verify(r, refs, [doc], a["references"])["status"] == "拒绝"


@pytest.mark.parametrize("process", ["厂界", "无组织硫化", "胶浆制备", "乳胶硫化", "炼胶进口"])
def test_no_wrong_stack_standard(process):
    doc, x = tables(process=process)
    issues, _, _ = assess([doc], {"a": x})
    assert not any(r.get("comparison") for r in issues)


def test_report_limit_can_itself_need_review():
    doc, x = tables(v="12.2", declared=20)
    found = assess([doc], {"a": x})[0][0]
    assert found["comparison"]["over"] and "报告列限值 20" in found["text"]


def test_capacity_and_unit_load_are_not_interchangeable():
    doc, x = sample(["注塑废气 DA077 非甲烷总烃 活性炭 GB31572-2015 表4", "本项目喷漆废气拟采用活性炭"])
    x.add(Asset("u", 3, "ROW", "单位产品非甲烷总烃排放量 kg/t 0.5", [], table="b", row=1))
    x.add(Asset("v", 4, "ROW", "单位产品有组织排放量 0.49kg/t", [], table="t", row=9))
    for i, vals in enumerate(
        [["核算排放浓度（mg/m³）", "污染物", "排口编号", "速率"], ["22", "非甲烷总烃", "DA077", "123"]], 1
    ):
        for j, t in enumerate(vals, 1):
            x.add(Asset(f"cell{i}-{j}", 4, "CELL", t, [], table="t", row=i, col=j))
    issues = assess([doc], {"a": x})[0]
    assert any("喷漆" in r["text"] for r in issues)
    assert {r["comparison"]["peak"] for r in issues if "comparison" in r} == {"22"}
    assert any(r.get("unit_scope") == "unconfirmed" and "0.49" in r["text"] for r in issues)
    assert not any("仅 0.01" in r["text"] for r in issues)


@pytest.fixture
def client(tmp_path):
    with TestClient(intake.application(tmp_path)) as c:
        c.get("/intake")
        text = PLAN + "TA009 活性炭一次装填量为130kg。\n"
        c.post(
            "/api/intake", files={"files": ("any.txt", text.encode())}, headers=HEADER
        ).raise_for_status()
        for _ in range(500):
            if not c.get("/api/intake").json()["busy"]:
                break
            time.sleep(0.02)
        yield c


def test_private_task_mcp_digest_and_tampering(client, tmp_path):
    data = client.get("/api/intake").json()
    assert data["answer_source"] == "local_summary"
    path = next(tmp_path.glob("private-intake/*/r1.json"))
    binding = tmp_path / "current"
    bind(prepare(path), binding)
    tools = ReviewTools(binding)
    key = tools.review_projects()["projects"][0]["key"]
    assert key == data["projects"][0]["audit"]["key"]
    assert tools.review_graph(key)["metrics"]["observations"]
    assert tools.review_search(key, "TA009")["items"]
    assert tools.review_repair(key)["plans"] == []
    assert tools.review_changes(key)["changes"]
    assert tools.review_projects("其他企业")["projects"] == []
    with pytest.raises(ValueError):
        tools.review_graph("other")
    with pytest.raises(ValueError):
        tools.review_materials(key, -1)
    with pytest.raises(ValueError):
        tools.review_verify(key, "F000")
    path.with_name(data["documents"][0]["code"] + ".txt").write_bytes(b"altered")
    with pytest.raises(ValueError):
        tools.review_graph(key)
    with pytest.raises(ValueError):
        prepare(path)


@pytest.mark.parametrize(
    "extra",
    [
        {"consent": False},
        {"revision": 0},
        {"revision": True},
        {"revision": 7},
        {"url": "http://localhost"},
        {"question": ""},
    ],
)
def test_ask_rejects_unauthorized_arguments(client, extra):
    payload = dict(consent=True, revision=1, question="请核实。") | extra
    assert client.post("/api/intake/ask", headers=HEADER, json=payload).status_code in (403, 400)


def test_no_fallback_on_agent_failure(client, monkeypatch):
    body = dict(consent=True, revision=1, question="请核实。")

    def fail(*args):
        raise RuntimeError("hidden")

    monkeypatch.setattr(review_request, "ask", fail)
    assert client.post("/api/intake/ask", json=body).status_code == 403
    r = client.post("/api/intake/ask", json=body, headers=HEADER)
    assert r.status_code == 503 and "answer" not in r.json() and "hidden" not in r.text


def test_nexent_prose_cannot_elevate_an_unverified_identity():
    row = {"id": "F4", "text": "工序对应关系需要确认。", "evidence": [{"page": 3}]}
    state = {"revision": 1, "projects": [{"audit": {"key": "a", "findings": [row]}, "company": "甲厂"}]}
    item = dict(
        project="a",
        id="F4",
        text=row["text"],
        status="原文已核，判断待补证",
        checks=dict(version=True, quote=True, scope=True, standard=None, calculation=None),
    )
    packet = dict(
        answer="两处用的是同一排气筒。请核对采样点位。全文未见排放记录。",
        tools=["review_verify"],
        verified_items=[item],
    )
    shown = review_request.presentation(state, packet)
    assert shown["requests"] == ["请核对采样点位"]
    assert shown["answer_scope"] == "unreviewed_draft" and shown["draft_warning"]
    assert shown["verified_items"][0]["text"] == row["text"]
    item["text"] = packet["answer"]
    with pytest.raises(ValueError):
        review_request.presentation(state, packet)


def test_three_company_input_keeps_one_project_per_company(tmp_path):
    with TestClient(intake.application(tmp_path)) as c:
        c.get("/intake")
        texts = [
            PLAN.replace("新示例", name) + "TA009 活性炭一次装填量为100kg。"
            for name in ("建设示例甲", "建设示例乙", "建设示例丙")
        ]
        c.post(
            "/api/intake", files=[("files", ("同名.txt", t.encode())) for t in texts], headers=HEADER
        ).raise_for_status()
        for _ in range(500):
            state = c.get("/api/intake").json()
            if not state["busy"]:
                break
            time.sleep(0.02)
        assert len(state["projects"]) == 3
        assert len({p["audit"]["key"] for p in state["projects"]}) == 3
        for p in state["projects"]:
            assert len(p["codes"]) == 1 and p["audit"]["metrics"]["observations"] == 1


def test_labeled_summary_is_distinct_from_nexent_interaction(monkeypatch, client):
    before = client.get("/api/intake").json()
    seen = []

    def answer(task, revision, question):
        seen.append((task.state(revision)["revision"], question))
        return {"source": "Nexent", "answer": "收到的测试答复", "tools": ["review_projects"]}

    monkeypatch.setattr(review_request, "ask", answer)
    r = client.post(
        "/api/intake/ask", headers=HEADER, json=dict(consent=True, revision=1, question="该补什么？")
    )
    assert r.json()["answer"] == "收到的测试答复" and seen == [(1, "该补什么？")]
    assert client.get("/api/intake").json() == before


def test_no_automatic_year_load_from_concentration_or_estimate():
    permit, x = sample(["2025年 DA001 非甲烷总烃许可排放量 1.0t"], "license", "permit")
    acceptance, y = sample(
        ["2025年 DA001 非甲烷总烃实际排放量 1.01mg/m3", "预计2025年 DA001 非甲烷总烃实际排放量 1100kg"],
        "mon",
        "acceptance",
    )
    issues, _, _ = assess([permit, acceptance], {"license": x, "mon": y})
    assert not issues


def test_rebuild_preserves_prior_version_and_compares_only_previously_uploaded_docs(client, tmp_path):
    original = next(tmp_path.glob("private-intake/*/r1.json"))
    before = original.read_bytes()
    extra = "换炭台账\n" + BASE + "2026年8月10日 TA009 本次装填量：125kg"
    client.post(
        "/api/intake", files={"files": ("补件.txt", extra.encode())}, headers=HEADER
    ).raise_for_status()
    for _ in range(500):
        state = client.get("/api/intake").json()
        if not state["busy"]:
            break
        time.sleep(0.03)
    newer = original.with_name("r2.json")
    manifest = prepare(newer, rebuild=True)
    after = json.loads(Path(manifest["file"]).read_text("utf8"))
    assert original.read_bytes() == before and len(after["projects"]) == 1
    p = after["projects"][0]
    assert any("-5 kg" in c for c in p["audit"]["changes"])
    assert p["audit"]["snapshot"] == state["projects"][0]["audit"]["snapshot"]


def test_same_title_with_explicit_owner_prefix_is_not_a_new_plant():
    from ecoaudit.intake import reason

    d = dict(company="甲乙有限公司", project="年产五百吨注塑件搬迁项目", phase="一期", numbers=[])
    other = dict(d, project=d["company"] + d["project"])
    assert reason(d, other) == ""
    assert reason(d, dict(other, company="乙丙有限公司"))
    assert reason(d, dict(other, phase="二期"))
    assert reason(d, dict(other, project=other["project"] + "扩建"))


def test_reader_must_not_report_old_version_as_finished_on_publish(tmp_path, monkeypatch):
    task, _ = intake.Task.new(tmp_path)
    intake._dump(task.root / "r1.json", {"revision": 1})
    task.lock.touch()
    read = intake._read

    def publish_during_read(path):
        if path.name == "r1.json":
            intake._dump(task.root / "r2.json", {"revision": 2})
            task.lock.unlink()
        return read(path)

    monkeypatch.setattr(intake, "_read", publish_during_read)
    pending = task.state()
    assert pending["busy"] and pending["revision"] == 1
    assert task.state() == {"revision": 2, "busy": False, "latest": 2}
