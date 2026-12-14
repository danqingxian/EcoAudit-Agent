"""Only synthetic cases and temporary rule states. Real records are never approved here."""

import hashlib
import json
from dataclasses import replace

import pytest

from ecoaudit.evolve import approval, rules
from ecoaudit.park_evolution import park_backscan, park_learning
from ecoaudit.parser.assets import Asset
from ecoaudit.scope import DocumentScope
from test_approval import SRC, _index, kg  # noqa: F401


def fixture(codes="AB"):
    refs = {
        k: replace(_index(k, complete=k == "B"), source_sha256=hashlib.sha256(k.encode()).hexdigest())
        for k in codes
    }
    docs = [dict(code=k, stage="eia", sha256=v.source_sha256) for k, v in refs.items()]
    projects = [dict(company="企业" + k, codes=[k], audit={"key": "P" + k}) for k in codes]
    state = dict(documents=docs, projects=projects, revision=4)
    scope = DocumentScope({k: v.source_sha256 for k, v in refs.items()})
    return state, scope, refs


def test_preview_not_active_no_writes(kg):
    state, scope, refs = fixture("ABC")
    state["documents"][2]["stage"] = "acceptance"
    preview = park_backscan(state, scope, refs.get, keyword=SRC["quote"])
    assert preview["mode"] == "notice_preview"
    assert preview["counts"] == dict(lead=1, condition_found=1, excluded=1)
    assert preview["items"][0]["key"] == "PA" and preview["items"][0]["evidence"][0]["page"] == 1
    assert preview["items"][-1]["reason"] and preview["can_approve"] is False
    assert not rules.active_rules() and not approval.records()
    none = park_backscan(state, scope, lambda code: pytest.fail("未生效不能读档"))
    assert none["version"] == "KG_v0.1" and not none["items"]
    assert none["coverage"]["not_scanned"] == 3 and none["coverage"]["scanned_documents"] == 0


def test_human_approval_and_rollback_in_temporary_state(kg):
    state, scope, refs = fixture("ABC")
    refs["C"].assets[2].text = "袋式除尘器"
    refs["C"].assets[3].text = "废滤袋"
    approval.decide(SRC["id"], "approve", "合成用例", "仅测试", ["R-T-01-H1"], backscan=None, out_dir=kg)
    r = park_backscan(state, scope, refs.get, version="KG_v0.2")
    assert r["mode"] == "approved"
    assert r["counts"] == dict(recheck=1, condition_found=1, excluded=1)
    assert r["coverage"]["documents_with_leads"] == 1
    assert r["items"][0]["source"].startswith(SRC["title"])
    assert r["items"][-1]["reason"] == "未识别到活性炭设施。"
    approval.rollback("KG_v0.1", "合成用例", "撤回测试")
    with pytest.raises(ValueError, match="生效版本"):
        park_backscan(state, scope, refs.get, version="KG_v0.2")
    assert not park_backscan(state, scope, refs.get)["items"]


def test_partial_unread_unassigned_are_not_excluded():
    state, scope, refs = fixture("ABCDE")
    refs["A"].n_pages = 2
    refs["B"].assets.clear()
    refs["C"].source_sha256 = "0" * 64
    state["projects"].pop()
    state["documents"][3]["warnings"] = ["另有 5 页文字稀少，未做识别"]
    loaded = []

    def load(code):
        loaded.append(code)
        return refs[code]

    r = park_backscan(state, scope, load, keyword=SRC["quote"])
    assert loaded == list("ABCD")
    assert r["counts"] == dict(need_evidence=2, unread=2, unassigned=1)
    assert r["coverage"]["partial_documents"] == 2 and r["coverage"]["scanned_documents"] == 2
    assert not any(row["evidence"] for row in r["items"] if row["status"] == "unread")


def test_literal_search_paginates_keeps_exact_span():
    state, scope, refs = fixture("ABCDEFG")
    refs["A"].assets[2].text = "前" * 200 + "废 活 性 炭本月合计"
    r = park_backscan(state, scope, refs.get, keyword="废活性炭")
    assert r["mode"] == "keyword" and r["counts"] == {"lead": 7}
    assert r["total"] == 7 and r["next_offset"] == 5 and len(r["items"]) == 5
    assert "废 活 性 炭" in r["items"][0]["evidence"][0]["quote"]
    last = park_backscan(state, scope, refs.get, keyword="废活性炭", offset=5)
    assert last["next_offset"] is None and len(last["items"]) == 2
    assert park_backscan(state, scope, refs.get, keyword="通报中没提到什么")["counts"] == {"not_found": 7}


@pytest.mark.parametrize(
    "params",
    [
        dict(offset=-1),
        dict(offset=False),
        dict(keyword="  "),
        dict(keyword="其他", version="KG_v0.1"),
        dict(version="../../DIR"),
        dict(keyword="很长" * 500),
    ],
)
def test_invalid_input_rejected_before_read(params):
    state, scope, _ = fixture()
    with pytest.raises(ValueError):
        park_backscan(state, scope, lambda code: pytest.fail("读取越界"), **params)


