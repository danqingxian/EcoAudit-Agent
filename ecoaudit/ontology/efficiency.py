"""Paired, end-to-end human trials. Proposal counts are not time measurements."""
from __future__ import annotations


def compare_effort(trials: list[dict]) -> dict:
    """Compare matched task/reviewer runs only after independent outcome verification.

    Each input row covers the entire task including discovery, correction and review.
    Gold and result are sorted-set digests of (relation, endpoints, evidence) produced
    by the evaluator. Record both orders in a study to limit familiarization bias.
    """
    pairs = {}
    for t in trials:
        key = (t["task"], t["reviewer"])
        arm = t["arm"]
        if (arm not in ("manual", "assisted") or not all(key) or not t["gold"] or not t["result"]
                or any(type(t[k]) is not int or t[k] < 0 for k in ("elapsed_ms", "clicks"))
                or not t["elapsed_ms"] or arm in pairs.setdefault(key, {})):
            raise ValueError("任务、复核人、试验组或实测数据无效")
        pairs[key][arm] = t
    usable = []
    incomplete = mismatched = 0
    for pair in pairs.values():
        if len(pair) != 2:
            incomplete += 1
        elif len({r[k] for r in pair.values() for k in ("gold","result")}) != 1:
            mismatched += 1
        else:
            usable.append(pair)
    totals = {arm: {k: sum(p[arm][k] for p in usable) for k in ("elapsed_ms", "clicks")}
              for arm in ("manual", "assisted")}
    baseline, actual = totals["manual"], totals["assisted"]
    savings = {k: round(1-actual[k]/v,6) if v else None for k,v in baseline.items()}
    return dict(pairs=len(usable), incomplete=incomplete, outcome_mismatches=mismatched,
                totals=totals if usable else None, savings_fraction=savings if usable else None)
