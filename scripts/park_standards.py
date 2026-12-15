"""Bind an actual Nexent search to this project's evidence and pinned corpus."""

import hashlib
from pathlib import Path
import re

CORPUS = Path(__file__).resolve().parents[1] / "nexent_config" / "kb_corpus" / "park"
QUERIES = {
    "gb_27632": "橡胶制品 GB 27632 非甲烷总烃 基准排气量 表5",
    "gb_16297": "大气污染物综合排放标准 GB 16297 其他颗粒物 排放速率",
    "gb_31572": "合成树脂 GB 31572 塑料制品 2024年修改单",
    "mee_quality": "生态环境部 环境影响评价 文件质量 复核 通报",
}


def lookup(project, indexes, question=""):
    """Select search terms from the document, never resolve applicability by name alone."""
    audit = project["audit"]
    references = audit["references"]
    cited = {}
    for idx in indexes.values():
        for a in idx.assets:
            if a.kind not in {"TXT", "ROW"}:
                continue
            for code in re.findall(r"GB\s*(16297|31572|27632)(?!\d)", a.text, re.I):
                key = "gb_" + code
                # Prefer an explicit footnote with the applicable table over a passing mention.
                note = dict(code=idx.project_code, page=a.page, anchor=a.asset_id, text=a.text[:140])
                if key not in cited or ("依据" in a.text and "表" in a.text):
                    cited[key] = note
    requested = [k for k in cited if k[3:] in question]
    if len(requested) == 1:
        key = requested[0]
    elif "rubber" in references:
        key = "gb_27632"
    elif "resin" in references:
        key = "gb_31572"
    else:
        key = next(iter(cited), "mee_quality")
    return dict(
        topic=key,
        query=QUERIES[key],
        citation=cited.get(key),
        instruction="原生库查到条款后再核工序、点位、时点及排除条件。单看引用或表列值不能定性。",
    )


def native_links(trace, verified):
    """Only count matching text from the same specialist invocation as the project."""
    roles, scopes, queries, matches = {}, {}, {}, {}
    for e in trace["events"]:
        inv = e.get("invocation")
        if not inv:
            continue
        if e["type"] == "subagent_start" and e.get("ref") == trace.get("standard_ref") and e.get("ref"):
            roles[inv] = e["ref"]
        elif inv in roles and e["type"] == "tool":
            args = e.get("args") or {}
            if e.get("name") == "review_standards" and isinstance(args, dict):
                scopes.setdefault(inv, set()).add(args.get("project"))
            elif e.get("name") == "knowledge_base_search" and isinstance(args, dict) and args.get("query"):
                queries[inv] = args["query"]
        elif inv in roles and e["type"] == "search_content":
            matches.setdefault(inv, []).extend(e.get("matches", []))
    results = []
    linked = set()
    for t in trace["tools"]:
        if t["name"] != "review_standards" or not t["success"]:
            continue
        data = t["data"].get("result", t["data"])
        project = data.get("key")
        hint = data.get("lookup") or {}
        topic = hint.get("topic")
        if topic not in QUERIES or not project or t["args"].get("project") != project:
            continue
        file = CORPUS / (topic + ".txt")
        body = file.read_text("utf8")
        sha = hashlib.sha256("".join(body.split()).encode()).hexdigest()
        hit = next(
            (
                (inv, rank)
                for inv in queries
                if scopes.get(inv) == {project}
                for rank, row in enumerate(matches.get(inv, []), 1)
                if row["filename"] == file.name and row.get("sha256") == sha
            ),
            None,
        )
        if not hit or (project, topic) in linked:
            continue
        linked.add((project, topic))
        inv, rank = hit
        ids = {r["id"] for r in data.get("findings", [])}
        # Exactly the same finding needs both the report replay and the matching reference.
        catalog = {"gb_27632": "rubber", "gb_31572": "resin"}.get(topic)
        supported = [
            r["id"]
            for r in verified
            if r["project"] == project
            and r["id"] in ids
            and catalog
            and data.get("reference_by_id", {}).get(r["id"]) == catalog
            and all(
                r["checks"].get(k) is True for k in ("version", "quote", "scope", "calculation", "standard")
            )
        ]
        if supported:
            scope = "已核对原生库条款及本项参考比较条件。仍须核对地方、许可与当日工况，不能确认现状达标。"
        elif topic == "gb_16297":
            scope = "仅按报告表列值初筛。先排除行业标准，再查颗粒物类别、设立日期、小时浓度及排放速率。"
        elif topic == "gb_27632":
            scope = "已找到橡胶制品条款。工序与排口对应关系或折算工况尚待确认，报告列值仅用于初筛。"
        else:
            scope = "仅确认检索到相关条款，需另核行业、适用时间和排除条件。"
        results.append(
            dict(
                project=project,
                file=file.name,
                title=body.splitlines()[0],
                rank=rank,
                query=queries[inv],
                digest=sha,
                source=re.findall(r"https://[^\s]+", body),
                matched_findings=supported,
                scope=scope,
                legal_determination=None,
            )
        )
    return results
