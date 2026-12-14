"""Score selected positive anchors, not all-field accuracy. This is evaluation-only."""

from decimal import Decimal
from itertools import product
from pathlib import Path
import argparse
import json
import re
import sys
import unicodedata

from phase2_first import sha

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "docs/phase2-samples.json"
UNITS = {
    "fill_kg": "kg",
    "annual_kg": "kg/年",
    "waste_kg_y": "kg/年",
    "trial_kg": "kg",
    "cycle_days": "天",
    "cycle_months": "月",
    "times_per_year": "次/年",
    "removal_kg_y": "kg/年",
}
EQUIPMENT = {
    "P1": [
        ("平板硫化机", 35, 28),
        ("硫化罐", 60, 32),
        ("双螺杆挤出机", 2, 1),
        ("冷喂料挤出机", 7, 5),
        ("脱模机", 5, 2),
        ("开炼机（开炼）", 1, 1),
    ],
    "P2": [
        ("密炼机", 1, 1),
        ("开炼机", 2, 2),
        ("过滤机", 1, 1),
        ("压延机", 1, 1),
        ("出片机", 1, 1),
        ("平板硫化机", 16, 14),
        ("冷水机", 1, 1),
    ],
}


def specs():
    """Tag each selected target with its expected page, unit and local identity."""
    for tag, fill, cycles, removed, waste in [
        ("TA002", 2200, 4, 1132, 9932),
        ("TA003", 1100, 4, 194, 4594),
        ("TA004", 2200, 4, 733, 9533),
        ("TA005", 2200, 9, 2928, 22728),
    ]:
        for f, v in zip(
            ("fill_kg", "times_per_year", "removal_kg_y", "waste_kg_y"), (fill, cycles, removed, waste)
        ):
            yield "P1a", 105, f, v, tag
    for k, page, items in [
        ("P1a", 105, [("waste_kg_y", 46787, "合计")]),
        ("P1b", 27, [("trial_kg", 8610, ""), ("times_per_year", 4, ""), ("waste_kg_y", 34440, "")]),
        (
            "P2a",
            93,
            [
                ("fill_kg", 1500, ""),
                ("times_per_year", 5, ""),
                ("waste_kg_y", 7500, ""),
                ("waste_kg_y", 8621, ""),
            ],
        ),
        ("P2b", 26, [("fill_kg", 1690, ""), ("times_per_year", 4, ""), ("waste_kg_y", 6760, "")]),
        (
            "S1",
            50,
            [
                ("fill_kg", 3437, "整套"),
                ("fill_kg", 1718.5, "单级"),
                ("times_per_year", 4, ""),
                ("annual_kg", 13748, ""),
            ],
        ),
        ("S1", 64, [("waste_kg_y", 15033.2, "")]),
        ("S2", 42, [("fill_kg", 3000, ""), ("cycle_days", 180, "")]),
        ("S2", 49, [("fill_kg", 366, ""), ("cycle_months", 3, ""), ("waste_kg_y", 1830, "")]),
        ("S3", 81, [("waste_kg_y", 9351.24, "合计")]),
    ]:
        for field, value, tag in items:
            yield k, page, field, value, tag
    for process, fill, waste in [
        ("1#厂房", 2000, 4233.52),
        ("3#厂房", 500, 1058.38),
        ("硫化", 2000, 4059.34),
    ]:
        for f, v in [("fill_kg", fill), ("times_per_year", 1), ("waste_kg_y", waste)]:
            yield "S3", 81, f, v, process


def norm(s):
    return re.sub(r"[\s、,，。:]", "", unicodedata.normalize("NFKC", s)).casefold()


def sealed(path):
    assert sha(path) == path.with_suffix(".sha256").read_text().strip(), path
    return json.loads(path.read_text("utf8"))


