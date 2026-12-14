"""A process name can anchor an addition without inventing an outlet code."""

import pytest

from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.semantic_cells import enrich


class Reader:
    def __init__(self, pointers):
        self.pointers = pointers

    def chat_json(self, system, user):
        return {"choices": [
            dict(field=field, value_id=f"R2C{c}", header_id=f"R1C{c}",
                 **self.pointers)
            for c, field in enumerate(("cycles", "waste_kg_y", "fill_kg"), 2)
        ]}


def evaluate(tmp_path, *, caption="活性炭新增量", second="烘干治理设施", sibling="风量",
             pointers=None):
    path = tmp_path / "fixture"
    path.write_text("test", encoding="utf8")
    idx = AssetIndex("TEST", path.name, 1)
    idx.source_sha256 = fingerprint(path)
    idx.add(Asset("title", 1, "TBL", caption, [], "table", row=0))
    for r, row in enumerate((
        ["废气治理设施", "年新增更换次数（次）", "废活性炭产生量t/a", "活性炭装填量kg", sibling],
        ["混炼治理设施", "6", "2.8", "375", "3000"],
        [second, "2", "0.5", "100", "5000"],
    ), 1):
        for col, text in enumerate(row, 1):
            idx.add(Asset(f"{r}_{col}", 1, "CELL", text, [], "table", row=r, col=col))
    doc = dict(stage="eia", code="TEST", sha256=idx.source_sha256, facts=[])
    return enrich(idx, path, Reader(pointers or dict(label_id="R2C1")), doc)


def test_process_label_and_increment_persist_with_the_original_evidence(tmp_path):
    result = evaluate(tmp_path)
    assert {f["field"]: f["value"] for f in result["facts"]} == {
        "times_per_year": 6, "waste_kg_y": 2800, "fill_kg": 375,
    }
    for f in result["facts"]:
        assert f["scope"].startswith("混炼治理设施（新增） · ")
        assert not f["facility"] and not f.get("outlet")
        assert {"title", "1_1", "2_1", "1_2"}.issubset(f["ids"])


@pytest.mark.parametrize("options", [
    {"caption": "活性炭情况"},
    {"caption": "现有与新增活性炭"},
    {"sibling": "建成后全厂用量"},
    {"second": "混炼治理设施"},
    {"pointers": dict(label_id="R3C1")},
    {"pointers": dict(facility_id="R2C1")},
])
def test_wrong_pointer_or_mixed_scope_cannot_release_an_addition(tmp_path, options):
    assert not evaluate(tmp_path, **options)["facts"]
