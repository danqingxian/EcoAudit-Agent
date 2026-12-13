"""The scorer must count abstentions, extra alerts, duplicate names and bad citations."""
from copy import deepcopy

import pytest

from scripts.evaluate_equipment import score


LABELS = [dict(name="风机（4×3）", expected="different", eia=[2, "台", 10], spec=[0, "台", 3]),
          dict(name="水泵", expected="insufficient", eia=[1, "台", 10], spec=None)]
ROW = dict(name="风机(4*3)", status="different",
           eia=dict(name="风机(4*3)", value=2, unit="台", page=10, ids=["A"]),
           spec=dict(name="风机(4*3)", value=0, unit="台", page=3, ids=["B"]))


def test_document_refusal_does_not_get_credit_for_missing_equipment():
    stats = score(LABELS, {"rows": []})
    assert (stats["strict"], stats["comparable"], stats["correctly_deferred"]) == (0, 1, 0)
    assert len(stats["not_matched"]) == 2


def test_match_and_deferred_are_separate():
    stats = score(LABELS, {"rows": [ROW, dict(name="水泵", status="insufficient")]})
    assert stats["strict"] == stats["detected"] == stats["correctly_deferred"] == 1
    assert stats["false_alerts"] == 0


@pytest.mark.parametrize("bad", [dict(name="电机"), dict(page=9), dict(unit="套"), dict(value=3), dict(ids=[])])
def test_value_and_both_citations_required(bad):
    row = deepcopy(ROW)
    row["eia"].update(bad)
    stats = score(LABELS, {"rows": [row]})
    assert stats["strict"] == stats["detected"] == 0
    assert stats["covered"] == stats["false_alerts"] == 1


def test_duplicate_and_extra_rows():
    stats = score(LABELS, {"rows": [ROW, ROW, dict(name="其他", status="different")]})
    assert stats["strict"] == 0 and stats["ambiguous"] == [LABELS[0]["name"]]
    assert stats["extra"] == ["其他"] and stats["false_alerts"] == 3
