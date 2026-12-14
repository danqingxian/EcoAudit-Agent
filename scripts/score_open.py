"""V9 offline candidate ablation. Run from the repository root with Python -B.

No agent, model, experience profile, review or release is invoked. These are
preselected target matches in an unrestricted enumeration, never top-three
deliveries. The second variant intentionally assumes every admissible unknown
axis means one group. It is an optimistic comparator, not a safe policy.
"""

from collections import Counter
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import re
import sys

sys.dont_write_bytecode = True
REPO = Path.cwd()
sys.path.insert(0, str(REPO))
from ecoaudit.core.domain_registry import digest
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.header_inference import regions, materialize
from ecoaudit.parser.relation_reader import candidates, _operator
from scripts import score_generalization as score

MAIN = ("N1", "N2", "S1", "S2", "H1", "H2", "J1", "J2")
STRESS = ("K1",)
TIME = re.compile(r"(?<!\d)(?:((?:19|20)\d\d)[年./-])?(\d{1,2})[月./-](\d{1,2})日?(?!\d)")
SCI = re.compile(r"(?:×|[xX*])10\^?([+-]\d+)")


def pools(idx):
    """Generate without any annotation or saved reader decisions."""
    base = candidates(idx)
    blocks = regions(idx)
    forced = {}
    for key, bucket in blocks.items():
        labels = bucket[0].labels
        forced[key] = dict(
            readings=list(range(1, len(labels))), summary=len(labels), op=_operator(labels[-1].text)
        )
    extra = materialize(blocks, forced, base)
    score.require(len({r["key"] for r in base + extra}) == len(base) + len(extra))
    return base, blocks, forced, extra


def target(root, case, pdf, expected):
    path = root / "gold" / (case + ".json")
    score.require(score.sha(path) == expected)
    g = score.sealed(path)
    label = g.get("primary_target", g)
    if case in score.SUBJECT:
        t = score.gold(root, case, pdf)
    else:
        # The V9 generalization scorer did not include the guided stress case.
        score.require(case == "K1" and g["case"] == case and g["sha256"] == pdf)
        vals = [score.num(x) for x in label["readings"] + [label["reported"]]]
        t = dict(
            values=vals,
            pages=label["pages"],
            dates=label["dates"],
            unit=score.norm(label["unit"]),
            subject=("DA001", "进口", "非甲烷总烃", "浓度"),
            mean=sum(vals[:-1]) / (len(vals) - 1),
        )
    t["sample_ids"] = label.get("sample_ids", [])
    t["frequency"] = label.get("frequency")
    return t


def physical(idx, key):
    a = idx.get(key)
    score.require(
        a.asset_id == key
        and a.kind in ("GRID", "CELL")
        and a.row
        and a.col
        and a.table
        and a.bbox
        and a.bbox[0] < a.bbox[2]
        and a.bbox[1] < a.bbox[3]
    )
    return a


def trial(idx, candidate):
    cells = [physical(idx, k) for k in candidate["ids"]]
    score.require(len({(c.page, c.table, c.row, c.col) for c in cells}) == len(cells))
    values = [score.num(c.text) for c in cells]
    op = candidate["op"]
    if op == "mean":
        result = sum(values[:-1]) / (len(values) - 1)
    elif op == "sum":
        result = sum(values[:-1])
    elif op == "rate":
        result = values[0] * values[1] / 1000000
    else:
        raise ValueError(op)
    # Independently recover the display precision from the original glyphs.
    half = [
        Fraction(10) ** Decimal(SCI.sub(r"e\1", score.norm(c.text))).as_tuple().exponent / 2 for c in cells
    ]
    limit = half[-1]
    if op == "rate":
        limit += (half[0] * values[1] + half[1] * values[0] + half[0] * half[1]) / 1000000
    score.require(float(limit) == candidate["tolerance"])
    return cells, values, result, abs(values[-1] - result) <= limit


def period_ok(ctx, dates):
    """Check complete date sets at the actual heading anchors, not page-wide text."""
    actual = set()
    for a in ctx:
        for y, m, d in TIME.findall(score.norm(a.text)):
            if not y and "月" not in a.text:
                continue  # a plain decimal is not a date
            actual.add((int(y or 0), int(m), int(d)))
    expected = {tuple(map(int, d.split("-"))) for d in dates}
    return len(actual) == len(expected) and all(
        (year, month, day) in actual or (0, month, day) in actual for year, month, day in expected
    )


