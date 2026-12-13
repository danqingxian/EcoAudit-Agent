"""Exercise the project directory, dynamic row search and both natural skill paths offline."""
import ast
import asyncio
import inspect
import json
from pathlib import Path
import re

from fastmcp import Client
import pytest

from domains.gov_budget_audit.real import fiscal_checks
from mcp_servers import ecoaudit_locator as locator
from mcp_servers import ecoaudit_mcp as host
from mcp_servers.v2_tools import V2Tools
from scripts.nexent_natural_spec import policy, skills
from test_real_domains import _fiscal_pair


@pytest.fixture(autouse=True)
def directory(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "OUT", tmp_path)
    monkeypatch.delenv("ECOAUDIT_LOCATOR_FORMAT", raising=False)


def test_locator_is_a_separate_single_tool_service():
    async def run():
        async with Client(locator.build_server()) as client:
            assert [t.name for t in await client.list_tools()] == ["v2_locate"]
            hit = await client.call_tool("v2_locate", {"query": "台州伟强的装填记载有变吗？"})
            assert hit.data["project"] == "AEIA"
            assert hit.data["documents"] == {"eia": "AEIA", "acceptance": "ASPEC"}
            assert "matches" not in hit.data and "total" not in hit.data and hit.data["case"] is None

    asyncio.run(run())


@pytest.mark.parametrize("words,code,case", [
    ("查查宁波大华的吸附设施", "GEIA", "dahua"),
    ("海棠现在需要换设备吗", "DEMO", "demo"),
    ("淮南的固体物料平衡", "HN266", "huainan"),
    ("复查ａｓｐｅｃ的验收内容", "AEIA", None),
])
def test_natural_name_to_record(words, code, case):
    item = locator.v2_locate(words)
    assert item["status"] == "matched" and (item["project"], item["case"]) == (code, case)


def test_first_study_format_still_reproducible(monkeypatch):
    monkeypatch.setenv("ECOAUDIT_LOCATOR_FORMAT", "first")
    item = locator.v2_locate("复核大华的排口")
    assert item["status"] == "matched" and item["total"] == 0 and item["matches"] == []


def test_no_default_project_and_no_cross_linking():
    assert locator.v2_locate("找一个项目")["status"] == "not_found"
    assert locator.v2_locate("海棠的装填", project="AEIA")["status"] == "not_found"
    assert locator.v2_locate("伟强和海棠")["status"] == "ambiguous"
    assert locator.v2_locate("郑州大学")["status"] == "ambiguous"
    assert locator.v2_locate("广州海关")["status"] == "ambiguous"
    assert locator.v2_locate("文件", project="../../outside")["status"] == "not_found"
    with pytest.raises(ValueError):
        locator.v2_locate("大华", limit=11)


def test_new_bindings_are_discovered_without_paths(tmp_path):
    folder = tmp_path / "ontology/mcp"
    folder.mkdir(parents=True)
    (folder / "SITE1.json").write_text('{"eia":"SITE1","permit":"PERMIT1"}')
    (folder / "BAD.json").write_text('{"eia":"BAD","permit":"../../private"}')
    assert locator.v2_locate("复核 PERMIT1 的记载")["project"] == "SITE1"
    assert locator.v2_locate("BAD")["status"] == "not_found"


def test_review_offset_is_a_result_not_a_constant(tmp_path, monkeypatch):
    paths, idx = _fiscal_pair(tmp_path, "2025", "项目甲")
    probes, notes = fiscal_checks(idx["B"], idx["F"])
    monkeypatch.setattr(locator.v2_public, "sources", lambda *_: (paths, idx, probes, notes))
    query = "福田年初预算与实际决算的执行率"
    first = locator.v2_locate(query, limit=1)
    hit, = first["matches"]
    assert (hit["rule"], hit["subject"]) == ("G-EXECUTION", "total")
    assert first["next_offset"] == 1
    assert not {"amount", "value", "facts", "quote", "asset_id", "passed"} & hit.keys()
    assert "项目甲" not in json.dumps(first, ensure_ascii=False)
    assert locator.v2_locate(query, offset=1)["matches"][0] != hit
    probes.insert(0, probes.pop())
    assert locator.v2_locate(query)["matches"][0]["offset"] == hit["offset"] + 1
    for specific in ("201", "项目甲"):
        line = locator.v2_locate("福田" + specific + "执行率")["matches"][0]
        assert (line["subject"], line["rule"]) == ("201", "G-EXECUTION")
    assert locator.v2_locate("福田实际支出比年初预算降幅")["matches"][0]["rule"] == "G-RATE"


def test_natural_skill_examples_have_real_bindings():
    team, flat = policy()
    loaded = skills()
    assert len(loaded) == 6 and set(flat["skills"]) == loaded.keys()
    original_names = {p.name for p in (Path(__file__).resolve().parents[1] / "skills/v2").iterdir() if p.is_dir()}
    assert {k.removeprefix("n-") for k in loaded} == original_names
    assert set(flat["tools"]) == {t for role in team.values() for t in role["tools"]}
    for name, item in loaded.items():
        owner, = [role for role in team.values() if name in role["skills"]]
        text = item["content"]
        assert not re.search(r"\boffset\s*=\s*\d+|_P\d+_|AEIA|ASPEC|HN266", text)
        for expression in re.findall(r"\x60([a-z][a-z0-9_]*\([^\x60]*\))\x60", text):
            call = ast.parse(expression, mode="eval").body
            fn = call.func.id
            assert fn in owner["tools"] and fn in flat["tools"]
            if fn.startswith("v2_"):
                bound = locator.v2_locate if fn == "v2_locate" else getattr(V2Tools(host), fn)
                inspect.signature(bound).bind(*call.args, **{kw.arg: kw.value for kw in call.keywords})