def main(first, upload):
    old = sealed(first / "first.json")
    new = sealed(upload / "upload.json")
    protocol = sealed(first / "protocol.json")
    receipt = sealed(upload / "receipt.json")
    manifests = {row["sha256"]: row for row in json.loads(SOURCES.read_text("utf8"))}
    keys = {h: m["file"][:-4] for h, m in manifests.items()}
    assert set(keys) == set(protocol["files"])
    reporting = {
        "first_sha256": sha(first / "first.json"),
        "archive_sha256": protocol["archive_sha256"],
        "first_revision": old["revision"],
        "upload_sha256": sha(upload / "upload.json"),
        "seconds_to_upload_and_parse": new["seconds"],
        "http": receipt,
    }
    orig = {keys[d["sha256"]]: d for d in old["documents"]}
    current = {keys[d["sha256"]]: d for d in new["documents"]}
    assert set(orig) == set(current) == set(keys.values())
    owners = {d["code"]: k for k, d in orig.items()}
    groups = {code: p for p in new["projects"] for code in p["codes"]}
    accepted = {(owners[p["left"]], owners[p["right"]]) for p in old["pairs"] if p["joined"]}
    expected = {("P1a", "P1b"), ("P2a", "P2b")}
    trials = set(product([k for k in orig if not k.endswith("b")], ["P1b", "P2b"]))
    after = {(a, b) for a, b in trials if groups[current[a]["code"]] is groups[current[b]["code"]]}
    reporting["pairing"] = {
        key: dict(
            hits=len(g & expected),
            refused_unrelated=len(trials - expected - g),
            missed=sorted(expected - g),
            incorrect=sorted(g - expected),
        )
        for key, g in (("before", accepted), ("after", after))
    }
    reporting["documents"] = {}
    ids = {}
    for k in sorted(orig):
        a, b = orig[k], current[k]
        m = manifests[a["sha256"]]
        assert sha(first / (a["code"] + ".pdf")) == a["sha256"] == b["sha256"]
        for ver, d, folder in (("first", a, first), ("upload", b, upload / "private-intake")):
            (index,) = folder.rglob(d["code"] + ".json")
            assert sha(index) == d["index_sha256"]
            ids[ver, k] = {
                r["asset_id"]: r["page"] for r in json.loads(index.read_text("utf8"))["assets"]
            }
        reporting["documents"][k] = dict(
            pages=a["pages"],
            first_ocr=a["ocr_pages"],
            upload_ocr=b["ocr_pages"],
            first_stage=a["stage"] == m["stage"],
            upload_stage=b["stage"] == m["stage"],
            first_unique_title=len(a["titles"]) == 1
            and norm(next(iter(a["titles"]))) == norm(m["project"]),
            upload_identity=norm(b["company"]) == norm(m["company"])
            and norm(b["project"]) == norm(m["project"]),
            year=b["year"],
            phase=b["phase"],
        )
    # Reuse the *first* immutable indexes without any additional OCR.
    sys.path.insert(0, str(ROOT))
    from ecoaudit.intake import analyse, review
    from ecoaudit.parser.assets import AssetIndex

    indexes = {k: AssetIndex.from_json(first / (d["code"] + ".json")) for k, d in orig.items()}
    fixed = {k: analyse(idx) for k, idx in indexes.items()}
    control, _ = review(list(fixed.values()), lambda code: indexes[owners[code]])
    fixed_groups = {c: p for p in control for c in p["codes"]}
    control_pairs = {
        (a, b) for a, b in trials if fixed_groups[orig[a]["code"]] is fixed_groups[orig[b]["code"]]
    }
    reporting["fixed_index_control"] = dict(
        pairs=len(control_pairs & expected),
        unrelated=len(control_pairs - expected),
        equipment=sum(len(p["equipment"]) for p in control),
    )
    for k in orig:
        ids["control", k] = ids["first", k]
    anchors = []
    for k, page, field, value, tag in specs():
        item = dict(document=k, page=page, field=field, value=value, unit=UNITS[field], tag=tag)
        for ver, d in (("first", orig[k]), ("control", fixed[k]), ("upload", current[k])):
            item[ver] = any(
                f["field"] == field
                and f["page"] == page
                and f["unit"] == UNITS[field]
                and Decimal(str(f["value"])) == Decimal(str(value))
                and (not tag or tag == f["facility"] or tag in f["scope"])
                and not (tag == "合计" and f["facility"])
                and f["ids"]
                and all(aid in ids[ver, k] for aid in f["ids"])
                and any(ids[ver, k][aid] == page for aid in f["ids"])
                for f in d["facts"]
            )
        anchors.append(item)
    reporting["selected_positives"] = dict(
        n=len(anchors),
        first=sum(a["first"] for a in anchors),
        same_index=sum(a["control"] for a in anchors),
        upload=sum(a["upload"] for a in anchors),
    )
    reporting["anchor_details"] = anchors
    reporting["equipment"] = {}
    for k, truth in EQUIPMENT.items():
        p = groups[current[k + "a"]["code"]]
        equipment = p["equipment"]
        for r in equipment:
            assert all(
                r[side + "_ids"] and all(key in ids["upload", k + letter] for key in r[side + "_ids"])
                for side, letter in (("left", "a"), ("right", "b"))
            )
        matches = [
            (name, left, right)
            for name, left, right in truth
            if any(
                norm(r["name"]) == norm(name)
                and r["before"] == left
                and r["after"] == right
                and r["unit"] == "台"
                for r in equipment
            )
        ]
        reporting["equipment"][k] = dict(
            rows=len(equipment),
            selected=len(truth),
            matched=len(matches),
            different=sum(r["before"] != r["after"] for r in equipment),
        )
    if (upload / "step1.json").exists():
        start, middle, last = [sealed(upload / f"step{i}.json") for i in range(1, 4)]
        target = start["projects"][0]
        reporting["followup"] = dict(
            unrelated_did_not_change=all(target in s["projects"] for s in (middle, last)),
            unrelated_unchanged=all(p in new["projects"] for p in last["projects"] if p != target),
            prior_question_kept=start["question"] == new["question"],
            new_equipment_rows=len(groups[target["codes"][0]]["equipment"]),
        )
    return reporting


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("first", type=Path)
    p.add_argument("upload", type=Path)
    p.add_argument("output", type=Path)
    args = p.parse_args()
    report = main(args.first, args.upload)
    with args.output.open("x", encoding="utf8", newline="\n") as fp:
        json.dump(report, fp, ensure_ascii=False, indent=2)
        fp.write("\n")
    print(report["selected_positives"], report["equipment"], report.get("followup"))
