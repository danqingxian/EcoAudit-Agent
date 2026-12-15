"""Contract tests for park release, grounded retrieval and conditional engineering advice."""

from fractions import Fraction
import hashlib
from types import SimpleNamespace

import pytest

from ecoaudit.reason.ledger import Ledger
from ecoaudit.reason.park_remedy import _basis, _compare
from scripts.park_standards import CORPUS, lookup, native_links
from scripts.phase2_nexent import config
from scripts.verify_park_cases import load as load_sealed


def test_private_trace_digest_checked_before_redaction(tmp_path):
    path = tmp_path / "trace.json"
    path.write_bytes(b"{}")
    path.with_suffix(".sha256").write_text(hashlib.sha256(path.read_bytes()).hexdigest(), "ascii")
    assert load_sealed(path)[0] == {}
    path.write_bytes(b'{"status":"completed"}')
    with pytest.raises(ValueError):
        load_sealed(path)


def test_upgrade_preserves_previous_role_and_kb_bindings():
    original = config(1, {}, routing=9)
    latest = config(1, {}, routing=11, park_knowledge_id=2)
    assert original == {k: latest[k] for k in original}
    assert "park_knowledge_id" not in original
    assert latest["verified"].keys() == latest["decisions"].keys()
    assert "knowledge_base_search" in latest["verified"]["eco_review_standard"]
    assert "review_repair" in latest["verified"]["eco_review_ledger"]
    with pytest.raises(ValueError):
        config(1, {}, routing=11, park_knowledge_id=1)


def test_report_mention_only_selects_query():
    row = SimpleNamespace(text="颗粒物依据 GB 16297 表2", kind="ROW", page=6, asset_id="ref")
    idx = SimpleNamespace(project_code="NEW", assets=[row])
    hint = lookup({"audit": {"references": ["resin"]}}, {"NEW": idx}, "GB16297呢")
    assert hint["topic"] == "gb_16297" and hint["citation"]["page"] == 6
    assert "不能定性" in hint["instruction"]


def _retrieval():
    filename = "gb_27632.txt"
    body = (CORPUS / filename).read_text("utf8")
    sha = hashlib.sha256("".join(body.split()).encode()).hexdigest()
    data = dict(
        key="P", lookup=dict(topic="gb_27632"), findings=[dict(id="F1")], reference_by_id={"F1": "rubber"}
    )
    tool = dict(name="review_standards", args=dict(project="P"), data=data, success=True)
    trace = dict(
        standard_ref="s",
        tools=[tool, tool],
        events=[
            dict(type="subagent_start", ref="s", invocation=2),
            dict(type="tool", invocation=2, name=tool["name"], args=dict(project="P")),
            dict(type="tool", invocation=2, name="knowledge_base_search", args=dict(query="橡胶")),
            dict(type="search_content", invocation=2, matches=[dict(filename=filename, sha256=sha)]),
        ],
    )
    proof = dict(
        project="P",
        id="F1",
        checks=dict(version=True, quote=True, scope=True, calculation=True, standard=True),
    )
    return trace, proof


def test_reference_deduplicated_and_scoped_to_verified_finding():
    trace, proof = _retrieval()
    (item,) = native_links(trace, [proof])
    assert item["matched_findings"] == ["F1"] and item["legal_determination"] is None
    for key in proof["checks"]:
        assert not native_links(trace, [{**proof, "checks": {**proof["checks"], key: None}}])[0][
            "matched_findings"
        ]


@pytest.mark.parametrize("invalid", ["project", "invocation", "sha256", "filename", "query", "ref"])
def test_native_reference_does_not_accept_unrelated_snippets(invalid):
    trace, proof = _retrieval()
    start, scope, tool, hit = trace["events"]
    targets = dict(
        project=scope["args"],
        invocation=hit,
        sha256=hit["matches"][0],
        filename=hit["matches"][0],
        query=tool["args"],
        ref=start,
    )
    targets[invalid][invalid] = ""
    assert not native_links(trace, [proof])


def _item(text):
    return SimpleNamespace(kind="ROW", text=text, page=15)


def test_no_borrowed_carbon_conversion_or_equipment():
    text = "100kgVOCs需1吨活性炭。TA010每年更换3次不能满足"
    idx = SimpleNamespace(assets=[_item(text)])
    assert _basis(idx, "TA010", 15)[:2] == (Fraction(1, 10), 3)
    assert not _basis(idx, "TA010", 14)
    assert not _basis(idx, "TA011", 15)
    for prefix in ("TA020和", "假设", "参考值"):
        assert not _basis(SimpleNamespace(assets=[_item(prefix + text)]), "TA010", 15)
    idx.assets.append(_item(text.replace("100kg", "150kg")))
    assert not _basis(idx, "TA010", 15)


@pytest.mark.parametrize("target, minimum", [(2928, 4880), (2928.1, 4881), (3500, None), (1250, None)])
def test_locked_facts_sizing_lower_bound_and_no_unfounded_plan(target, minimum):
    ledger = Ledger()
    for key, unit, value in [("m", "kg", 2200), ("n", "次/年", 9), ("r", "kg/年", target)]:
        ledger.var(key, key, unit)
        ledger.observe(key, value, key + "-claim", 10, "table")
    old = {c.id: c.value for c in ledger.claims.values()}
    out = _compare(ledger, {key: key for key in "mnr"}, Fraction(3, 20), 4, 9)
    assert {c.id: c.value for c in ledger.claims.values()} == old
    if minimum is None:
        assert out is None
    else:
        assert out["verified"] and out["min_fill"] == minimum
        assert out["annual"] == 19800 and out["capacity"] == 2970
        assert out["waste"] == 19800 + target and out["shortage"] == pytest.approx(target - 1320)
