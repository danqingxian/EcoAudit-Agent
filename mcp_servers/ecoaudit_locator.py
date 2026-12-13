"""Read-only project + review routing for the natural-language experiment."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import unicodedata

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mcp_servers import ecoaudit_mcp as host, v2_projects, v2_public
from ecoaudit.reason.sandbox_cases import CASES

# Directory entries are identities only. No asset positions, measurements,
# findings, labels, tool plans or evaluation questions are stored here.
ALIASES = {
    "AEIA": ("台州伟强智能家居", "伟强", "休闲用品技改"),
    "GEIA": ("宁波大华电器", "大华", "吸尘器生产线"),
    "DEMO": ("海棠", "涂装示范线"),
    "HN266": ("淮南", "中环集中涂装", "集中涂装中心绿岛"),
    "G1": ("深圳市福田区科技和工业信息化局", "福田", "科工信局"),
    "M1": ("郑州大学", "郑大", "密集书库", "密集架"),
    "M2": ("郑州大学", "郑大", "电池测试", "电池检测"),
    "M3_quote": ("广州海关", "机电", "本国产品", "本国组件", "分项报价", "QCZ2026-0027"),
    "M3_contract": ("广州海关", "质谱", "分期付款", "IQTCSB20260009"),
}


def _clean(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text)).lower()


def _directory():
    env = dict(v2_projects.REGISTERED)
    # New user-defined bindings are discoverable by exact public code, without
    # reflecting arbitrary user paths or text from the original documents.
    for path in (host.OUT / "ontology" / "mcp").glob("*.json"):
        if path.is_symlink() or path.stem in env or not re.fullmatch(r"[\w-]{1,32}", path.stem):
            continue
        try:
            item = json.loads(path.read_text(encoding="utf8"))
            if (isinstance(item, dict) and item.get("eia") == path.stem
                    and set(item) <= set(v2_projects.STAGES)
                    and all(isinstance(c, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,32}", c)
                            for c in item.values())):
                env[path.stem] = item
        except (OSError, ValueError):
            continue
    cases = {docs["eia"]: k for k, docs in CASES.items()}
    result = {k: dict(project=k, domain="eco_eia", documents=docs, case=cases.get(k))
              for k, docs in env.items()}
    for k, docs in v2_public.PROJECTS.items():
        domain = "gov_budget_audit" if k == "G1" else "mfg_bom_audit"
        result[k] = dict(project=k, domain=domain, documents=list(docs), case=None)
    return result


def _resolve(query, project):
    directory = _directory()
    hits = {}
    for key, item in directory.items():
        docs = item["documents"]
        codes = [key, *(docs.values() if isinstance(docs, dict) else docs)]
        if item["case"]:
            codes.append(item["case"])
        code = any(re.search(r"(?<![a-z0-9_-])" + re.escape(c.lower()) + r"(?![a-z0-9_-])", query)
                   for c in codes)
        aliases = {n for n in ALIASES.get(key, ()) if _clean(n) in query}
        if code or aliases:
            hits[key] = aliases | ({key} if code else set())
    # A bare institution can refer to multiple contracts. Suppress only
    # candidates whose matched terms are a strict subset of a better match.
    top = [k for k, h in hits.items() if not any(h < other for other in hits.values())]
    if project:
        explicit = [k for k in directory if k.lower() == project.lower()]
        if not explicit or (top and explicit[0] not in top):
            return []
        top = explicit
    return [directory[k] for k in top]


def _rank(query, probes):
    """Rank check *definitions*, never computed values or verifier outcomes."""
    def terms(text):
        return {text[i:i+2] for i in range(len(text) - 1)}

    words = terms(query)
    # Match the quantity being requested to the reader's symbolic dimensions.
    concepts = (
        (r"执行率|执行比例|预算执行|决算占|决算支出占|完成率|执行情况|预决算|年初预算.*决算|决算.*年初预算", {"initial", "actual"}),
        (r"降幅|下降率|下降比例|减少比例", {"decrease_rate"}),
        (r"减少额|减少了多少|差额", {"decrease"}),
        (r"基本支出|项目支出", {"basic", "project"}),
        (r"单价|每件|数量", {"quantity", "price"}),
    )
    targets = [fields for pattern, fields in concepts if re.search(pattern, query)]
    rows = []
    for index, probe in enumerate(probes):
        subject = str(next(iter(probe.facts.values()))["subject"])
        score = 2 * len(words & terms(_clean(probe.rule["label"])))
        fields = set(probe.facts)
        score += sum(30 - min(15, 12 * len(fields - want)) for want in targets if want <= fields)
        if probe.cross_document:
            score += 5
        if subject == "total":
            score += 4
        elif subject.isdigit():
            if re.search(r"(?<!\d)" + subject + r"(?!\d)", query):
                score += 100
            # Only use category metadata for matching. Do not echo source text.
            if any(len(_clean(s)) >= 3 and _clean(s) in query for fact in probe.facts.values()
                   for s in fact.get("context", {}).values() if not _clean(s).isdigit()):
                score += 60
        rows.append((score, dict(offset=index, rule=probe.rule["id"], label=probe.rule["label"],
                                 subject=subject, cross_document=probe.cross_document)))
    return [row for _, row in sorted(rows, key=lambda pair: -pair[0])]


def v2_locate(query: str, project: str = "", offset: int = 0, limit: int = 5) -> dict:
    """用原始中文问题查项目名、阶段编码、沙盘 case 和实档核查行。matches 中的 offset 用于 v2_review_page，定位不作终审。"""
    if (not isinstance(query, str) or not query.strip() or len(query) > 1500
            or not isinstance(project, str) or len(project) > 32):
        raise ValueError("请输入业务问题，可附已确定的项目编码。")
    if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("offset 从零开始，limit 为 1 至 10 的整数。")
    query = _clean(query)
    found = _resolve(query, project)
    if len(found) != 1:
        return dict(status="ambiguous" if found else "not_found",
                    candidates=[d["project"] for d in found][:10],
                    note="请确认唯一的单位、项目、设备或包号，不要回退到任意样例。")
    item = found[0]
    # The first experiment exposed empty *fiscal* pagination on successfully
    # matched environmental projects. Models mistook that for a failed lookup.
    if item["project"] not in v2_public.PROJECTS and os.getenv("ECOAUDIT_LOCATOR_FORMAT") != "first":
        identity = ALIASES.get(item["project"], (item["project"],))[0]
        response = dict(status="matched", **item,
                        note="已定位完成。使用 project 调项目工具、documents 查原件、case 进沙盘。环评项目不需要报表行，勿重复定位。")
        if os.getenv("ECOAUDIT_LOCATOR_FORMAT") != "revision":
            response["project_name"] = identity
        return response
    ranked = []
    if item["project"] in v2_public.PROJECTS:
        _, _, probes, _ = v2_public.sources(item["project"], host.OUT)
        ranked = _rank(query, probes)
    return dict(status="matched", **item, total=len(ranked), matches=ranked[offset:offset+limit],
                next_offset=offset+limit if offset+limit < len(ranked) else None)


def build_server():
    server = host.FastMCP("ecoaudit-locator")
    server.tool(name="v2_locate", description=v2_locate.__doc__)(v2_locate)
    return server


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--host", default="127.0.0.1")
    cli.add_argument("--port", default=8902, type=int)
    args = cli.parse_args()
    build_server().run(transport="sse", host=args.host, port=args.port,
                       allowed_hosts=["host.docker.internal"])
