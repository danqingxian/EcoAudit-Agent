"""Small fixtures only. No vault, external provider, or mutable first-run records."""
import json
from pathlib import Path

import pytest

from ecoaudit.ontology import mining
from ecoaudit.parser.assets import Asset, AssetIndex
from scripts import holdout_ablation as ablation
from scripts import holdout_freeze as freeze
from scripts import holdout_equipment_gate as gate
from scripts import holdout_report as publish
from scripts import holdout_router as router


def test_receipt_cannot_be_overwritten_and_detects_tampering(tmp_path):
    first = tmp_path / "first"
    first.mkdir()
    plan = freeze.dump_once(first / "plan.json", {"trial": 1})
    target = tmp_path / "holdout_first_shot.json"
    trial = dict(plan_sha256=plan, revision=freeze.REV)
    digest = freeze.dump_once(target, trial)
    freeze.dump_once(first / "receipt.json", dict(plan=plan, sha256=digest))
    assert ablation.sealed(tmp_path) == trial
    with pytest.raises(FileExistsError):
        freeze.dump_once(target, dict(trial, revision="altered"))
    target.write_text("{}", "utf8")
    with pytest.raises(ValueError, match="drift"):
        ablation.sealed(tmp_path)


def test_manifest_filters_but_preserves_same_stage_and_checks_every_byte(tmp_path, monkeypatch):
    records = [dict(file="M1_training.pdf")]
    for i, n in enumerate([2, 2, 2, 2, 1, 1, 1], 1):
        for j in range(n):
            path = tmp_path / f"H{i}_{j}.pdf"
            path.write_bytes(bytes([i, j]))
            records.append(dict(file=path.name, sha256=freeze.sha(path), bytes=2))
    manifest = tmp_path / "frozen_manifest_sha256.json"
    digest = freeze.dump_once(manifest, records)
    monkeypatch.setattr(freeze, "MANIFEST", digest)
    sources = freeze.check_sources(tmp_path)
    assert len(sources) == 11 and all(k.startswith("H") for k in sources)
    assert sources["H4A"]["stage"] == sources["H4B"]["stage"] == "acceptance"
    path.write_bytes(b"XX")
    with pytest.raises(ValueError, match="source drift"):
        freeze.check_sources(tmp_path)
    manifest.write_text("[]", "utf8")
    with pytest.raises(ValueError, match="manifest drift"):
        freeze.check_sources(tmp_path)


def index():
    rows = [
        ("TXT", "TXT_L01", "喷涂废气处理设施"),
        ("TXT", "TXT_L02", "焊接烟尘处理设施"),
        ("TXT", "TXT_L03", "抛光粉尘处理设备"),
        ("TXT", "TXT_L04", "联系电话仅供备案"),
        ("ROW", "TBL1_ROW01", "装填质量千克"),
        ("CELL", "TBL1_CELL01", "装填质量"),
        ("TXT", "OCR_L03", "涂料成分检测"),
        ("TBL", "TBL1_CAP", "主要设备清单"),
    ]
    return AssetIndex("TEST", "report.pdf", 1, [
        Asset("TEST_P001_" + suffix, 1, kind, text, [1, 1, 4, 4])
        for kind, suffix, text in rows], "fingerprint")


def test_control_view_drops_ocr_and_structure_preserves_source():
    idx = index()
    native = ablation.control(idx)
    assert native.source_sha256 == idx.source_sha256
    assert len(idx.assets) == 8 and len(native.assets) == 5
    assert not native.exists("TEST_P001_OCR_L03")
    assert {a.kind for a in native.assets} == {"TXT", "TBL"}


def test_control_sample_repeatable_equal_budget_and_no_contact_or_duplicate():
    idx = index()
    design = [idx.assets[:2], idx.assets[2:3]]
    picks = router.control_sample(idx, design, mining, 81)
    assert picks == router.control_sample(idx, design, mining, 81)
    assert [len(c) for c in picks] == [2, 1]
    assert len({a.asset_id for c in picks for a in c}) == 3
    assert all(a.kind == "TXT" and "电话" not in a.text for c in picks for a in c)


