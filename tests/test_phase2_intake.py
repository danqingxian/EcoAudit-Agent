"""End-to-end, offline tests for the private upload surface."""

import time

import pytest
from starlette.testclient import TestClient

from ecoaudit.intake import reason, review
from ecoaudit.studio import intake

TOKEN = {"X-Intake": "1"}
EIA = """建设项目环境影响报告表
项目名称：示例橡胶轮胎技改项目
建设单位：中南示例有限公司
编制日期：2023年3月
TA001 活性炭一次装填量为2.2t。
"""
LOG = """换炭台账
项目名称：示例橡胶轮胎技改项目
建设单位：中南示例有限公司
2024年8月10日 TA001 本次装填量：2100kg
"""


@pytest.fixture
def client(tmp_path):
    with TestClient(intake.application(tmp_path)) as c:
        assert c.get("/intake").status_code == 200
        yield c


def send(c, *texts, question=""):
    files = [("files", ("随便命名.txt", t.encode("utf8"))) for t in texts]
    r = c.post("/api/intake", files=files, data={"question": question}, headers=TOKEN)
    assert r.status_code == 202, r.text
    for _ in range(250):
        state = c.get("/api/intake").json()
        if not state["busy"]:
            return state
        time.sleep(0.02)
    pytest.fail("upload timeout")


def test_reopen_continues_with_wrong_then_correct_record(client):
    one = send(client, EIA, question="帮我看一下这家厂换炭量对不对")
    assert "TA001" in one["answer"] and one["revision"] == 1
    assert one["documents"][0]["year"] == 2023
    assert one["projects"][0]["stages"]["permit"] == []
    wrong = send(client, LOG.replace("TA001", "TA002"))
    assert "原判断保留" in wrong["answer"] and "-100" not in wrong["answer"]
    final = send(client, LOG)
    assert "-100 kg" in final["answer"] and final["question"] == one["question"]
    assert any("新增判断" in s for s in final["changes"])
    assert client.get("/intake").status_code == 200
    assert client.get("/api/intake?revision=1").json()["answer"] == one["answer"]
    assert client.get("/api/intake/export?revision=2").json()["answer"] == wrong["answer"]
    assert client.get("/api/intake?revision=4").status_code == 404
    assert len(send(client, LOG)["documents"]) == 3


@pytest.mark.parametrize(
    "changed",
    [
        LOG.replace("中南示例", "其他示例"),
        LOG.replace("轮胎", "橡胶"),
        LOG.replace("2024", "2020"),
        LOG.replace("TA001", "TA003"),
        LOG.replace("2100kg", "2100"),
        LOG.replace("本次", "设计"),
        LOG.replace("TA001", "TA001、TA002"),
        LOG.replace("轮胎", "轮胎二期"),
    ],
)
def test_no_guess_from_codes_or_name(client, changed):
    s = send(client, EIA, changed)
    assert s["revision"] == 1 and len(s["documents"]) == 2
    assert "-100 kg" not in s["answer"]


def test_different_plans_do_not_overwrite_or_unlock_a_guess(client):
    s = send(client, EIA, EIA.replace("2.2t", "2.5t"), LOG)
    assert len(s["documents"]) == 3 and "适用版本" in s["answer"]
    assert "-100 kg" not in s["answer"] and "-400 kg" not in s["answer"]


def test_broken_scan_and_good_file_can_coexist(client):
    r = client.post(
        "/api/intake",
        files=[("files", ("x.pdf", b"%PDF-1.7\ncorrupt")), ("files", ("y.txt", EIA.encode()))],
        headers=TOKEN,
    )
    assert r.status_code == 202
    for _ in range(150):
        s = client.get("/api/intake").json()
        if not s["busy"]:
            break
        time.sleep(0.02)
    assert len(s["documents"]) == 1 and len(s["received"]) == 2
    assert s["issues"] and "第 1" in s["issues"][0]


def test_references_and_boundaries(client, tmp_path):
    s = send(client, EIA)
    d = s["documents"][0]
    qs = {"code": d["code"], "aid": d["facts"][0]["ids"][0]}
    assert "2.2t" in client.get("/api/intake/cite", params=qs).json()["quote"]
    assert client.get("/api/intake/source", params=qs).content == EIA.encode()
    assert client.get("/api/intake/search", params={"q": "装填量"}).status_code == 200
    with TestClient(intake.application(tmp_path)) as other:
        assert other.get("/api/intake/export").status_code == 404
        other.get("/intake")
        for op in ("source", "cite", "search"):
            assert other.get("/api/intake/" + op, params={**qs, "q": "装填量"}).status_code == 404
        assert other.get("/api/intake/export").json()["documents"] == []
        send(other, LOG)
        assert "-100 kg" not in other.get("/api/intake").text
        assert len(client.get("/api/intake").json()["documents"]) == 1
    assert client.post("/api/intake/new", headers=TOKEN).status_code == 200
    assert client.get("/api/intake/source", params=qs).status_code == 404
    assert client.get("/api/intake").json()["revision"] == 0


