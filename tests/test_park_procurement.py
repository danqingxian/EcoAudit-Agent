"""Only explicit, common-facility records may bridge design / purchase / operation."""

from hashlib import sha256
import time

import pytest
from starlette.testclient import TestClient

from ecoaudit.intake import analyse
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.studio.intake import application
from mcp_servers.review_mcp import ReviewTools
from scripts.phase2_bind import bind, prepare


PARTIES = "项目名称：海棠新材料涂装项目\n建设单位：海棠涂装有限公司\n"
DESIGN = "建设项目环境影响报告表\n" + PARTIES + "TA017 活性炭整套单次装填量为120kg"
CONTRACT = "采购技术协议\n" + PARTIES + "TA017 活性炭整套单次装填量为0.1吨"
LOG = "活性炭运行记录\n" + PARTIES + "2025年9月8日 TA017 整套实际装填量为90kg"


def test_unregistered_receipt_to_verified_history(tmp_path):
    with TestClient(application(tmp_path)) as client:
        client.get("/intake")
        for i, batch in enumerate([[DESIGN], [CONTRACT, LOG]], 1):
            response = client.post(
                "/api/intake",
                files=[("files", (f"doc{i}_{n}.txt", text.encode())) for n, text in enumerate(batch)],
                headers={"X-Intake": "1"},
            )
            response.raise_for_status()
            for _ in range(500):
                data = client.get("/api/intake").json()
                if not data["busy"]:
                    break
                time.sleep(0.02)
            assert not data["busy"]
    path = next(tmp_path.glob("private-intake/*/r2.json"))
    binding = tmp_path / "active"
    bind(prepare(path), binding)
    tools = ReviewTools(binding)
    (entry,) = tools.review_projects()["projects"]
    key = entry["key"]
    history = tools.review_history(key)
    assert len(history["timeline"]["采购"]) == 1
    rows = [r for r in tools.review_graph(key)["findings"] if "采购要求不能证明" in r["text"]]
    assert len(rows) == 2
    assert any("120 kg" in r["text"] and "100 kg" in r["text"] for r in rows)
    assert any("100 kg" in r["text"] and "90 kg" in r["text"] for r in rows)
    for row in rows:
        checked = tools.review_verify(key, row["id"])
        assert checked["status"] != "拒绝"
        assert checked["checks"] == dict(
            version=True, quote=True, scope=True, calculation=True, standard=None
        )
        assert checked["legal_determination"] is None
        assert any("采购技术协议" in q["excerpt"] for q in checked["quotes"])


def rows(*texts):
    docs = []
    refs = {}
    for n, text in enumerate(texts):
        code = f"T{n}"
        idx = AssetIndex(code, code + ".txt", 1, source_sha256=sha256(text.encode()).hexdigest())
        for j, s in enumerate(text.splitlines()):
            idx.add(Asset(f"{code}_{j}", 1, "TXT", s, []))
        refs[code] = idx
        docs.append(analyse(idx))
    graph, summary = compile_review(docs, refs)
    return [x for x in summary["checks"] if x["kind"] == "procurement"]


@pytest.mark.parametrize(
    "contract",
    [
        CONTRACT.replace("整套", "每箱"),
        CONTRACT.replace("整套", ""),
        CONTRACT.replace("TA017", "TA018"),
        CONTRACT.replace("TA017", "TA017和TA018"),
        CONTRACT.replace("TA017", "DA017"),
        CONTRACT.replace("协议", "协议草稿"),
        CONTRACT.replace("TA017", "BASTA017"),
        CONTRACT.replace("0.1吨", "-0.1吨"),
        CONTRACT.replace("0.1吨", "0.1吨/年"),
        CONTRACT + "\nTA017 活性炭整套单次装填量为100kg",
        CONTRACT + "\nTA017 活性炭单箱装填量为50kg",
    ],
)
def test_no_ambiguous_boxes_or_annual_totals(contract):
    assert rows(DESIGN, contract, LOG) == []


def test_same_measure_and_repeated_document():
    matching = CONTRACT.replace("0.1吨", "120kg").replace("采购技术协议", "采购合同")
    (first,) = rows(DESIGN, matching)
    assert first["status"] == "consistent"
    assert rows(DESIGN, matching, CONTRACT, LOG) == []
    assert not rows(CONTRACT, LOG, LOG.replace("9月", "12月"))
    assert not rows(CONTRACT, LOG.replace("整套", "单箱"))
