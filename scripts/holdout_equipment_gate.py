"""Post-lock, separate endpoint: recheck *all* labelled-pair equipment predictions."""
from collections import Counter
from copy import deepcopy
from decimal import Decimal

if __package__:
    from .holdout_freeze import OUT, REPO, activate, frozen, sha, dump_once
    from .holdout_ablation import sealed, load_json
else:
    from holdout_freeze import OUT, REPO, activate, frozen, sha, dump_once
    from holdout_ablation import sealed, load_json


def claim(row, docs, context):
    evidence = []
    for key, stage in (("eia", "eia"), ("spec", "acceptance")):
        side, idx = row[key], docs[stage]
        asset = idx.get(side["quantity_id"])
        if not asset:
            # A merged or inferred count has no single original cell.
            return None
        evidence.append(dict(project_code=idx.project_code, asset_id=asset.asset_id, quote=asset.text,
                             field="equipment_count", name=side["name"], value=side["value"],
                             unit=side["unit"], sha256=idx.source_sha256))
    diff = Decimal(str(evidence[1]["value"])) - Decimal(str(evidence[0]["value"]))
    condition = {k: context.get(k) for k in ("region", "industry", "medium", "as_of")}
    # Same conditional screening convention as the frozen v2 evidence endpoint.
    condition["sector_list"] = False
    return dict(domain_id="eco_eia", comparison_scope="project", evidence=evidence,
                calculation=dict(expression="e1 - e0", result=float(diff), unit=evidence[0]["unit"]),
                standard_reference="环办环评函〔2020〕688号 第6条", standard_context=condition)


def assess(docs, paths, graph_ok):
    from ecoaudit.tracer import check_finding
    from ecoaudit.equipment import compare_equipment
    from ecoaudit.ontology.graph_store import build_graph
    from ecoaudit.reason.major_change import assess_major_change
    indices = {idx.project_code: idx for idx in docs.values()}
    rows = compare_equipment(docs["eia"], docs["acceptance"])["rows"]
    context = assess_major_change(build_graph(docs))["legal"].get("context", {}) if graph_ok else {}
    results, missing = [], 0
    for row in rows:
        if row["status"] not in ("different", "consistent"):
            continue
        finding = claim(row, docs, context)
        if finding is None:
            missing += 1
            continue
        decision = check_finding(finding, indices=indices, originals=paths)
        result = dict(status=row["status"], checks=decision["checks"], passed=decision["passed"],
                      evidence=[e["asset_id"] for e in finding["evidence"]], errors=decision["errors"])
        if decision["passed"]:
            if not graph_ok:
                raise ValueError("Inconsistent identity checks")
            wrong = deepcopy(finding)
            wrong["calculation"]["result"] += 1
            probe = check_finding(wrong, indices=indices, originals=paths)
            result["wrong_rejected"] = not probe["passed"] and not probe["checks"]["calculation"]
        results.append(result)
    return dict(input_rows=len(rows), missing_cell=missing, attempted=len(results), results=results)


def totals(data):
    counter = Counter()
    for row in data["results"]:
        counter.update({k: int(v) for k, v in row["checks"].items()})
    return dict(input_rows=data["input_rows"], missing_cell=data["missing_cell"], attempted=data["attempted"],
                passed=sum(r["passed"] for r in data["results"]),
                incorrect_rejected=sum(r.get("wrong_rejected", False) for r in data["results"]),
                passing_checks=dict(counter))


def main():
    archive = OUT / "frozen-81da67d"
    if frozen(archive) != sealed(OUT)["archive_sha256"]:
        raise ValueError("Revision drift")
    activate(archive)
    from ecoaudit.parser.assets import AssetIndex
    paired = load_json(OUT / "ablation.json")["regression_pairs"]
    reports = {}
    for item in load_json(archive / "docs/paired-samples.json"):
        prefix = item["code"]
        docs, paths = {}, {}
        for stage, key in (("eia", "eia"), ("acceptance", "spec")):
            code = prefix + key.upper()
            idx = AssetIndex.from_json(REPO / "out" / (code + "_assets.json"))
            path = REPO.parent / "validation-only" / ("pairs-" + prefix.lower()) / item[key]["file"]
            if idx.source_sha256 != sha(path) or idx.source_sha256 != item[key]["sha256"]:
                raise ValueError("Pair version drift")
            docs[stage], paths[code] = idx, path
        reports[prefix] = assess(docs, paths, paired[prefix]["full"]["graph"])
        print(prefix, totals(reports[prefix]), flush=True)
    print(dump_once(OUT / "equipment-gates.json", reports))


if __name__ == "__main__":
    main()