@pytest.mark.parametrize("ext", [".json", ".txt"])
def test_modified_cache_or_source_blocks_citation_and_export(client, tmp_path, ext):
    d = send(client, EIA)["documents"][0]
    path = next(tmp_path.rglob(d["code"] + ext))
    path.write_text("untrusted", encoding="utf8")
    for op in ("source", "cite", "export"):
        assert (
            client.get(
                "/api/intake/" + op, params={"code": d["code"], "aid": d["facts"][0]["ids"][0]}
            ).status_code
            == 404
        )


def test_no_model_without_explicit_consent(client, monkeypatch):
    monkeypatch.setattr(intake, "get_llm", lambda *_: pytest.fail("unexpected outbound path"))
    assert send(client, EIA)["documents"]
    assert client.post("/api/intake", files={"files": ("a.txt", b"x")}).status_code == 403
    for filename, data in [("../x.exe", b"x"), ("x.txt", b""), ("x.pdf", b"html")]:
        assert (
            client.post("/api/intake", files={"files": (filename, data)}, headers=TOKEN).status_code
            == 400
        )
    assert (
        client.post("/api/intake/new", headers={**TOKEN, "Origin": "https://example.org"}).status_code
        == 403
    )


def test_missing_identity_and_unreadable_are_not_empty_success(client):
    s = send(client, "目录\n装备清单\n不详")
    assert s["documents"][0]["stage"] == "unknown"
    assert "清晰封面" in s["answer"]


def test_no_blank_phase_bridge(client):
    s = send(
        client,
        EIA,
        LOG.replace("换炭台账", "第一期换炭台账").replace("轮胎", "轮胎一期"),
        LOG.replace("轮胎", "轮胎二期"),
    )
    d = s["documents"][0]
    a = dict(d, phase="一期", code="A")
    b = dict(d, phase="二期", code="B")
    assert reason(a, b) and reason(dict(a, numbers=["1"]), dict(a, numbers=["2"]))
    for records in ([a, d, b], [b, a, d], [d, b, a]):
        groups, _ = review(records, lambda _: pytest.fail("ambiguous read"))
        assert len(groups) == 3


def test_ask_again_only_within_current_materials(client):
    first = send(client, EIA)
    second = send(client, question="这份验收的设备是否少了？")
    assert second["documents"] == first["documents"] and "缺少对应验收" in second["answer"]
    assert second["revision"] == 2 and second["received"] == []


def test_named_partition_and_former_name(client):
    declared = EIA.replace("编制日期", "中南示例有限公司（曾用名：中南旧称有限公司）\n编制日期")
    state = send(
        client, declared, EIA.replace("中南示例", "外地其他"), question="中南示例有限公司需要补什么？"
    )
    assert state["companies"] == 2 and len(state["projects"]) == 2
    assert state["documents"][0]["aliases"] == ["中南旧称有限公司"]
    assert "外地其他" not in state["answer"]


def test_four_slots_do_not_replace_a_missing_document(client):
    s = send(
        client,
        EIA,
        EIA.replace("建设项目环境影响报告表", "排污许可证副本"),
        EIA.replace("建设项目环境影响报告表", "采购合同"),
        LOG,
    )
    assert len(s["projects"]) == 1
    assert all(len(c) == 1 for c in s["projects"][0]["stages"].values())
    assert not s["documents"][1]["facts"] and not s["documents"][2]["facts"]


def test_ambiguous_inputs_are_not_evidence(client):
    s = send(client, EIA.replace("2.2t", "2.2m³"), LOG)
    assert "差为" not in s["answer"]
    assert not s["documents"][0]["facts"]


def test_text_table_dual_units_and_truncated_grid():
    from ecoaudit.intake_facts import _split_edges
    from ecoaudit.parser.assets import Asset

    def make(unit):
        return [
            Asset(f"A{i}", 6, "TBL", text, [])
            for i, text in enumerate(
                [
                    "废气设备表",
                    "风量 两级装填量 净化废气 最少活性炭 废活性炭产",
                    "工序 更换频率",
                    f"m3/h m3（{unit}） 气t/a 量t/a 生量t/a",
                    "7#厂房混合、",
                    "7000 5（2.4） 0.3 0.5 2次/年 5.1",
                    "切割",
                    "合计 5.1",
                ]
            )
        ]

    facts = list(_split_edges(make("t"), "环评设计"))
    assert [x["value"] for x in facts] == [2400, 2, 5100, 5100]
    assert facts[0]["scope"].startswith("7#厂房混合、切割")
    assert not list(_split_edges(make("m³"), "环评设计"))


def test_single_stage_never_added_to_total():
    from ecoaudit.intake_facts import _vertical
    from ecoaudit.parser.assets import Asset

    rows = [
        Asset(f"A{i}", 31, "ROW", s, [])
        for i, s in enumerate(
            [
                "设备名称 TA123二级活性炭装置",
                "单级装置参数",
                "一次填充量(t) 0.4",
                "总装填量(t) 0.8",
                "更换频率(次/年) 6",
                "总使用量(t/a) 4.8",
            ]
        )
    ]
    facts = list(_vertical(rows, "环评设计"))
    assert [x["value"] for x in facts] == [400, 800, 6, 4800]
    assert [x["scope"] for x in facts[:2]] == ["单级", "整套"]
    assert all(f["facility"] == "TA123" for f in facts)
