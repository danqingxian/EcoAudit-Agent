"""Self-contained studio regression tests; no private reports or live server needed."""
import asyncio
import json
import os
from pathlib import Path

import pytest

from ecoaudit.studio import data as D
from ecoaudit.studio import web
from ecoaudit.studio.export import export


def _save(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def results(tmp_path):
    out = tmp_path / "out"
    (out / "evidence").mkdir(parents=True)
    f = {"audit_id": "AUD-A-001", "severity": "HIGH", "category": "用量需核对", "gate": {"passed": True},
         "evidence_images": ["evidence/AUD-A-001_P002.png"],
         "traceable_evidence": [{"page": 2, "asset_id": "A_P002_TXT_L01", "quote": "本次装填量 120 kg"}],
         "calculation_trace": {"scenarios": [{"passed": False}, {"passed": True}]}}
    _save(out / "A_findings.json", {"meta": {"code": "A", "pdf": "涂装示例.pdf", "pages": 2,
            "coverage": {"status": "partial", "message": "仅核查已识别数据", "warnings": ["表格需复核"]}},
            "findings": [f], "passed_checks": [{"check": "吸附量", "pass": False}]})
    _save(out / "B_findings.json", {"meta": {"code": "B", "pdf": "资料缺失.pdf", "pages": 1,
            "coverage": {"status": "no_text", "message": "需补充文字层", "unreadable_pages": [1]}}, "findings": []})
    (out / "evidence" / "AUD-A-001_P002.png").write_bytes(b"mock-evidence")
    return out


def test_projects_and_bundle(results):
    assert {p["code"] for p in D.list_projects(results)} == {"A", "B"}
    b = D.report_bundle(results, "A", lambda n: f"evidence/{n}")
    f = b["findings"][0]
    assert f["gate"] and f["evidence"][0]["image"].endswith("_P002.png")
    assert {s["ok"] for s in f["calc"]["scenarios"]} == {True, False}
    assert b["passed"][0]["pass"] is False
    assert D.report_bundle(results, "../etc", str) is None
    assert D.report_bundle(results, "B", str)["meta"]["coverage"]["status"] == "no_text"


def test_evolution_insufficient(results):
    _save(results / "R_evolution.json", {
        "notice": {"id": "R"}, "hypotheses": [{"rule_id": "H1"}],
        "verification": {"per_rule": {"H1": {"n_decidable": 0, "negative_trigger_rate": None}},
                         "consistency": [{"report": "A", "consistent": None}]},
        "verdicts": {"H1": ["待验证", "证据不足"]}})
    ev = D.evolution_bundles(results)[0]
    assert ev["rules"][0]["verdict"] == "待验证"
    assert ev["rules"][0]["trigger_rate"] is None and ev["rules"][0]["n_decidable"] == 0
    assert ev["consistency"][0]["consistent"] is None


def test_static_export(results, tmp_path):
    site = tmp_path / "site"
    assert {p.name for p in export(results, site)} == {"index.html", "evolve.html", "report-A.html", "report-B.html"}
    html = (site / "report-A.html").read_text(encoding="utf-8")
    assert "window.EA=" in html and "https://" not in html.split("window.EA=")[0]
    assert (site / "evidence" / "AUD-A-001_P002.png").read_bytes() == b"mock-evidence"
    assert "表格需复核" in html and "导出复核记录" in html
    empty = tmp_path / "empty"
    export(tmp_path / "no_data", empty)
    assert "python -m examples.demo" in (empty / "index.html").read_text(encoding="utf-8")


def test_embedding_untrusted_titles():
    from ecoaudit.studio.pages import page
    payload = "abc</script><script>unexpected()</script>"
    html = page(payload, "home", {"title": payload}, {})
    assert payload not in html and "\\u003c/script>" in html


def _request(app, path, body=None, *, token=None):
    """Exercise the registered ASGI routes without opening a port."""
    state = {"status": None, "body": b"", "sent": False}
    headers = [] if body is None else [
        (b"content-type", b"multipart/form-data; boundary=BOUNDARY"),
        (b"content-length", str(len(body)).encode())]
    if token is not None:
        headers[0] = (b"content-type", b"application/json")
        headers.append((b"x-ecoaudit-token", token.encode()))
    path, _, query = path.partition("?")
    scope = {"type": "http", "method": "POST" if body is not None else "GET", "path": path,
             "raw_path": path.encode(), "query_string": query.encode(), "headers": headers,
             "scheme": "http", "server": ("127.0.0.1", 8900), "client": ("127.0.0.1", 1),
             "root_path": "", "http_version": "1.1"}

    async def run():
        done = asyncio.Event()

        async def receive():
            if not state["sent"]:
                state["sent"] = True
                return {"type": "http.request", "body": body or b"", "more_body": False}
            await done.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                state["status"] = message["status"]
            elif message["type"] == "http.response.body":
                state["body"] += message.get("body", b"")
                if not message.get("more_body"):
                    done.set()

        await asyncio.wait_for(app(scope, receive, send), timeout=30)

    asyncio.run(run())
    return state


@pytest.fixture
def app(results):
    from fastmcp import FastMCP
    mcp = FastMCP("studio-test")
    web.register(mcp, results, results.parent / "reports")
    return mcp.http_app(transport="sse") if hasattr(mcp, "http_app") else mcp.sse_app()


def test_routes(app):
    for p in ["/", "/report/A", "/report/B", "/evolve", "/upload"]:
        assert _request(app, p)["status"] == 200, p
    assert _request(app, "/report/NOPE")["status"] == 404
    assert json.loads(_request(app, "/api/report/B")["body"])["meta"]["coverage"]["unreadable_pages"] == [1]
    assert _request(app, "/evidence/AUD-A-001_P002.png")["body"] == b"mock-evidence"
    assert _request(app, "/evidence/..%2F..%2FREADME.md")["status"] == 404


def _upload(app, code, name, data, token=web.TOKEN, use_llm="", attachment=None, facility=""):
    fields = {"token": token, "code": code, "use_llm": use_llm, "facility": facility}
    body = "".join(f'--BOUNDARY\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'
                   for k, v in fields.items())
    body += f'--BOUNDARY\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n\r\n'
    payload = body.encode() + data
    if attachment is not None:
        payload += (b'\r\n--BOUNDARY\r\nContent-Disposition: form-data; name="attachment"; '
                    b'filename="spec.pdf"\r\n\r\n' + attachment)
    return _request(app, "/api/upload", payload + b"\r\n--BOUNDARY--\r\n")


def test_upload_preserves_originals_and_requires_opt_in(results, app, monkeypatch):
    from ecoaudit import cli
    calls = []

    def audit(path, code, out, crop, use_llm):
        calls.append((Path(path).read_bytes(), use_llm))
        return {"meta": {"seconds": 0}, "findings": []}

    monkeypatch.setattr(cli, "audit_file", audit)
    monkeypatch.setattr(web, "_llm_on", lambda: True)
    monkeypatch.setattr(web.threading.Thread, "start", lambda self: self.run())
    reports = results.parent / "reports"
    reports.mkdir()
    (reports / "test.txt").write_bytes(b"original")
    assert _upload(app, "A", "test.txt", b"new")["status"] == 409
    assert _upload(app, "X", "test.txt", b"new", token="bad")["status"] == 403
    assert _upload(app, "X", "test.txt", b"")["status"] == 400
    assert _upload(app, "X", "test.pdf", b"not a pdf")["status"] == 400
    assert _upload(app, "X", "test.txt", b"new")["status"] == 200
    assert _upload(app, "Y", "test.txt", b"opt-in", use_llm="yes")["status"] == 200
    assert (reports / "test.txt").read_bytes() == b"original"
    assert calls == [(b"new", False), (b"opt-in", True)]


def test_pending_evidence_cannot_be_selected(monkeypatch):
    from mcp_servers import approval_page
    from ecoaudit.evolve import approval as A
    pending = {"proposal_id": "R", "status": "pending", "card_markdown": "待核实",
               "rules": [{"rule_id": "H1", "verdict": "待验证"}, {"rule_id": "H2", "verdict": "可提交审批"}],
               "created_at": "2026", "kg_version_at_proposal": "KG"}
    monkeypatch.setattr(A, "list_proposals", lambda: [pending])
    html = approval_page.render(None)
    assert 'value="H1" disabled' in html and 'value="H2">' in html
    pending["status"] = "needs_evidence"
    html = approval_page.render(None)
    assert "待补充证据" in html and "/approve/submit" not in html


def test_two_file_upload_and_cross_check(results, app, tmp_path, monkeypatch):
    from examples.demo import generate
    report, spec = tmp_path / "audit.pdf", tmp_path / "sheet.pdf"
    generate(report)
    generate(spec, specification=True)
    monkeypatch.setattr(web.threading.Thread, "start", lambda self: self.run())
    data = report.read_bytes()
    assert _upload(app, "C", report.name, data, attachment=spec.read_bytes())["status"] == 400
    assert _upload(app, "C", report.name, data, attachment=data, facility="DA001")["status"] == 400
    sent = _upload(app, "C", report.name, data, attachment=spec.read_bytes(), facility="DA001")
    assert sent["status"] == 200
    job = json.loads(sent["body"])["job"]
    assert json.loads(_request(app, f"/api/job/{job}")["body"])["state"] == "done"
    comparison = json.loads(_request(app, "/api/report/C")["body"])["comparison"]
    assert comparison["cross"]["status"] == "review"
    assert {c["status"] for c in comparison["scenarios"]} == {"consistent", "review"}
    checks = [c["expected_kg"] for c in comparison["scenarios"]]
    assert sorted(checks) == [1727.4, 4847.4]
    # Same files with a different outlet must not be joined for a balance calculation.
    web._compare(results, "C", spec, "DA999")
    inaccessible = D.report_bundle(results, "C", str)["comparison"]
    assert inaccessible["cross"]["status"] == "insufficient"
    assert not inaccessible["scenarios"]


def _selection(rows, values, facility, basis, sets):
    """Specify the exact evidence values expected for this fixture, with no default picks."""
    selection = {"facility": facility, "basis": basis, "sets": sets, "confirmed": True,
                 "confirmation": "测试假设同一年、相同装置、整批报废，吸附物全部进入废炭，无再生回用或库存变化。"}
    for field, value in values.items():
        row = next(r for r in rows if r["field"] == field and r["selectable"] and r["value"] == value)
        selection[field] = {k: row[k] for k in ("asset_ids", "quote", "value", "unit")}
    return selection


def _calculate(app, code, revision, selection, token=web.TOKEN):
    payload = json.dumps({"revision": revision, "selection": selection}).encode()
    return _request(app, f"/api/report/{code}/supplement", payload, token=token)


def test_manual_evidence_workflow(app, results, tmp_path):
    from examples.demo import run

    run(tmp_path / "reports", results)
    assert _request(app, "/api/report/B/candidates")["status"] == 404
    assert "manualToken" not in _request(app, "/report/B")["body"].decode()
    page = _request(app, "/report/DEMO")["body"].decode()
    assert '"manualApi": "/api/report/DEMO"' in page and web.TOKEN in page
    assert 'id="manual-check" type="checkbox" required>' in page
    assert 'id="manual-go" class="btn pri" disabled' in page
    export(results, tmp_path / "site")
    offline = (tmp_path / "site" / "report-DEMO.html").read_text(encoding="utf-8")
    assert "manualToken" not in offline and "manual-check" not in offline and web.TOKEN not in offline
    for p in ("0", "-1", "1.5", "99"):
        assert _request(app, f"/api/report/DEMO/candidates?page={p}")["status"] == 400
    bundle = json.loads(_request(app, "/api/report/DEMO/candidates")["body"])
    rows, revision = bundle["candidates"], bundle["revision"]
    assert bundle["pages"] == 2
    values = {"fill": "1080", "cycles": "4", "removed": "0.5274", "waste": "4.8474"}
    chosen = _selection(rows, values, "DA001", "total", 1)
    assert _calculate(app, "DEMO", revision, chosen, "bad")["status"] == 403
    for update in ({"confirmed": False}, {"sets": 3}, {"confirmation": ""},
                   {"waste": {**chosen["waste"], "quote": "随意填写的原文"}}):
        bad = _calculate(app, "DEMO", revision, {**chosen, **update})
        assert bad["status"] == 422 and json.loads(bad["body"])["error"]
    resp = _calculate(app, "DEMO", revision, chosen)
    assert resp["status"] == 200
    ok = json.loads(resp["body"])
    assert ok["status"] == "consistent" and ok["expected_kg"] == 4847.4
    assert ok["source_sha256"] == bundle["source_sha256"] and len(ok["source_sha256"]) == 64
    assert {e["page"] for e in ok["evidence"]} == {1}
    other = _selection(rows, {**values, "fill": "300"}, "DA001", "total", 1)
    check = json.loads(_calculate(app, "DEMO", revision, other)["body"])
    assert check["status"] == "review" and check["expected_kg"] == 1727.4
    assert {e["page"] for e in check["evidence"]} == {1, 2}
    source = tmp_path / "reports" / "涂装_演示报告.pdf"
    content = source.read_bytes()
    source.write_bytes(content + b"\n")
    assert _calculate(app, "DEMO", revision, chosen)["status"] == 409
    assert _request(app, "/api/report/DEMO/candidates")["status"] == 409
    source.write_bytes(content)
    # Another import using this code must invalidate any unsent choices.
    with (results / "DEMO_assets.json").open("ab") as f:
        f.write(b"\n")
    assert _calculate(app, "DEMO", revision, chosen)["status"] == 409


@pytest.mark.parametrize(("code", "page", "values", "basis", "sets", "expected"), [
    ("A", 57, {"fill": "1", "cycles": "4", "removed": "0.389", "waste": "4.389"}, "total", 1, 4389),
    ("B", 63, {"fill": "1", "cycles": "5", "removed": "4.949", "waste": "69.949",
               "set_evidence": "13"}, "per_set", 13, 69949),
])
def test_manual_external_reports(app, results, code, page, values, basis, sets, expected):
    from ecoaudit.parser.assets import build_index

    path = os.environ.get(f"ECOAUDIT_HOLDOUT_{code}")
    if not path:
        pytest.skip(f"通过 ECOAUDIT_HOLDOUT_{code} 指定外部留出样本。")
    from ecoaudit.parser.loader import fingerprint
    from shutil import copyfile
    idx = build_index(path, code, [page])
    folder = results.parent / "reports"
    folder.mkdir(exist_ok=True)
    source = folder / idx.source_pdf
    copyfile(path, source)
    idx.source_sha256 = fingerprint(source)
    idx.to_json(results / f"{code}_assets.json")
    result = _request(app, f"/api/report/{code}/candidates?page={page}")
    assert result["status"] == 200
    bundle = json.loads(result["body"])
    rows, revision = bundle["candidates"], bundle["revision"]
    assert {r["page"] for r in rows} == {page}
    selection = _selection(rows, values, "涂装工序活性炭设施组", basis, sets)
    if basis == "per_set":
        assert _calculate(app, code, revision, {**selection, "sets": 2})["status"] == 422
    checked = json.loads(_calculate(app, code, revision, selection)["body"])
    assert checked["status"] == "consistent"
    assert checked["expected_kg"] == checked["reported_kg"] == expected
    assert {e["page"] for e in checked["evidence"]} == {page}
