"""Blind columns may point at cells, never provide the facts being compared."""

from hashlib import sha256
import json

import pytest
from starlette.testclient import TestClient

from ecoaudit.intake import analyse
from ecoaudit.ontology.intake_graph import compile_review
from ecoaudit.parser.assets import Asset, AssetIndex
from ecoaudit.parser.table_learning import discover, observations, vocabulary, validate_profile, digest
from ecoaudit.review_gate import _arithmetic
from ecoaudit.studio.intake import application
from ecoaudit.studio.review_request import endpoint
from scripts.park_learning import sealed
from scripts.phase2_first import seal

WASTE = dict(kind="waste", name="R2C1", generated="R1C3", disposed="R1C4")
HEAD = ["固体名称", "预计产生量(t/a)", "一阶段产生量(t/a)", "处置量(t/a)"]
DATA = ["废油桶", "12", "0.032", "0.032"]


class Reader:
    def __init__(self, choice=WASTE):
        self.choice = choice

    def chat_json(self, system, user):
        assert "choices" in system and "R1C1" in json.loads(user)
        return {"choices": [self.choice]}


def table(tmp_path, headers=HEAD, values=DATA, *, extra=None, note="", stage="acceptance", tag="AAA"):
    path = tmp_path / (tag + ".pdf")
    path.write_bytes(tag.encode())
    idx = AssetIndex(tag, str(path), 1, source_sha256=sha256(path.read_bytes()).hexdigest())
    for r, arr in enumerate([headers, values] + ([extra] if extra else []), 1):
        for c, value in enumerate(arr, 1):
            idx.add(
                Asset(
                    f"{tag}_P001_TBL2-1_R{r}C{c}", 1, "CELL", value, [0, 0, 1, 1], table="2-1", row=r, col=c
                )
            )
    if note:
        idx.add(Asset(f"{tag}_P001_TBL2-1_R20", 1, "TBL", note, [0, 0, 1, 1], table="2-1"))
    d = analyse(idx)
    d.update(stage=stage, code=tag, sha256=idx.source_sha256)
    return idx, path, d


def learn(tmp_path):
    idx, path, d = table(tmp_path)
    assert discover(idx, path, d, Reader())["rows"] == 1
    return vocabulary(d)


def test_training_data_does_not_move_between_enterprises(tmp_path):
    profile = learn(tmp_path)
    assert profile["entries"] == [
        dict(kind="waste", aliases=dict(name="固体名称", generated="产生量", disposed="处置量"))
    ]
    idx, path, d = table(
        tmp_path,
        ["排放量(t/a)", "处置量(kg/a)", "固废名称", "实际产生量(t/a)"],
        ["0", "225", "废油桶", "0.225"],
        tag="SECOND",
    )
    assert not list(observations(d, idx))
    assert discover(idx, path, d)["rows"] == 0
    result = discover(idx, path, d, preview=profile, expected=profile["version"])
    assert result["calls"] == 0 and result["reused"] == 1
    obs = list(observations(d, idx))
    assert [r["value"] for r in obs] == [225, 225]
    assert all(i.startswith("SECOND_") for r in obs for i in r["ids"])
    _, rep = compile_review([d], {"SECOND": idx})
    assert [x["status"] for x in rep["checks"] if x["kind"] == "waste_columns"] == ["consistent"]


@pytest.mark.parametrize(
    "patch",
    [
        {"value": 1},
        {"generated": "R1C2"},
        {"disposed": "R1C3"},
        {"generated": "R2C3"},
        {"name": "R2C2"},
        {"generated": "R99C3"},
        {"disposed": ["R1C4"]},
        {"kind": "charge"},
    ],
)
def test_untrusted_model_never_supplies_a_value(tmp_path, patch):
    idx, path, d = table(tmp_path)
    assert not discover(idx, path, d, Reader(dict(WASTE, **patch)))["accepted"]


@pytest.mark.parametrize(
    "title",
    [
        "设计产生量(t/a)",
        "预估产生量(t/a)",
        "月产生量(t/月)",
        "产生量(%)",
        "上年产生量(t/a)",
        "产生量(吨)",
        "产生量(t/d)",
        "产生量(kg/m³)",
        "产生量(t/a)或(kg/a)",
    ],
)
def test_reject_wrong_units_and_scope(tmp_path, title):
    idx, path, d = table(tmp_path, [*HEAD[:2], title, HEAD[-1]])
    assert not discover(idx, path, d, Reader())["accepted"]


def test_conflicting_columns_and_duplicate_labels(tmp_path):
    for head, values, extra in [(HEAD + ["二阶段产生量(t/a)"], DATA + ["2"], None), (HEAD, DATA, DATA)]:
        idx, path, d = table(tmp_path, head, values, extra=extra)
        assert not discover(idx, path, d, Reader())["rows"]