def match(idx, c, t, test):
    cells, values, mean, consistent = test
    if (
        not consistent
        or c["op"] != "mean"
        or values != t["values"]
        or mean != t["mean"]
        or score.norm(c["unit"]) != t["unit"]
        or sorted({a.page for a in cells}) != sorted(t["pages"])
    ):
        return False
    ctx = [physical(idx, k) for k in c["context"]]
    source = score.norm((cells[0].table_title or "") + "".join(a.text for a in ctx))
    label = score.norm(c["label"])
    if (
        not score.date_ok(c["label"], t["dates"])
        or not period_ok(ctx, t["dates"])
        or "折算" in label
        or "折算" in source
        or t["unit"] not in source
        or any(key not in label or key not in source for key in t["subject"])
    ):
        return False
    if t["frequency"] and t["frequency"] not in source:
        return False
    if t["sample_ids"] and any(k not in source for k in t["sample_ids"]):
        return False
    return True


def summarize(idx, pool, t):
    rows = []
    consistent = 0
    for n, c in enumerate(pool, 1):
        test = trial(idx, c)
        consistent += test[-1]
        if match(idx, c, t, test):
            rows.append(
                dict(
                    key=c["key"],
                    mode=c["mode"],
                    enumeration_position=n,
                    operands=c["ids"],
                    context=c["context"],
                    dates=t["dates"],
                    mean=str(test[2]),
                    unit=c["unit"],
                )
            )
    return dict(
        candidates=len(pool),
        arithmetic_agreement=consistent,
        arithmetic_difference=len(pool) - consistent,
        candidate_digest=digest(pool),
        target=bool(rows),
        matches=rows,
        modes=dict(Counter(c["mode"] for c in pool)),
    )


def compare_reads(root, case, grid, pdf, base, blocks, forced, extra, selected):
    """Optional paired comparison AFTER both pools are fixed. Never fabricate a missing arm."""
    result = {}
    universe = {c["key"] for c in base + extra}
    for arm in "ABCD":
        path = root / "trial9" / (case + arm) / "reader.json"
        if not path.exists() or not path.with_suffix(".sha256").exists():
            continue
        saved = score.sealed(path)
        (r,) = saved["receipts"]
        score.require(
            saved["arm"] == arm
            and saved["source"] == grid
            and r["sha256"] == pdf
            and r["candidate_digest"] == digest(base)
            and r["region_digest"] == digest(sorted(blocks))
        )
        mapped = materialize(blocks, r["header_plans"], base)
        score.require(digest(mapped) == r["header_digest"] and len(mapped) == r["header_rows"])
        decisions = r["decisions"]
        keys = set(decisions)
        score.require(keys <= {c["key"] for c in base + mapped})
        result[arm] = dict(
            accepted=len(keys),
            calls=r["calls"],
            errors=r["errors"],
            target_source=[decisions[k] for k in sorted(keys & selected)],
            extra_vs_forced=len(keys - universe),
            omitted_vs_forced=len(universe - keys),
            plans_equal_forced=r["header_plans"] == forced if forced else None,
            same_header_rows_as_forced=digest(extra) == r["header_digest"] if forced else None,
        )
    return result


def stress_cells(idx, t):
    """After scoring, locate the labelled samples even if no trial groups were proposed."""
    group = t["sample_ids"]
    if not group:
        return None
    cells = [a for a in idx.assets if a.kind == "GRID" and a.page in t["pages"]]
    samples = [[a for a in cells if score.norm(a.text) == score.norm(k)] for k in group]
    if not all(len(slot) == 1 for slot in samples):
        return []
    axis = [slot[0] for slot in samples]
    if len({(a.page, a.table, a.col) for a in axis}) != 1 or [a.row for a in axis] != list(
        range(axis[0].row, axis[0].row + len(axis))
    ):
        return []
    first, last = axis[0], axis[-1]
    table = {(a.row, a.col): a for a in cells if (a.page, a.table) == (first.page, first.table)}
    summary = table.get((last.row + 1, last.col))
    if not summary or _operator(summary.text) != "mean":
        return []
    anchors = [a for a in cells if a.row == first.row and a.col < first.col and a.table == first.table]
    if t["frequency"] not in [score.norm(a.text) for a in anchors] or not period_ok(anchors, t["dates"]):
        return []
    for (i, j), header in table.items():
        if i >= first.row or t["unit"] not in score.norm(header.text):
            continue
        if not all(x in score.norm(header.text + "".join(a.text for a in anchors)) for x in t["subject"]):
            continue
        seq = [table.get((a.row, j)) for a in axis + [summary]]
        if all(seq) and [score.num(a.text) for a in seq] == t["values"]:
            return [physical(idx, a.asset_id).asset_id for a in seq]
    return []


