"""Equal-row, length-stratified sampling on authorized development documents only."""
from concurrent.futures import ThreadPoolExecutor
import argparse
import json
import random
import re
from types import FunctionType

if __package__:
    from .holdout_freeze import activate, OUT, REPO, REV, dump_once, sha, frozen
else:
    from holdout_freeze import activate, OUT, REPO, REV, dump_once, sha, frozen

SEED = 812026
CODES = ("AEIA", "ASPEC", "GEIA", "GSPEC")


def control_sample(idx, design, mining, seed):
    """Uniform choice in format/length strata, without replacement, no semantic score."""
    hdr = mining._headers(idx)
    rng = random.Random(f"{seed}:{idx.project_code}")
    eligible, seen = [], set()
    for a in idx.assets:
        if a.kind not in ("TXT", "ROW", "TBL") or not 4 <= len(a.text) <= 700:
            continue
        text = mining._norm(a.text)
        if (text in seen or mining._SKIP.search(text) or mining._CONTEXT.search(text)
                or re.search(r"(?:[电手]话|联系人|住址|手机|签名|邮箱|@|1[3-9]\d{9})", text)):
            continue
        if a.kind == "TBL" and (a.page, a.table) in hdr and hdr[a.page, a.table].kind == "ROW":
            continue
        eligible.append(a)
        seen.add(text)
    result = []
    for chunk in design:
        sampled = []
        for item in chunk:
            length = len(item.text)
            pool = [a for a in eligible if a.kind == item.kind] or eligible
            within = [a for a in pool if abs(len(a.text) - length) <= max(length // 10, 2)]
            if not within:
                diff = min(abs(len(a.text) - length) for a in pool)
                within = [a for a in pool if abs(len(a.text) - length) == diff]
            selected = rng.choice(within)
            sampled.append(selected)
            eligible.remove(selected)
        result.append(sampled)
    return result


def development_docs(prefix):
    from ecoaudit.parser.assets import AssetIndex
    if prefix not in {"A", "G"}:
        raise ValueError("Development reports only")
    docs = {}
    for stage, suffix in (("eia", "EIA"), ("acceptance", "SPEC")):
        code = prefix + suffix
        idx = AssetIndex.from_json(REPO / "out" / (code + "_assets.json"))
        path = REPO / "reports" / idx.source_pdf
        if (idx.project_code != code or path.resolve().parent != (REPO / "reports").resolve()
                or sha(path) != idx.source_sha256):
            raise ValueError("Original changed")
        docs[stage] = idx
    return docs


def run_arm(prefix, arm, chunks, path):
    from ecoaudit.ontology import mining
    from ecoaudit.ontology.graph_store import workspace
    from scripts.nexent_extraction import NexentExtractor

    docs = development_docs(prefix)
    indexes = {i.project_code: i for i in docs.values()}
    graph = workspace(REPO / "out", docs).load()
    samples = {}

    def select(idx, covered, budget, **kwargs):
        routed, counts = mining._residual(idx, covered, budget, **kwargs)
        if arm == "random":
            routed = control_sample(idx, routed, mining, SEED)
            counts = dict(selected=sum(map(len, routed)), chunks=len(routed), calls=0, errors=0, net_new=0)
        samples[idx.project_code] = [[a.asset_id for a in c] for c in routed]
        return routed, counts

    # Scope only the sampling strategy. Keep the model, prompts, validation and
    # duplicate handling byte-identical. No monkey-patch of common module state.
    fn = mining.mine_candidates
    extract = FunctionType(fn.__code__, dict(fn.__globals__, _residual=select))
    logs = []
    model = NexentExtractor()

    class Meter:
        def chat_json(self, system, user):
            rows = json.loads(user)["evidence"]
            if any(r["asset_id"].split("_P")[0] not in CODES for r in rows):
                raise ValueError("Development reports only")
            logs.append(dict(n=len(rows), chars=len(system) + len(user)))
            return model.chat_json(system, user)

    result = extract(indexes, graph, llm=Meter(), max_chunks=chunks)
    result.update(arm=arm, prefix=prefix, seed=SEED, revision=REV, budget=chunks, logs=logs,
                  samples=samples, completed=model.completed, snapshot=graph.graph["snapshot_version"],
                  sources={k: idx.source_sha256 for k, idx in indexes.items()})
    for r in result["candidates"]:
        if r["channel"] == "llm" and r["confidence"] >= .95:
            raise ValueError("Unexpected automatic approval")
    dump_once(path, result)
    print(prefix, arm, result["stats"]["net_new"], "added", model.completed, "calls completed", flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--use-nexent", required=True, action="store_true")
    p.add_argument("--chunks", choices=range(6, 11), default=6, type=int)
    p.add_argument("--out", type=type(OUT), default=OUT / "router")
    args = p.parse_args()
    root = OUT / "frozen-81da67d"
    frozen(root)
    activate(root)
    args.out.mkdir(parents=True, exist_ok=False)
    dump_once(args.out / "plan.json", dict(revision=REV, codes=CODES, seed=SEED, chunks=args.chunks,
                                           selector="uniform within modality and ±10% text length, nearest if empty"))
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(run_arm, code, arm, args.chunks, args.out / f"{code}-{arm}.json")
                for code, arm in (("A", "random"), ("G", "residual"), ("A", "residual"), ("G", "random"))]
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
