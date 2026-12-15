"""The park KB is a separate allowlisted snapshot. No network in this test suite."""

import base64
import hashlib
import json
import re
from urllib.parse import urlsplit

import pytest

from scripts import nexent_kb as kb, nexent_kb_worker as worker


def test_park_retrieval_result_is_bound_to_real_corpus_and_different_private_index():
    raw = (kb.HERE.parent / "docs/phase34-kb.json").read_text(encoding="utf8")
    result = json.loads(raw)
    park, baseline = kb.corpus(park=True), kb.corpus()
    assert park.keys() - baseline.keys() == kb.PARK_QUESTIONS.keys()
    assert len(baseline) == 9 and len(park) == 14
    assert all(park[k] == v for k, v in baseline.items())
    assert worker.kb_name({}) != worker.kb_name({"park": True}) == result["corpus"]
    assert result["index_sha256"] != result["baseline_replay"]["index_sha256"]
    assert result["baseline_replay"]["sources"] == sorted(baseline)
    assert result["baseline_replay"]["submitted"] == 0
    assert result["model"] == "qwen3-vl-embedding" and result["dimension"] == 2560
    assert result["permission"] == "PRIVATE"
    assert result["tool"] == "KnowledgeBaseSearchTool.forward"
    assert result["publish"]["submitted"] == len(park)
    assert result["read_only_replay"]["submitted"] == 0
    assert not result["read_only_replay"]["restored_hyphens"]
    assert result["sources"] == {
        name: dict(status="COMPLETED", sha256=item["sha256"], chunks=1) for name, item in park.items()
    }
    assert not ({"knowledge_id", "index", "tenant_id", "created_by"} & set(result))
    for name, item in park.items():
        record = result["checks"][name]
        assert record["question"] == item["question"]
        for mode in ("accurate", "semantic", "hybrid"):
            assert record[mode]["returned"][0] == name
            assert set(record[mode]["returned"]) <= set(park)


@pytest.mark.parametrize("name,expected", [
    ("gb_27632.txt", ("4.2.8", "表5", "一个工作日", "2000", "10 mg/m³")),
    ("gb_16297.txt", ("1.2.2", "表2", "120 mg/m³", "一小时", "排放速率")),
    ("gb_31572.txt", ("5.6", "特别限值", "单位产品非甲烷总烃排放量除外", "2024年修改单")),
    ("mee_quality.txt", ("生态环境部", "源强核算", "第二十六条", "复核线索")),
    ("wuhan_carbon.txt", ("武汉市生态环境局", "113号", "碘值", "更换周期", "待补证")),
])
def test_park_sources_match_raw_officially_linked_notes(name, expected):
    item = kb.corpus(park=True)[name]
    data = base64.b64decode(item["body"], validate=True)
    assert data == (kb.CORPUS / "park" / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == item["sha256"]
    body = data.decode("utf8")
    assert all(s in body for s in expected) and item["question"] not in body
    urls = re.findall(r"https://\S+", body)
    assert urls and all(urlsplit(u).hostname in {"www.mee.gov.cn", "hbj.wuhan.gov.cn"} for u in urls)


def test_park_command_is_explicit_and_redacts_knowledge_id(monkeypatch, tmp_path):
    def execute(args):
        assert args["park"] is True and args["publish"] is False
        assert args["documents"] == kb.corpus(park=True)
        return {"index": "private", "knowledge_id": 40,
                "report": dict(passed=True, sources={}, submitted=0, dimension=2560, searches={})}

    monkeypatch.setattr(kb, "execute", execute)
    path = tmp_path / "report.json"
    monkeypatch.setattr("sys.argv", ["nexent_kb.py", "--park", "--report", str(path)])
    assert kb.main() == 0
    assert "knowledge_id" not in path.read_text("utf8")