def test_model_loader_refuses_holdouts_before_access():
    with pytest.raises(ValueError, match="Development"):
        router.development_docs("H1")


def test_no_gate_attempt_is_not_counted_as_pass():
    without = ablation.final(dict(errors={"analysis": "example"}))
    assert not without["eligible"] and not without["verified"] and not without["graph"]
    denied = ablation.final(dict(graph={}, gate={"passed": False}))
    assert denied["eligible"] and not denied["verified"]


def test_pair_summary_drops_error_and_asset_text():
    row = dict(native=dict(inventory=3, source="sensitive", distinct=[["raw label"]]),
               layout=dict(inventory=5), errors=dict(semantic=dict(message="private")),
               full=ablation.final({"errors": {"analysis": "private"}}))
    public = publish.counts(row)
    assert public["semantic"] is None and public["native"] == {"inventory": 3}
    assert not any(w in json.dumps(public) for w in ("raw", "sensitive", "private", "blocked_by"))


def test_router_comparison_rejects_unmatched_sampling_and_model_failures(tmp_path):
    for project in ("A", "G"):
        for arm in ("random", "residual"):
            data = dict(arm=arm, prefix=project, revision=freeze.REV, completed=2, budget=1,
                        seed=81, sources={"x": "sha"}, samples={"x": [["a"], ["b"]]},
                        logs=[dict(n=1, chars=123)] * 2, snapshot="v",
                        stats=dict(llm_calls=2, llm_errors=0, rule_only=0, net_new=0, llm_returned=0,
                                   llm_rejected=0, duplicates=0, routing={}))
            path = tmp_path / f"{project}-{arm}.json"
            freeze.dump_once(path, data)
    assert ablation.router_report(tmp_path)["A"]["random"]["assets"] == 2
    path.write_text(json.dumps(dict(data, seed=123)), "utf8")
    with pytest.raises(ValueError, match="sampling"):
        ablation.router_report(tmp_path)
    data["stats"]["llm_errors"] = 1
    path.write_text(json.dumps(data), "utf8")
    with pytest.raises(ValueError, match="incomplete"):
        ablation.router_report(tmp_path)


def test_equipment_probe_never_infers_a_missing_quantity_cell():
    idx = index()
    assert gate.claim({"eia": {"quantity_id": None}}, {"eia": idx}, {}) is None


def test_equipment_probe_preserves_original_unit_mismatches():
    docs, row = {}, {}
    for key, stage, number, unit in (("eia", "eia", 10, "台/套"), ("spec", "acceptance", 9, "台")):
        idx = index()
        asset = idx.assets[5]
        asset.text = str(number)
        docs[stage] = idx
        row[key] = dict(quantity_id=asset.asset_id, value=number, name="测试设备", unit=unit)
    result = gate.claim(row, docs, {})
    assert result["calculation"]["result"] == -1
    assert [e["unit"] for e in result["evidence"]] == ["台/套", "台"]
    assert [e["quote"] for e in result["evidence"]] == ["10", "9"]


def test_published_record_preserves_frozen_harness_and_counts():
    doc = Path(__file__).resolve().parents[1] / "docs/day11-12-blindtest.json"
    report = ablation.load_json(doc)
    assert report["revision"] == freeze.REV
    assert report["harness_sha256"] == freeze.sha(Path(freeze.__file__))
    assert len({r["sha256"] for r in report["first"].values()}) == 11
    for code, row in report["first"].items():
        coverage = report["holdout"][code]["layout"]["page_coverage"]
        assert row["readable"] == (2 * coverage >= row["pages"])
    for trial in report["router"].values():
        assert trial["submitted"] == trial["rejected"] + trial["duplicates"] + trial["added"]
    assert set(report["blind_pairs"]) == {"H1", "H2", "H3"}
    assert all(not r["full"]["eligible"] for r in report["blind_pairs"].values())
    assert report["regression_pairs"]["A"]["full"]["bad_result_rejected"]
    equipment = report["equipment_gate"]
    assert sum(r["attempted"] + r["missing_cell"] for r in equipment.values()) == 156
    assert sum(r["passed"] for r in equipment.values()) == 0