def test_unequal_waste_needs_inventory_not_violation(tmp_path):
    idx, path, d = table(tmp_path, values=DATA[:-1] + ["0.001"])
    discover(idx, path, d, Reader())
    _, rep = compile_review([d], {"AAA": idx})
    check = next(x for x in rep["checks"] if x["kind"] == "waste_columns")
    assert check["status"] == "needs_evidence" and not rep["diagnostics"]
    assert "库存" in check["text"] and _arithmetic(check)


def test_pinned_note_and_stock(tmp_path):
    profile = learn(tmp_path)
    for note in ("", "注*：2023.02~2022.11的统计量", "注*：2023.02~2023.11的统计量"):
        idx, path, d = table(
            tmp_path,
            ["固废名称", "实际产生量*(t)", "实际处置量*(t)", "暂存量*(kg)"],
            ["废木材", "0.7", "0.45", "250"],
            note=note,
            tag="BBB",
        )
        result = discover(idx, path, d, preview=profile, expected=profile["version"])
        if "2023.11" not in note:
            assert not result["rows"]
            continue
        assert result["rows"] == 1
        _, rep = compile_review([d], {"BBB": idx})
        check = next(x for x in rep["checks"] if x["kind"] == "waste_stock")
        assert all(e["unit"] == "kg" and any(x.endswith("_R20") for x in e["ids"]) for e in check["evidence"])
        assert "700 kg" in check["text"] and _arithmetic(check) and "kg/年" not in check["text"]


@pytest.mark.parametrize("handled,count", [("2.5", 1), ("30", 0), ("0", 0), ("—", 0)])
def test_annualized_not_an_emission_calculation(tmp_path, handled, count):
    idx, path, d = table(
        tmp_path,
        ["固废名称", "监测月产生量(t/月)", "折算年产生量(t/a)", "处理处置量(t/a)"],
        ["废铜", "2.5", "30", handled],
    )
    client = Reader(
        dict(kind="annualized", name="R2C1", monthly="R1C2", projected="R1C3", year_handled="R1C4")
    )
    discover(idx, path, d, client)
    _, rep = compile_review([d], {"AAA": idx})
    rows = [x for x in rep["checks"] if x["kind"] == "period_question"]
    assert len(rows) == count
    if rows:
        assert _arithmetic(rows[0]) and rows[0]["status"] == "needs_evidence"
        rows[0]["evidence"][1]["value"] = 125
        assert not _arithmetic(rows[0])


@pytest.mark.parametrize("times", ["1", "2.5", "0", "367"])
def test_box_charge_is_not_a_waste_total(tmp_path, times):
    idx, path, d = table(
        tmp_path,
        ["设施", "单次装填量(t)", "年更换次数(次)", "年使用量(kg/a)", "废活性炭产生量(t/a)"],
        ["一级炭箱", "0.25", times, "250", "0.29"],
        stage="eia",
    )
    pointer = dict(kind="charge", name="R2C1", fill="R1C2", times="R1C3", annual="R1C4")
    assert discover(idx, path, d, Reader(pointer))["rows"] == int(times == "1")
    assert not discover(idx, path, d, Reader(dict(pointer, annual="R1C5")))["rows"]


def test_refuse_version_drift(tmp_path):
    profile = learn(tmp_path)
    idx, path, d = table(tmp_path)
    with pytest.raises(ValueError):
        discover(idx, path, d, preview=profile, expected="0" * 64)
    for changed in ({"companies": []}, {"entries": [{}]}, {"entries": [None]}):
        body = dict(schema="column-v1", entries=[]) | changed
        with pytest.raises(ValueError):
            validate_profile(dict(body, version=digest(body)), digest(body))
    discover(idx, path, d, Reader())
    d["column_maps"][0]["sha256"] = "x"
    with pytest.raises(ValueError):
        list(observations(d, idx))
    path.write_bytes(b"other")
    with pytest.raises(ValueError):
        discover(idx, path, d, Reader())


def test_local_trial_not_a_production_approval(tmp_path):
    profile = learn(tmp_path)
    with TestClient(application(tmp_path, trial=(profile, profile["version"]))) as c:
        assert profile["version"][:10] in c.get("/intake").text
        res = c.post("/api/intake", data={"model": "nexent", "trial": "on"}, headers={"X-Intake": "1"})
        assert res.status_code == 400
    with TestClient(application(tmp_path)) as c:
        assert 'id="trialRow" hidden' in c.get("/intake").text
        assert c.post("/api/intake", data={"trial": "on"}, headers={"X-Intake": "1"}).status_code == 400
    with pytest.raises(ValueError):
        with endpoint(tmp_path / "missing", port=8916):
            pass


def test_cannot_overwrite_or_replay_tampered_file(tmp_path):
    p = tmp_path / "profile.json"
    seal(p, learn(tmp_path))
    assert sealed(p)["entries"]
    with pytest.raises(FileExistsError):
        seal(p, {})
    p.write_text("{}")
    with pytest.raises(ValueError):
        sealed(p)
