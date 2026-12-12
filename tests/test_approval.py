"""规则审批台：智能体只能提案/查询，批准须在审批台凭口令提交；记录、审批单、回滚都要留痕。"""
import asyncio
import json
import shutil
import sys
from pathlib import Path
from urllib.parse import unquote, urlencode

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "mcp_servers"))

from ecoaudit.evolve import approval as A  # noqa: E402
from ecoaudit.evolve import rules as R  # noqa: E402

from ecoaudit.parser.assets import Asset, AssetIndex  # noqa: E402

SRC = {"id": "R-T-01", "title": "测试通报", "date": "2025年8月29日", "project": "示例项目A", "item": 1,
       "quote": "报告遗漏活性炭一次填装量和更换周期，废活性炭产生量依据不足。", "basis": "模拟测试"}


def _index(code, complete=False):
    rows = ["环境影响报告表", f"项目名称：示例项目{code}", "设置1套活性炭吸附装置。", "废活性炭产生量为2.2t/a。"]
    if complete:
        rows.append("活性炭一次装填量500kg，每3个月更换一次。")
    return AssetIndex(code, "报告表.txt", 1, [Asset(f"{code}_{i}", 1, "TXT", t, []) for i, t in enumerate(rows)])


@pytest.fixture()
def kg(tmp_path, monkeypatch):
    """把知识库整体换到临时目录，测试不碰仓库里的 knowledge/。"""
    k = tmp_path / "knowledge"
    k.mkdir()
    for f in (ROOT / "ecoaudit" / "knowledge").glob("*.json"):
        if f.name != "kg_version.json":
            shutil.copy2(f, k / f.name)
    monkeypatch.setattr(R, "KDIR", k)
    monkeypatch.setattr(R, "RULE_DIR", k / "rules")
    monkeypatch.setattr(R, "SNAP_DIR", k / "snapshots")
    monkeypatch.setattr(R, "VERSION_FILE", k / "kg_version.json")
    valid = R.propose_hypotheses(SRC["quote"], SRC)[0]
    valid.rule_id = "R-T-01-H1"
    pending = R.Rule("R-T-01-H2", "表调工序提示", {"process_any": ["表调"]}, ["总磷"], ["process"], SRC)
    hyps = [valid, pending]
    v = R.verify(hyps, _index("A"), [_index("B", complete=True)])
    R.save_proposed(hyps)
    A.save_proposal(SRC, [vars(h) for h in hyps],
                    {r.rule_id: R.accept(v, r.rule_id) for r in hyps}, "# 提案卡\n- 测试", [])
    return tmp_path


def test_validation_changes_nothing(kg):
    out = kg / "out"
    for args, msg in [(("approve", "", "", ["R-T-01-H1"]), "审批人"),
                      (("approve", "张工", "", []), "勾选"),
                      (("reject", "张工", "", []), "审批意见"),
                      (("maybe", "张工", "x", []), "审批结论")]:
        with pytest.raises(ValueError, match=msg):
            A.decide("R-T-01", *args, backscan=None, out_dir=out)
    assert R.current_version() == "KG_v0.1" and not R.active_rules() and not A.records()


def test_approve_partial_then_reject_rest(kg):
    out = kg / "out"
    rec = A.decide("R-T-01", "approve", "张工", "同意 H1", ["R-T-01-H1"], backscan=lambda: [], out_dir=out)
    assert rec["rules"] == ["R-T-01-H1"] and (rec["kg_from"], rec["kg_to"]) == ("KG_v0.1", "KG_v0.2")
    assert [r["rule_id"] for r in R.active_rules()] == ["R-T-01-H1"]
    assert R.active_rules()[0]["approved_by"] == "张工"
    sheet = Path(rec["sheet"]).read_text(encoding="utf-8")
    assert "**批准**" in sheet and "张工" in sheet and "未批准（保持待审）" in sheet and "已入库报告中没有命中" in sheet
    assert A.get_proposal("R-T-01")["status"] == "partially_approved"

    rec2 = A.decide("R-T-01", "reject", "李工", "H2 缺信息", [], backscan=None, out_dir=out)
    assert rec2["rules"] == ["R-T-01-H2"] and rec2["kg_to"] == "KG_v0.2"
    assert "此前已批准（不受影响）" in Path(rec2["sheet"]).read_text(encoding="utf-8")
    assert A.get_proposal("R-T-01")["status"] == "closed"
    assert json.loads((R.RULE_DIR / "proposed.json").read_text(encoding="utf-8")) == []
    with pytest.raises(ValueError, match="不能重复审批"):
        A.decide("R-T-01", "approve", "王工", "", ["R-T-01-H2"], backscan=None, out_dir=out)

    st = A.status("R-T-01-H1")
    assert st["kg_version"] == "KG_v0.2" and st["proposals"][0]["status"].startswith("已办结")
    assert [r["decision_cn"] for r in st["proposals"][0]["records"]] == ["批准", "驳回"]


def test_rollback_logged_and_proposal_marked(kg):
    out = kg / "out"
    rec = A.decide("R-T-01", "approve", "张工", "", ["R-T-01-H1"],
                   backscan=lambda: R.backscan([_index("C")]), out_dir=out)
    assert [h["status"] for h in rec["backscan_hits"]] == ["VIOLATION"]
    assert R.current_version() == "KG_v0.2" and A.get_proposal("R-T-01")["status"] == "partially_approved"
    with pytest.raises(ValueError):
        A.rollback("KG_v0.1", "", "")
    rec = A.rollback("KG_v0.1", "张工", "演示结束恢复", channel="审批台")
    assert (rec["kg_from"], rec["kg_to"]) == ("KG_v0.2", "KG_v0.1") and not R.active_rules()
    assert A.get_proposal("R-T-01")["status"] == "rolled_back"
    assert [r["decision_cn"] for r in A.records()] == ["批准", "回滚"]      # 审批记录不随回滚丢失
    assert R._version_log()[-1]["by"] == "张工"


