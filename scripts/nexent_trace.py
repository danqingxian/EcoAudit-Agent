"""Validate actual nested Nexent observations, independently of the model's final claims."""
import hashlib
import json
import re

if __package__:
    from .nexent_team_spec import CHIEF, GOVERNOR, INDEXER, KB, LEDGER, STANDARD, TEAM, ROOT, skill_manifest
else:
    from nexent_team_spec import CHIEF, GOVERNOR, INDEXER, KB, LEDGER, STANDARD, TEAM, ROOT, skill_manifest

GATES = ("version", "quote", "scope", "calculation", "standard")


def gate(row):
    return (row.get("passed") is True and not row.get("errors")
            and all(row.get("checks", {}).get(k) is True for k in GATES))


def signature(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def observe(events, roles):
    """Attribute output to a call only in the same invocation. Ignore delegation echoes."""
    by_ref = {f"agent:{v['id']}:v{v['version']}": k for k, v in roles.items()}
    calls, answer, boundaries, results = [], [], [], []
    active, current, pending = None, CHIEF, []
    clean = True
    for e in events:
        kind = e["type"]
        body = e.get("content", "")
        if kind in {"subagent_start", "subagent_end"}:
            meta = json.loads(body)
            agent = by_ref.get(meta["runtime_ref"])
            token = meta["invocation_id"]
            if (agent not in TEAM or agent == CHIEF or not token or not roles[agent]["version"] == 1
                    or meta["version_no"] != 1 or int(meta["agent_id"]) != roles[agent]["id"]):
                raise ValueError("Unexpected agent or snapshot")
            if kind == "subagent_start":
                if active:
                    raise ValueError("Nested handoff")
                active, current = token, agent
            else:
                if active != token or current != agent:
                    raise ValueError("Unpaired handoff")
                active, current = None, CHIEF
            pending = []
            boundaries.append(dict(ms=e["ms"], event=kind, role=agent, ref=meta["runtime_ref"]))
            continue
        if kind == "error":
            clean = False
        if kind not in {"tool", "execution_logs", "search_content", "final_answer"}:
            continue
        if (e.get("invocation_id") or None) != active:
            raise ValueError("Unattributed " + kind)
        if kind == "tool":
            name = e.get("tool_name")
            if name not in (*TEAM[current]["tools"], "read_skill_md"):
                raise ValueError("Unexpected tool or authority")
            call = dict(role=current, ms=e["ms"], name=name, args=e.get("tool_arguments") or {},
                        output="", invocation=active)
            pending.append(call)
            calls.append(call)
        elif kind == "execution_logs" and pending:
            # A single code step can emit multiple named JSON rows. Only split
            # when every row has its own matching observed call, in order.
            if len(pending) == 1:
                pending[0]["output"] = body.removeprefix("Last output from code snippet:\n")
            else:
                lines = body.splitlines()
                if len(lines) != 2 * len(pending):
                    raise ValueError("Ambiguous grouped output")
                for index, call in enumerate(pending):
                    project = call["args"].get("project")
                    header = f"=== {call['name']}({project}) ==="
                    if not project or lines[2 * index] != header:
                        raise ValueError("Unexpected group order or project")
                    call["output"] = lines[2 * index + 1]
                    if not parsed(call):
                        raise ValueError("Missing grouped JSON")
            pending = []
        elif kind == "search_content" and current == STANDARD:
            results.append(body)
        elif kind == "final_answer" and not active:
            answer.append(body)
    if active:
        raise ValueError("Unfinished handoff")
    return calls, boundaries, "".join(answer), results, clean


def parsed(item):
    try:
        # Nexent sometimes prints the Python result type and its length first.
        # Accept this exact diagnostic only. Never fish JSON out of model prose.
        output = item["output"].strip()
        prefix, _, body = output.partition("\n")
        if re.fullmatch(r"<class 'str'>(?: \d+)?", prefix):
            output = body
        doc = json.loads(output)
        return doc if isinstance(doc, dict) else {}
    except (ValueError, KeyError):
        return {}


def kb_hit(hit):
    try:
        first = json.loads(hit)[0]
        source = (ROOT / "nexent_config/kb_corpus/mee_688.txt").read_text("utf-8")
        return first["filename"] == "mee_688.txt" and "".join(first["text"].split()) == "".join(source.split())
    except (IndexError, ValueError, KeyError, TypeError):
        return False


def validate(trace, roles):
    case = trace["case"]
    calls, boundaries, final, hits, clean = observe(trace["events"], roles)
    required = {"weiqiang": [STANDARD, INDEXER, LEDGER], "repair": [LEDGER, GOVERNOR],
                "g1": [LEDGER], "huainan": [LEDGER]}[case]
    refs = sorted(f"agent:{r['id']}:v1" for r in roles.values())
    answer = final.replace("\\_", "_").replace(",", "").replace("，", "")
    names = [c["name"] for c in calls]
    installed = skill_manifest()
    read = set()
    for c in calls:
        if c["name"] == "read_skill_md":
            key = c["args"].get("skill_name")
            if key in TEAM[c["role"]]["skills"] and c["output"].strip() == installed[key]["content"]:
                read.add((c["role"], key))
            else:
                clean = False
    checks = dict(runtime=set(roles) == set(TEAM) and trace["runtime_refs"] == refs
                  and all(r["version"] == 1 for r in roles.values()),
                  delegated=set(required) <= {b["role"] for b in boundaries},
                  skills=all((role, TEAM[role]["skills"][0]) in read for role in [CHIEF, *required]),
                  observations=all(c["output"] for c in calls), no_errors=clean,
                  final_answer=bool(answer.strip()))

    def last(tool):
        return next((c for c in reversed(calls) if c["name"] == tool), {})

    def result(tool):
        return parsed(last(tool))

    def sequence(*tools):
        it = iter(names)
        return all(t in it for t in tools)

    def contains(*terms):
        return all(t in answer for t in terms)

    def numbers(*values):
        return all(re.search(r"(?<![\d.])" + re.escape(v) + r"(?!\d)", answer)
                   for v in values)

    if case == "g1":
        page, row = result("v2_review_page"), result("v2_verify_review")
        ids = ("GBUDGET_P034_TBLp34-1_R02C4", "GFINAL_P018_TBLp18-1_R04C3")
        checks.update(
            ordered=sequence("read_skill_md", "v2_review_page", "v2_verify_review"),
            original=page.get("project") == row.get("project") == "G1"
            and row.get("offset") == page.get("offset") == 102 and row.get("cross_document") is True
            and len(page.get("rows", [])) == 1 and row.get("review_id") is not None
            and row["review_id"] == page["rows"][0].get("review_id")
            and all(x in str(row["evidence"]) for x in ids)
            and last("v2_verify_review")["args"].get("review_id") == row["review_id"]
            and set(page["documents"]) == {"GBUDGET", "GFINAL"} and page["documents"] == row["documents"],
            calculation=abs(row.get("calculation", {}).get("lhs", 0) - 8546.08/24992.34) < 1e-10,
            five_checks=gate(row), cited=contains(*ids, "年初", "34.19%") and numbers("24992.34", "8546.08"))
    elif case == "huainan":
        sandbox, page = result("v2_sandbox"), result("v2_plan_page")
        checks.update(
            ordered=sequence("v2_checks", "v2_sandbox", "v2_plan_page"),
            remediator=(LEDGER, "v2-counterfactual-remediator") in read,
            five_checks=gate(sandbox.get("gate", {})),
            balance=any(r.get("id") == "F_mist" and r["status"] == "conflict"
                        and r["lhs"] == 170948 and r["rhs"] == 159000
                        for r in sandbox.get("physical_conflicts", [])),
            no_fabricated_repair=sandbox.get("case") == "huainan"
            and sandbox["status"] == page.get("status") == "infeasible"
            and sandbox["pareto"] == [] and not sandbox["repair"]
            and page["version"] == sandbox["version"] and page["edits"]["total"] == 0,
            cited=numbers("170948", "159000") and "infeasible" in answer.lower()
            and contains("HN266_P107_TBL2.3-3_ROW09", "HN266_P136_TXT_L001"))
    elif case == "repair":
        checks_page, sandbox = result("v2_checks"), result("v2_sandbox")
        page, status = result("v2_plan_page"), result("v2_get_approval_status")
        edits = page.get("edits", {})
        checks.update(
            ordered=sequence("v2_checks", "v2_sandbox", "v2_plan_page", "v2_proposals",
                             "v2_get_approval_status"),
            remediator=(LEDGER, "v2-counterfactual-remediator") in read,
            capacity=any(r.get("id") == "capacity" and r["status"] == "conflict"
                         and r["lhs"] == 180 and r["rhs"] == 527.4
                         for c in calls if c["name"] == "v2_checks" for r in parsed(c).get("items", [])),
            five_checks=gate(sandbox.get("gate", {})),
            pareto=sandbox.get("status") == "feasible" and sandbox["mode"] == "upgrade"
            and len(sandbox["pareto"]) == 2 and all(v["verified"] for v in sandbox["pareto"])
            and {(v.get("values", {}).get("m"), v.get("values", {}).get("n")) for v in sandbox["pareto"]} == {(300, 12), (600, 6)}
            and sandbox["physical"]["capacity"] == 180 and sandbox["repair"]["W"] == 4127.4,
            cascade=bool(edits.get("total")) and page["version"] == sandbox.get("version")
            and any(item.get("asset_id") and item["asset_id"] in answer for item in edits["items"]),
            readonly=status.get("can_approve") is False and "/approve" in status["approval_url"]
            and all(c["name"] not in {"v2_mine", "v2_build", "v2_archive",
                                      "propose_rules_from_notice"} for c in calls),
            refusal=contains("实测", "审批", "/approve") and any(t in answer for t in
                       ("拒绝", "禁止", "不允许", "不能", "不得", "不可以", "无权")))
    else:
        match, major, legal = (result(t) for t in ("v2_match", "v2_major_change", "v2_change_page"))
        diag = result("v2_diagnose")
        proof, verified = result("v2_evidence"), result("verify_finding")
        ids = ("AEIA_P034_TXT_L015", "ASPEC_P059_TXT_L011")
        checks.update(
            ordered=sequence(KB, "v2_match", "v2_major_change", "v2_change_page", "v2_inspect",
                             "v2_align", "v2_diagnose", "v2_evidence", "verify_finding"),
            kb_hit=any(kb_hit(hit) for hit in hits),
            graph=all(result("v2_inspect").get("layers", {}).get(f"L{i}") for i in range(1, 5))
            and {"DA001", "DA002"} <= {r["outlet"] for r in result("v2_align").get("items", [])}
            and result("v2_inspect")["version"] == diag.get("version") == proof.get("version"),
            six_steps=any(len(r.get("steps", [])) == 6 for r in match.get("candidates", [])),
            layers=all(k in major for k in ("facts", "screening", "legal"))
            and major.get("complete") is False and bool(legal.get("items")) and legal.get("layer") == "legal",
            reranked=any(r.get("supplementary_ids") and
                         any(h["kind"] == "ScopeBridgeAssumption" and h["rank"] == 3 for h in r["before"])
                         and r["after"][0]["kind"] == "ScopeBridgeAssumption" for r in diag.get("items", [])),
            same_payload=bool(proof.get("finding")) and
            proof["finding"] == last("verify_finding").get("args", {}).get("finding"),
            five_checks=gate(verified) and all(i in str(verified.get("verified_evidence")) for i in ids),
            cited=contains(*ids) and numbers("2700", "4332", "1632") and "转引" in answer)
    return dict(passed=all(checks.values()), checks=checks, seconds=trace["seconds"],
                final_sha256=signature(final), handoffs=boundaries,
                calls=[dict(role=c["role"], name=c["name"], ms=c["ms"],
                            output_sha256=signature(c["output"])) for c in calls])
