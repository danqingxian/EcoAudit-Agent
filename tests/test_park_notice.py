"""Derived checks must be approved separately and remain scoped to this park."""
from copy import deepcopy
from dataclasses import asdict
import json

import pytest

from ecoaudit import park_evolution as park
from ecoaudit.evolve import approval, rules
from ecoaudit.evolve.evidence import run_rule
from ecoaudit.scope import DocumentScope
from scripts.park_notice import WUHAN
from test_approval import kg  # noqa: F401
from test_intake_graph import sample


def examples():
    idx, docs = {}, []
    for i in range(7):
        code = f"U{i}"
        title = ["环境影响报告表", f"项目名称：改造{i}号项目", f"建设单位：企业{i}有限公司"]
        text = ["本项目活性炭填充量为1.5t。", "本项目活性炭填充量为0.23t。"] if not i else [
            "TA001 活性炭装置一次装填量为100kg，每年更换4次。", "TA001 活性炭年用量为400kg/年。"
        ]
        ref, doc = sample(title + text, code)
        if i > 1:
            doc["stage"] = "acceptance"
        idx[code] = ref
        docs.append(doc)
    meta = dict(WUHAN, local_control=dict(sha256=docs[0]["sha256"], project=docs[0]["project"]),
                independent_controls=[docs[1]["sha256"]])
    state = dict(revision=3, documents=docs,
                 projects=[dict(company=d["company"], codes=[d["code"]], audit=dict(key=d["code"])) for d in docs])
    scope = DocumentScope({k: v.source_sha256 for k, v in idx.items()})
    return state, scope, idx, meta


def passed(idx, meta):
    (r,) = rules.propose_hypotheses(meta["quote"], meta)
    result = rules.verify([r], idx["U0"], [idx["U1"]])
    return r, result


def test_derived_check_requires_named_independent_positive():
    _, _, idx, meta = examples()
    candidate, result = passed(idx, meta)
    assert rules.accept(result, candidate.rule_id)[0] == "可提交审批"
    assert candidate.source["project"] != candidate.source["local_control"]["project"]
    for changed in (dict(sha256="0" * 64), dict(project="别家")):
        altered = deepcopy(meta)
        altered["local_control"].update(changed)
        r, v = passed(idx, altered)
        assert rules.accept(v, r.rule_id)[0] == "待验证"
    assert run_rule(candidate, idx["U0"])["status"] == "VIOLATION"
    candidate.source["generator"] = "llm"
    assert run_rule(candidate, idx["U0"])["status"] == "UNKNOWN"


def test_pending_isolation_approval_pagination_and_rollback(kg, monkeypatch):
    state, scope, idx, meta = examples()
    r, v = passed(idx, meta)
    monkeypatch.setattr(park, "PARK_REGISTRY", rules.KDIR)
    rules.save_proposed([r])
    approval.save_proposal(meta, [asdict(r)], {r.rule_id: rules.accept(v, r.rule_id)}, "测试", [])

    def run(**params):
        return park.park_backscan(state, scope, idx.get, park_registry=True, **params)

    assert run()["coverage"]["not_scanned"] == 7
    rec = approval.decide(meta["id"], "approve", "测试", "仅单测", [r.rule_id], None, kg)
    data = run(version=rec["kg_to"])
    assert data["counts"] == {"recheck": 1, "condition_found": 1, "excluded": 5}
    assert data["coverage"]["companies_with_leads"] == 1
    assert data["total"] == 7 and data["next_offset"] == 5
    assert len(data["items"]) == 5 and len(run(offset=5)["items"]) == 2
    assert len(data["company_review"]) == 7
    lead = data["company_review"][0]
    assert lead["pages"] == [4, 5] and "逐箱" in lead["action"]
    assert data["approvals"][0]["record"] == rec["record_id"] and not data["can_approve"]
    assert "local_control" not in json.dumps(data)
    assert run(keyword=meta["quote"])["mode"] == "notice_preview"
    approval.rollback("KG_v0.1", "测试", "回滚")
    assert not run()["items"]
    with pytest.raises(ValueError, match="当前生效版本"):
        run(version=rec["kg_to"])


def test_cannot_reuse_approval_on_another_check(kg, monkeypatch):
    _, _, idx, meta = examples()
    r, v = passed(idx, meta)
    monkeypatch.setattr(park, "PARK_REGISTRY", rules.KDIR)
    rules.save_proposed([r])
    approval.save_proposal(meta, [asdict(r)], {r.rule_id: rules.accept(v, r.rule_id)}, "测试", [])
    approval.decide(meta["id"], "approve", "测试", "仅单测", [r.rule_id], None, kg)
    entries = rules.active_rules()
    entries[0]["statement"] = "伪造"
    rules.write_json(rules.RULE_DIR / "active.json", entries)
    with pytest.raises(ValueError, match="审批"):
        park._published()


def test_no_partial_read_or_relabelled_stage_as_park_problem():
    _, _, idx, meta = examples()
    r, _ = passed(idx, meta)
    idx["U0"].n_pages += 1
    assert run_rule(r, idx["U0"])["status"] == "UNKNOWN"
    item = park._condition(idx["U0"], "procurement", asdict(r), True, False)
    assert item["status"] == "excluded" and not item["evidence"]