def test_return_keeps_pending(kg):
    rec = A.decide("R-T-01", "return", "张工", "请补充弱反例", [], backscan=None, out_dir=kg / "out")
    assert rec["rules"] == ["R-T-01-H1", "R-T-01-H2"] and "未变化" in A._ver(rec)
    assert A.get_proposal("R-T-01")["status"] == "returned"
    with pytest.raises(ValueError, match="重新验证"):
        A.decide("R-T-01", "approve", "张工", "已补充", ["R-T-01-H1"], backscan=None, out_dir=kg / "out")
    assert R.current_version() == "KG_v0.1"


def test_unverified_and_mixed_batch_are_blocked(kg):
    with pytest.raises(ValueError, match="验证"):
        R.approve("R-T-01-H2", "张工")
    for rid in ("R-T-01-H2", "伪造规则"):
        with pytest.raises(ValueError):
            A.decide("R-T-01", "approve", "张工", "", ["R-T-01-H1", rid], None, kg)
    assert not R.active_rules() and not A.records()
    assert R.current_version() == "KG_v0.1"


def test_stale_rule_cannot_be_approved(kg):
    prop = R.proposed_rules()
    prop[0]["scope"] = {"process_any": ["表调"]}
    R.write_json(R.RULE_DIR / "proposed.json", prop)
    with pytest.raises(ValueError, match="未通过验证"):
        A.decide("R-T-01", "approve", "张工", "", ["R-T-01-H1"], None, kg)
    assert not R.active_rules() and not A.records()



# ---------------- 网页（直接驱动 ASGI，不需要起端口） ----------------
def _asgi(app, method, path, form=None):
    body = urlencode(form or {}, doseq=True).encode()
    path, _, qs = path.partition("?")
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method, "scheme": "http",
             "path": path, "raw_path": path.encode(), "query_string": qs.encode(), "root_path": "",
             "headers": [(b"host", b"127.0.0.1"), (b"content-type", b"application/x-www-form-urlencoded"),
                         (b"content-length", str(len(body)).encode())],
             "client": ("172.17.0.2", 50000), "server": ("127.0.0.1", 8900)}
    sent, res = [False], {"status": None, "headers": {}, "body": b""}

    async def receive():
        if sent[0]:
            return {"type": "http.disconnect"}
        sent[0] = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(m):
        if m["type"] == "http.response.start":
            res["status"] = m["status"]
            res["headers"] = {k.decode(): v.decode() for k, v in m["headers"]}
        elif m["type"] == "http.response.body":
            res["body"] += m.get("body", b"")

    asyncio.run(app(scope, receive, send))
    res["text"] = res["body"].decode("utf-8", "replace")
    return res


@pytest.fixture()
def app(kg, monkeypatch):
    pytest.importorskip("fastmcp")
    monkeypatch.setenv("ECOAUDIT_APPROVAL_PIN", "246810")
    import approval_page
    from fastmcp import FastMCP
    mcp = FastMCP("t")
    approval_page.register(mcp, kg / "out", lambda: [])
    a = mcp.http_app(transport="sse") if hasattr(mcp, "http_app") else mcp.sse_app()
    return a, approval_page.TOKEN


def test_page_requires_pin_and_token(app):
    a, tok = app
    page = _asgi(a, "GET", "/approve")
    assert page["status"] == 200 and "R-T-01" in page["text"] and "审批口令" in page["text"]
    form = {"token": tok, "proposal_id": "R-T-01", "decision": "approve", "rule_ids": ["R-T-01-H1"], "approver": "张工"}
    assert _asgi(a, "POST", "/approve/submit", {**form, "pin": "000000"})["status"] == 403   # 口令错（来源 IP 不作数）
    assert _asgi(a, "POST", "/approve/submit", {**form, "token": "x", "pin": "246810"})["status"] == 403
    assert _asgi(a, "POST", "/approve/submit", {**form, "approver": "", "pin": "246810"})["status"] == 400
    assert R.current_version() == "KG_v0.1"
    r = _asgi(a, "POST", "/approve/submit", {**form, "pin": "246810"})
    assert r["status"] == 303 and "KG_v0.1 → KG_v0.2" in unquote(r["headers"]["location"])
    assert [x["rule_id"] for x in R.active_rules()] == ["R-T-01-H1"]
    page = _asgi(a, "GET", "/approve")
    sheet = A.records()[-1]["sheet"]
    assert Path(sheet).name in unquote(page["text"]) or "查看" in page["text"]
    s = _asgi(a, "GET", "/approve/sheet/" + Path(sheet).name)
    assert s["status"] == 200 and "规则变更审批单" in s["text"]
    assert _asgi(a, "GET", "/approve/sheet/..%2F..%2Fsecret.md")["status"] == 404
    rb = _asgi(a, "POST", "/approve/rollback", {"token": tok, "version": "KG_v0.1", "operator": "张工", "reason": "复位",
                                                 "pin": "246810"})
    assert rb["status"] == 303 and R.current_version() == "KG_v0.1"


def test_agent_has_no_approve_tool():
    src = (ROOT / "mcp_servers" / "ecoaudit_mcp.py").read_text(encoding="utf-8")
    assert '"approve_rule"' not in src and '"get_approval_status"' in src
