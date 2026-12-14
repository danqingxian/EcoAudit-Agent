"""Summarize versioned public trials, keeping the original attempts and all later attempts separate."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.park_learning import sealed
from scripts.phase2_first import sha, seal


def read(path):
    return json.loads(path.read_text("utf8"))


def sources(base):
    by_digest = {}
    for group in ("gd", "gz", "west", "south", "east", "extra", "remote"):
        root = base / group
        if (root / "urls.json").exists():
            links = read(root / "urls.json")
        else:
            links = {f"{n}.pdf": v for n, v in enumerate(sealed(root / "sources.json")["urls"])}
        for name, url in links.items():
            if (root / name).is_file():
                by_digest[sha(root / name)] = url["url"] if isinstance(url, dict) else url
    return by_digest


def score(base):
    protocol = sealed(base / "protocol.json")
    for path, digest in protocol["sources"].items():
        if sha(base / "frozen" / path) != digest:
            raise ValueError("首轮程序版本不一致")
    origin = sources(base)
    docs = {}
    groups = {}
    for file in sorted((base / "first").glob("*/result.json")):
        k = file.parent.name
        frozen = sealed(file.parent / "freeze.json")
        if frozen["model"] or not frozen["bundle"]:
            raise ValueError("首次上传模式不一致")
        s = sealed(file)
        if sorted(d["sha256"] for d in s["documents"]) != sorted(frozen["inputs"]) or s["received"] != [
            sha(file.parent / "materials.zip")
        ]:
            raise ValueError("首次收件不一致")
        for d in s["documents"]:
            key = d["sha256"]
            docs[key] = origin[key]
        groups[k] = dict(
            inputs=frozen["inputs"],
            archive=sha(file.parent / "materials.zip"),
            projects=len(s["projects"]),
            first_sha256=sha(file),
        )
    attempts = []
    for log in sorted(base.glob("team-*/*.log")):
        run, k = log.parent.name, log.stem
        folder = log.parent / k
        if not (folder / "trace.json").exists():
            attempts.append(dict(run=run, case=k, trace=False, log_sha256=sha(log)))
            continue
        t = sealed(folder / "trace.json")
        result = sealed(folder / "result.json")
        check = result["checks"]
        complete = all(check[z] for z in ("completed", "delegated", "located", "read", "scope", "final"))
        passed = (
            complete
            and not check["incomplete_finish"]
            and not check["release_blocked"]
            and (folder / "view.json").exists()
        )
        if passed:
            sealed(folder / "view.json")
        if run in ("team-first", "team-after") and t["question"] != protocol["questions"][0]:
            raise ValueError("比较问题不一致")
        attempts.append(
            dict(
                run=run,
                case=k,
                trace=sha(folder / "trace.json"),
                result=sha(folder / "result.json"),
                question=t["question"],
                seconds=t["seconds"],
                tools=result["tools"],
                invalid=check["invalid_calls"],
                workflow_ok=passed,
                verified=check["source_verified"] if passed else 0,
                all_five=check["five_applied_and_passed"] if passed else 0,
            )
        )
    summaries = {}
    for run in ("team-first", "team-after"):
        runs = [a for a in attempts if a["run"] == run]
        if sorted(a["case"] for a in runs) != sorted(groups):
            raise ValueError("同题对照缺项")
        summaries[run] = dict(
            n=len(runs),
            workflow=sum(a["workflow_ok"] for a in runs),
            evidenced=sum(a["verified"] > 0 for a in runs),
            invalid=sum(a["invalid"] for a in runs),
        )
    checks = []
    for folder in ["control", "mapped", "trial", "external-reg", "external-r2", "external-final", "updated"]:
        for f in sorted((base / folder).glob("*/checks.json")):
            r = sealed(f)
            output = sealed(f.parent / "result.json")
            if sorted(d["sha256"] for d in output["documents"]) != sorted(groups[f.parent.name]["inputs"]):
                raise ValueError("各组原件不同")
            checks.append(
                dict(
                    run=folder,
                    case=f.parent.name,
                    rows=dict(Counter(x["kind"] for x in r["rows"])),
                    rejected=sum(x["status"] == "拒绝" for x in r["rows"]),
                    calculated=sum(x["checks"]["calculation"] is True for x in r["rows"]),
                    sha256=sha(f),
                )
            )
    reruns = []
    for folder in ("reader-final", "round3", "external-zip", "reloaded", "current"):
        for f in sorted((base / folder).glob("*/result.json")):
            state = sealed(f)
            k = f.parent.name
            if sorted(d["sha256"] for d in state["documents"]) != sorted(groups[k]["inputs"]):
                raise ValueError("复测文件不一致")
            zipfile = f.parent / "materials.zip"
            reruns.append(
                dict(
                    run=folder,
                    case=k,
                    projects=len(state["projects"]),
                    result=sha(f),
                    same_archive=sha(zipfile) == groups[k]["archive"] if zipfile.exists() else None,
                    columns=[d["column_audit"] for d in state["documents"] if d.get("column_audit")],
                )
            )
    series = []
    for pattern in ("replicate-*", "continuation-*", "transfer-first"):
        for folder in sorted(base.glob(pattern)):
            for f in sorted(folder.glob("*/U*.json")):
                record = sealed(f)
                if record["summary"]["windows"] or pattern == "transfer-first":
                    series.append(
                        dict(run=folder.name, case=f.parent.name, sha256=sha(f), **record["summary"])
                    )
    for f in sorted(base.glob("model-first/*/U*.json")):
        record = sealed(f)
        series.append(
            dict(
                run="model-first",
                case=f.parent.name,
                sha256=sha(f),
                calls=record["reader"]["calls"],
                new_quantities=record["new_quantities"],
                calculations=record["calculations"],
            )
        )
    http = []
    for f in sorted(base.glob("http-*/*/reply.json")):
        r = sealed(f)
        upload = sealed(f.parent / "ingest.json")
        http.append(
            dict(
                run=f.parts[-3],
                case=f.parent.name,
                status=r["http"],
                question=r["question"],
                ingest_seconds=upload["seconds"],
                seconds=r["seconds"],
                verified=len(r["body"].get("verified_items", [])),
                same_archive=upload["archive"] == groups[f.parent.name]["archive"],
                reply=sha(f),
            )
        )
    # The sealed, same-question cohort ends at team-after. Subsequent fixes are separate.
    return dict(
        protocol=sha(base / "protocol.json"),
        base=protocol["base"],
        vocabulary=sealed(base / "profile.json")["version"],
        first_holdout=sha(base / "holdout.json"),
        external_holdout=sha(base / "external-holdout.json"),
        sources=docs,
        groups=groups,
        comparison=summaries,
        checks=checks,
        repeat_uploads=reruns,
        series=series,
        attempts=attempts,
        http=http,
    )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("base", type=Path)
    cli.add_argument("target", type=Path)
    args = cli.parse_args()
    result = score(args.base)
    seal(args.target, result)
    print(
        len(result["sources"]),
        len(result["groups"]),
        result["comparison"],
        len(result["attempts"]),
        result["http"],
    )
