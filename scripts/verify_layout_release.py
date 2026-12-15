"""Read-only replay of a local release sequence. Never approve or alter snapshots."""
from collections import Counter
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ecoaudit.core.domain_registry import digest
from ecoaudit.evolve.experience import store, _profiles, _candidate
from ecoaudit.parser.loader import fingerprint
from ecoaudit.parser.relation_reader import discover
from ecoaudit.review_gate import verify
from mcp_servers.review_mcp import _loader
from scripts.park_learning import sealed


def check(ok, message):
    if not ok:
        raise ValueError(message)


def replay(out_dir, receipts):
    db = store(out_dir)
    events = db.history()
    key = sealed(receipts / "candidate.json")["proposal"]
    steps = []
    cursor = 0
    for phase, action in (("before", "propose"), ("after", "approve"),
                          ("rollback", "rollback"), ("final", "approve")):
        evidence = sealed(receipts / (phase + ".json"))
        version = evidence["state"]["version"]
        graph = db.load(version)
        record = graph.nodes[key]
        approved = action == "approve"
        check((record["status"] == "approved") == approved, "候选状态不符")
        event = next(i for i in range(cursor, len(events)) if events[i]["version"] == version)
        cursor = event + 1
        stamp = events[event]
        check(action == ("rollback" if stamp["operation"] == "rollback" else graph.graph["decision"]),
              "审批链顺序不符")
        if phase != "before":
            check(stamp == sealed(receipts / (phase + "-decision.json"))["entry"], "审批凭据不一致")
        profile = record["profile"]
        source = _candidate(record["path"], record["code"], profile["examples"])
        check(source["receipt"] == record["receipt"] and source["profile"]["layouts"] == profile["layouts"],
              "来源不能独立复原")
        profiles = list(_profiles(graph))
        experience = dict(snapshot=version, profiles=profiles, version=digest(profiles)) if profiles else None

        path = Path(evidence["snapshot"])
        check(fingerprint(path) == evidence["receipt"], "任务快照已变化")
        state = json.loads(path.read_text("utf8"))
        (doc,), (project,) = state["documents"], state["projects"]
        check(doc["sha256"] != profile["source"] and doc["sha256"] == evidence["pdf"], "接收方身份不符")
        scope, loader = _loader(path.parent, [doc])
        refs = scope.indexes(loader)
        audit = project["audit"]
        received = dict(doc)
        decisions = discover(refs[doc["code"]], received, experience=experience)
        counts = Counter(decisions["decisions"].values())
        check(decisions["decisions"] == doc["relations"]["decisions"]
              and decisions["experience"] == doc["relations"]["experience"] == evidence["profile"]
              and received.get("experience_release") == doc.get("experience_release") == evidence["release"]
              and doc["relations"]["calls"] == 0 and counts["knowledge"] == evidence["knowledge"],
              "新企业的表格关系未能独立复原")
        verified = 0
        for row in audit["findings"]:
            proof = verify(row, refs, [doc], audit["references"])
            check(proof["status"] != "拒绝" and proof["checks"]["calculation"] is True,
                  "原件或计算核验失败 " + row["id"])
            verified += 1
        steps.append(dict(
            phase=phase, action=action, version=version, event=stamp["hash"],
            profile=evidence["profile"], recipient_pdf=doc["sha256"], recipient_index=doc["index_sha256"],
            receipt=evidence["receipt"], model_calls=decisions["calls"], knowledge_groups=counts["knowledge"],
            calculation_verified=verified, findings_sha256=digest(audit["findings"]),
            seconds=evidence["seconds"],
        ))
    check(len({s["recipient_index"] for s in steps}) == 1 and
          steps[0]["knowledge_groups"] == steps[2]["knowledge_groups"] == 0 and
          steps[1]["knowledge_groups"] == steps[3]["knowledge_groups"] > 0 and
          steps[0]["findings_sha256"] == steps[2]["findings_sha256"] and
          steps[1]["findings_sha256"] == steps[3]["findings_sha256"], "前后结果不一致")
    return dict(source_pdf=profile["source"], source_receipt=record["receipt"],
                source_groups=profile["examples"], source_pages=sorted({r["page"] for r in record["samples"]}),
                steps=steps)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("receipts", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = json.dumps(replay(args.out, args.receipts), ensure_ascii=False, indent=2)
    if args.report:
        with args.report.open("x", encoding="utf8") as f:
            f.write(report + "\n")
    else:
        print(report)
