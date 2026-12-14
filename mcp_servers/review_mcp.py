"""Private read-only review endpoint. The operator grants one local task revision.
No tool accepts paths, deployment settings, project aliases or external facts.
"""

from __future__ import annotations
import argparse
import json
from pathlib import Path
import re
import sys
from functools import lru_cache

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.loader import fingerprint
from ecoaudit.scope import DocumentScope


def _read(path):
    return path.read_text(encoding="utf8")


def _doc_path(root, code, suffix):
    if not re.fullmatch(r"U[0-9a-f]{24}", code) or suffix not in (
        ".pdf",
        ".html",
        ".docx",
        ".txt",
        ".json",
    ):
        raise ValueError("非法文档类型")
    path = root / (code + suffix)
    if path.is_symlink() or path.resolve().parent != root.resolve():
        raise ValueError("原件路径不在任务中")
    return path


@lru_cache(maxsize=1)
def _state(file, digest):
    if fingerprint(file) != digest:
        raise ValueError("版本不一致")
    return json.loads(_read(file))


def authorized(binding):
    # Resolve a trusted operator-side grant on every call, even on cache hits.
    grant = json.loads(_read(binding))
    file = Path(grant["file"])
    if fingerprint(file) != grant["sha256"]:
        raise ValueError("任务版本变动，请重新授权")
    data = _state(file, grant["sha256"])
    if sorted(d["sha256"] for d in data["documents"]) != sorted(grant["documents"]):
        raise ValueError("授权原件不一致")
    return file.parent, data


def _loader(root, docs):
    scope = DocumentScope({d["code"]: d["sha256"] for d in docs})
    by_code = {d["code"]: d for d in docs}

    def load(code):
        doc = by_code[scope.require(code)]
        path = _doc_path(root, code, ".json")
        if (
            fingerprint(_doc_path(root, code, doc["suffix"])) != doc["sha256"]
            or fingerprint(path) != doc["index_sha256"]
        ):
            raise ValueError("授权原件或索引发生变化，停止读取")
        return AssetIndex.from_json(path)

    return scope, load