def inspect(root, case, cfg, pdf, gold):
    folder = root / "grids8" / case
    grid = score.sha(folder / "r1.json")
    if case in MAIN:
        score.require(grid == cfg["grids"][case])
    (doc,) = score.sealed(folder / "r1.json")["documents"]
    code = doc["code"]
    score.require(
        re.fullmatch(r"[A-Za-z0-9_-]+", code)
        and doc["sha256"] == pdf
        and score.sha(folder / (code + ".pdf")) == pdf
    )
    index = folder / (code + ".json")
    score.require(score.sha(index) == doc["index_sha256"])
    idx = AssetIndex.from_json(index)
    score.require(idx.source_sha256 == pdf and idx.project_code == code)
    base, blocks, forced, extra = pools(idx)
    t = target(root, case, pdf, gold)
    ordinary = summarize(idx, base, t)
    ceiling = summarize(idx, base + extra, t)
    selected = {r["key"] for r in ceiling["matches"]}
    saved = compare_reads(root, case, grid, pdf, base, blocks, forced, extra, selected)
    return dict(
        case=case,
        pdf=pdf,
        grid=grid,
        gold=gold,
        unknown_layouts=len(blocks),
        forced_rows=len(extra),
        all_candidates=ordinary,
        forced_axis_ceiling=ceiling,
        observed_reader_only=saved,
        stress_raw_cells_unscored=stress_cells(idx, t),
    )


def report(root):
    cfg = score.sealed(root / "experiment9.json")
    lock = score.sealed(root / "locked.json")
    held = score.sealed(root / "first-lock.json")
    fresh = score.sealed(root / "fresh-lock.json")
    stress = score.sealed(root / "stress-lock.json")
    score.require(stress["freeze"] == score.sha(root / "experiment9.json"))
    for name in (
        "parser/assets",
        "parser/relation_reader",
        "parser/header_inference",
        "parser/evidence_grid",
        "parser/semantic_cells",
        "core/domain_registry",
    ):
        path = "ecoaudit/" + name + ".py"
        score.require(score.sha(REPO / path) == cfg["files"][path])
    pdf = lock["first"] | lock["holdout"] | fresh["pdf"] | {"K1": cfg["reserve"]}
    gold = {
        Path(k).stem: v
        for k, v in (lock["files"] | held).items()
        if k.replace("\\", "/").startswith("gold/")
    }
    gold.update(fresh["gold"], K1=cfg["answer"])
    rows = [inspect(root, key, cfg, pdf[key], gold[key]) for key in MAIN + STRESS]
    totals = {}
    for name, cases in (("regression", MAIN), ("guided_stress", STRESS)):
        members = [r for r in rows if r["case"] in cases]
        totals[name] = dict(
            n=len(members),
            **{
                method: dict(
                    targets=sum(r[method]["target"] for r in members),
                    candidates=sum(r[method]["candidates"] for r in members),
                    arithmetic_difference=sum(r[method]["arithmetic_difference"] for r in members),
                )
                for method in ("all_candidates", "forced_axis_ceiling")
            }
        )
    return dict(
        freeze=stress["freeze"],
        totals=totals,
        rows=rows,
        notes=[
            "No model or knowledge was used to generate either pool.",
            "All candidate rows are tried, irrespective of call or presentation budget.",
            "The forced ceiling assigns the entire unknown axis to its last summary.",
            "This is not a dispatch, final answer, verified finding or top-three score.",
            "A numerical discrepancy is not proof of an error in the source document.",
            "K1 is a separately selected transfer stress test. Missing reader arms are omitted.",
        ],
    )


if __name__ == "__main__":
    print(
        json.dumps(
            report(Path(sys.argv[1] if len(sys.argv) > 1 else "out/p2g")),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )
