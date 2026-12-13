"""Run on a local EcoAudit server with previously indexed public project originals."""
from pathlib import Path
from copy import deepcopy
import asyncio
import json
import sys
from urllib.request import urlopen

from fastmcp import Client
from fastmcp.client.transports import SSETransport

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.studio.lifecycle import render_timeline

BASE = "http://127.0.0.1:8900"
FOLDER = ROOT / "out" / "v21"


def snapshots():
    for prefix in "AG":
        query = f"?eia={prefix}EIA&acceptance={prefix}SPEC"
        with urlopen(BASE + "/api/lifecycle" + query, timeout=30) as response:
            graph = json.load(response)
        with urlopen(BASE + "/lifecycle" + query, timeout=30) as response:
            live = response.read().decode("utf-8")
        data = graph["lifecycle"]
        assert live.count("待补证") == 2 and data["project"] in live
        assert len(data["links"]) == (2 if prefix == "A" else 4)
        expected = (2700, 2700) if prefix == "A" else (525, 521)
        assert [(c["lhs"], c["rhs"]) for c in graph["checks"]] == [expected]*2
        (FOLDER / (prefix + ".json")).write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf8")
        (FOLDER / (prefix + ".html")).write_text(render_timeline(graph), encoding="utf8")
        print(prefix, "Studio + API OK", len(data["observations"]), "observations", len(data["links"]), "links")


async def checks():
    async with Client(SSETransport(BASE + "/sse"), timeout=60) as client:
        tools = {x.name for x in await client.list_tools()}
        assert "verify_finding" in tools
        print("MCP SSE", len(tools), "tools")
        async def row(code, aid, quote, value, equipment):
            params = dict(project_code=code, keyword=quote.replace(" ", ""), page=int(aid[2:5]), limit=100)
            hits = (await client.call_tool("search_assets", params)).data
            asset = next(hit for hit in hits if hit["asset_id"] == code + aid)
            return dict(project_code=code, asset_id=code + aid, quote=quote, value=value,
                        sha256=asset["sha256"], **(dict(field="equipment_count", unit="台", name="冲床")
                                                if equipment else dict(field="fill_kg", unit="kg")))

        async def verify(params):
            return (await client.call_tool("verify_finding", params)).data

        results = {}
        for key, article, specs in [
            ("fill", 8, [("AEIA", "_P034_TXT_L015", "项目吸附箱活性炭填装量共计为 2.7 吨", 2700),
                         ("ASPEC", "_P059_TXT_L011", "活性炭总装填质量为4332kg", 4332)]),
            ("equipment", 6, [("AEIA", "_P016_TBL2-10_R03C6", "20", 20),
                              ("ASPEC", "_P014_TBL2-4_R03C6", "12", 12)])]:
            rows = [await row(*spec, key == "equipment") for spec in specs]
            calc = dict(expression="e1 - e0", result=rows[1]["value"]-rows[0]["value"], unit=rows[0]["unit"])
            args = dict(evidence=rows, comparison_scope="project", calculation=calc,
                        standard_reference=f"环办环评函〔2020〕688号 第{article}条",
                        standard_context=dict(region="浙江省", industry="金属家具制造", medium="废气",
                                              as_of="2024-11-30", sector_list=False))
            result = await verify(args)
            assert result["passed"] and all(result["checks"].values()), result["errors"]
            print(key, calc["result"], calc["unit"], result["checks"])
            results[key] = {"input": args, "response": result}
            invalid = deepcopy(args)
            invalid["calculation"]["result"] = 9
            rejected = await verify(invalid)
            assert not rejected["passed"] and not rejected["checks"]["calculation"]
            results[key]["wrong_result"] = rejected["errors"]
            if key == "fill":
                for name, params in [("cross_bad_math", dict(calculation="0+1=9")),
                                     ("facility_overclaim", dict(comparison_scope="facility"))]:
                    rejected = await verify({**args, **params})
                    assert not rejected["passed"], name
                    results[name] = rejected["errors"]
        legacy = await verify(dict(project_code="AEIA", asset_ids=["AEIA_P034_TXT_L013", "AEIA_P034_TXT_L015"],
                                   calculation="0+1=9", standard_reference="工程复核"))
        assert not legacy["passed"] and any("重算" in message for message in legacy["errors"])
        results["legacy_invalid_equation"] = legacy["errors"]
        (FOLDER / "gate.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf8")
        print("Invalid arithmetic and unsupported facility attribution blocked")


if __name__ == "__main__":
    FOLDER.mkdir(exist_ok=True)
    snapshots()
    asyncio.run(checks())