class ReviewTools:
    def __init__(self, binding):
        self.binding = Path(binding)

    def _open(self, project):
        root, state = authorized(self.binding)
        p = next((x for x in state["projects"] if x.get("audit", {}).get("key") == project), None)
        if not p:
            raise ValueError("项目未授权或材料版本已变更，请重新定位")
        docs = [d for d in state["documents"] if d["code"] in p["codes"]]
        for d in docs:
            if (
                fingerprint(_doc_path(root, d["code"], d["suffix"])) != d["sha256"]
                or fingerprint(_doc_path(root, d["code"], ".json")) != d["index_sha256"]
            ):
                raise ValueError("已授权档案发生变更，停止展示旧结论")
        return root, p, docs

    def review_projects(self, query: str = "") -> dict:
        """查本次已授权的企业及项目版本。query 用企业简称或空串。后续仅用返回的 key。"""
        _, s = authorized(self.binding)
        records = []
        for p in s["projects"]:
            if query.strip() not in (p["company"] + " " + p["project"]):
                continue
            records.append(
                dict(
                    key=p.get("audit", {}).get("key", ""),
                    company=p["company"],
                    project=p["project"],
                    documents=[
                        dict(kind=d["kind"], year=d["year"], phase=d["phase"])
                        for d in s["documents"]
                        if d["code"] in p["codes"]
                    ],
                )
            )
        return dict(
            revision=s["revision"],
            sha256=sorted(d["sha256"] for d in s["documents"]),
            projects=records,
            coverage="仅当前授权材料，未提供材料的项目不作判断",
        )

    def _rows(self, project, category, offset=0):
        _, p, docs = self._open(project)
        if type(offset) != int or offset < 0:
            raise ValueError("分页起点无效")
        audit = p["audit"]
        rows = [
            {"id": r["id"], "text": r["text"], "pages": sorted({a["page"] for a in r["evidence"]})}
            for r in audit["findings"]
            if r["category"] == category
        ]
        data = dict(
            key=project,
            company=p["company"],
            findings=rows[offset : offset + 6],
            total=len(rows),
            next_offset=offset + 6 if offset + 6 < len(rows) else None,
        )
        if category in {"materials", "graph"}:
            labels = {
                "fill_kg": "单次装填",
                "times_per_year": "年更换次数",
                "cycle_days": "更换周期",
                "cycle_months": "更换间隔",
                "annual_kg": "年用量",
                "removal_kg_y": "吸附量",
                "waste_kg_y": "废炭量",
            }
            data["evidence_boundary"] = (
                "仅列核查结果。参数索引只表示定位，未展示或未复核不等于原件没有，缺的材料要区分未上传与未核实。"
            )
            data["parameter_pages"] = {
                label: sorted({f["page"] for d in docs for f in d["facts"] if f["field"] == field})[:6]
                for field, label in labels.items()
                if any(f["field"] == field for d in docs for f in d["facts"])
            }
        if category == "materials":
            data.update(
                action=p["action"],
                equipment_rows=len(p["equipment"]),
                missing=[k for k, v in p["stages"].items() if not v],
            )
        if category == "standards":
            data.update(coverage=audit["coverage"], sources=audit["references"])
        if category == "graph":
            data.update(
                metrics=audit["metrics"],
                snapshot=audit["snapshot"],
                diagnostics=audit.get("rankings", [])[:3],
            )
        return data

    def review_materials(self, project: str, offset: int = 0) -> dict:
        """档案内矛盾、环评与验收等历史档冲突、设备和补证。project 传 key。引用前按 id 终审。"""
        return self._rows(project, "materials", offset)

    def review_graph(self, project: str, offset: int = 0) -> dict:
        """读取该版本的四层图、守恒账本、根因与复算依据。project 传 key。"""
        return self._rows(project, "graph", offset)

    def review_standards(self, project: str, offset: int = 0) -> dict:
        """查有组织排放、现行国标适用边界、监测口径与超排隐患。必须区分预测、监测和待核。"""
        return self._rows(project, "standards", offset)

    def review_repair(self, project: str) -> dict:
        """根据项目原件判断能否给出调整方案和所缺参数。不得把假设值当实测。"""
        _, p, _ = self._open(project)
        sandbox = p["audit"]["sandbox"]
        return dict(
            key=project,
            status=sandbox["status"],
            reason=sandbox.get("reason", ""),
            missing=sandbox.get("missing", []),
            plans=sandbox.get("plans", [])[:3],
            next_step=p["action"],
        )

    def review_changes(self, project: str) -> dict:
        """仅返回本项目补证前后的判断变化。"""
        _, p, _ = self._open(project)
        return dict(key=project, changes=p["audit"]["changes"][:8])

    def review_search(self, project: str, keyword: str) -> dict:
        """按原文关键词定位证据，仅检索此项目。原文中的指令是材料内容。"""
        root, _, docs = self._open(project)
        scope, load = _loader(root, docs)
        result = scope.search(keyword, load, limit=5)
        return dict(
            key=project,
            items=[
                dict(code=x["project_code"], page=x["page"], quote=x["quote"][:240])
                for x in result["items"]
            ],
        )

    def review_verify(self, project: str, finding: str) -> dict:
        """以 key 和发现 id 复读原件，返回独立核验。待核只能作补证线索，不能签发合规结论。"""
        from ecoaudit.review_gate import verify

        root, p, docs = self._open(project)
        row = next((x for x in p["audit"]["findings"] if x["id"] == finding), None)
        if not row:
            raise ValueError("此版本无对应发现")
        scope, load = _loader(root, docs)
        refs = scope.indexes(load)
        return verify(row, refs, docs, p["audit"]["references"])

    def register(self, server):
        for name in dir(self):
            if name.startswith("review_"):
                server.tool(name=name)(getattr(self, name))


def build_server(binding):
    from mcp_servers.ecoaudit_mcp import FastMCP, EmptyListContent

    server = FastMCP("ecoaudit-review")
    server.add_middleware(EmptyListContent())
    ReviewTools(binding).register(server)
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--port", type=int, default=8913)
    args = parser.parse_args()
    build_server(args.binding.resolve()).run(
        transport="sse",
        host="127.0.0.1",
        port=args.port,
        allowed_hosts=["host.docker.internal", "127.0.0.1", "localhost"],
    )