def test_project_permission_before_loader():
    state, scope, _ = fixture()
    state["projects"][-1]["codes"].append("PRIVATE")

    def never(code):
        pytest.fail("读取越界")

    with pytest.raises(ValueError, match="授权"):
        park_backscan(state, scope, never, keyword="更换周期")
    with pytest.raises(ValueError, match="授权"):
        park_learning(state["projects"][0], scope, never)


def test_project_learning_fields_need_review_even_with_model():
    state, scope, refs = fixture("A")
    docs = refs["A"].assets
    docs.append(Asset("A_X", 1, "TXT", "磨削废气转送旋流净化柜及水帘和水喷淋。", []))
    docs.append(Asset("A_Y", 1, "TXT", "稀释剂含有二甲苯。", []))
    refs["A"] = replace(refs["A"], assets=docs)
    local = park_learning(state["projects"][0], scope, refs.get)
    assert local["stats"]["llm_calls"] == 0 and local["stats"]["rule_only"] > 0
    assert local["uncovered_examples"] and not local["proposals_saved"]

    class Model:
        def chat_json(self, system, user):
            found = [r for r in json.loads(user)["evidence"] if r["asset_id"] == "A_X"]
            return (
                dict(
                    candidates=[
                        dict(source="磨削", target=t, asset_id="A_X", relation="TREATED_BY")
                        for t in ("旋流净化柜", "无中生有")
                    ]
                )
                if found
                else dict(candidates=[])
            )

    with_model = park_learning(state["projects"][0], scope, refs.get, llm=Model())
    assert with_model["stats"]["net_new"] == 1
    assert not with_model["can_approve"] and not with_model["proposals_saved"]
    assert any(c["channel"] == "llm" and c["target"] == "旋流净化柜" for c in with_model["items"])


def test_park_learning_requires_scoped_snapshot(tmp_path):
    import networkx as nx
    from ecoaudit.ontology.snapshots import SnapshotStore
    from ecoaudit.review_gate import digest

    state, scope, refs = fixture("A")
    p = state["projects"][0]
    audit = p["audit"]
    audit["graph"] = digest(sorted(p["codes"]))[:20]
    store = SnapshotStore(tmp_path / "graphs" / audit["graph"])
    graph = nx.MultiDiGraph(project="selected")
    graph.add_node("doc:A", kind="Document", document="A", sha256=scope.digests["A"])
    version = store.save(graph, parent=None, actor="test")
    audit["snapshot"] = version
    result = park_learning(p, scope, refs.get, root=tmp_path)
    assert result["graph_verified"] and result["snapshot"] == version and store.head() == version
    graph.add_node("doc:B", kind="Document", document="B", sha256="b" * 64)
    audit["snapshot"] = store.save(graph, parent=version, actor="test")
    with pytest.raises(ValueError, match="授权范围"):
        park_learning(p, scope, refs.get, root=tmp_path)
    audit["graph"] = "../other"
    with pytest.raises(ValueError, match="图谱"):
        park_learning(p, scope, refs.get, root=tmp_path)


def test_carbon_page_hints_preserve_uncertainty():
    state, scope, refs = fixture("B")
    refs["B"].n_pages += 1
    state["documents"][0]["facts"] = [
        dict(field="fill_kg", page=1, ids=["B_4"]),
        dict(field="times_per_year", page=2, ids=["missing"]),
    ]
    r = park_backscan(state, scope, refs.get, keyword=SRC["quote"])
    assert r["items"][0]["parameter_pages"] == {"单次装填": [1]}
    assert r["counts"] == {"need_evidence": 1}


def test_old_approval_without_validation_cannot_start_scan(kg):
    entry = rules.proposed_rules()[0]
    entry.update(status="active", approved_by="旧版本测试", approved_at="2025-01-01")
    entry.pop("validation")
    rules.write_json(rules.RULE_DIR / "active.json", [entry])
    state, scope, _ = fixture()
    assert park_backscan(state, scope, lambda code: pytest.fail("旧版规则不能自动回查"))["items"] == []


def test_multiple_documents_same_company_counted_once():
    state, scope, refs = fixture()
    p = state["projects"].pop()
    state["projects"][0]["codes"].extend(p["codes"])
    c = park_backscan(state, scope, refs.get, keyword="活性炭")["coverage"]
    assert c["documents_with_leads"] == 2
    assert c["scanned_projects"] == c["scanned_companies"] == c["companies_with_leads"] == 1


def test_empty_authorization_never_discovers_archives():
    state, scope, refs = fixture("")
    r = park_backscan(state, scope, lambda code: pytest.fail("空范围不读档"), keyword="活性炭")
    assert not r["items"] and r["coverage"]["authorized_documents"] == 0


def test_iodine_excerpt_is_not_a_measured_value():
    state, scope, refs = fixture("A")
    refs["A"].assets[2].text += "碘值不低于800毫克/克。"
    r = park_backscan(state, scope, refs.get, keyword="活性炭未明确碘值、装填量、更换周期。")
    item = r["items"][0]
    assert "碘值" in item["iodine_references"][0]["quote"]
    assert "不能证明" in item["iodine_scope"]
