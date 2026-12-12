"""把 out/ 下的核查结果整理成网页要用的数据（服务端和静态导出共用）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ecoaudit.checks.common import CALC_LABELS, SEVERITY_CN, _fmt_val

SEV_ORDER = ["HIGH", "MEDIUM", "LOW", "INFO"]
CODE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _comparison(out_dir: Path, code: str) -> dict | None:
    """A fresh single-report run invalidates any comparison from a prior run."""
    file = out_dir / f"{code}_comparison.json"
    current = out_dir / f"{code}_findings.json"
    if not file.is_file() or file.stat().st_mtime_ns < current.stat().st_mtime_ns:
        return None
    data = _load(file)
    if not isinstance(data, dict) or not isinstance(data.get("cross"), dict):
        return None
    return data


def pretty_name(filename: str) -> tuple[str, str]:
    """“南京_转向器项目报告表.pdf” → (“南京 · 转向器项目报告表”, “PDF”)。"""
    stem, _, ext = filename.rpartition(".")
    if not stem:
        stem, ext = filename, ""
    return stem.replace("_", " · ", 1).replace("_", " "), ext.upper()


def _calc_view(ct) -> dict | None:
    if not ct:
        return None
    if isinstance(ct, str):
        return {"text": ct}

    def fields(d: dict, skip=()):
        out = []
        for k, v in d.items():
            if k in skip:
                continue
            out.append({"k": k, "label": CALC_LABELS.get(k, k), "value": _fmt_val(v, 400)})
        return out

    tool = str(ct.get("tool", ""))
    view = {"tool": tool.split("::")[-1], "service": tool.split("::")[0] if "::" in tool else "",
            "formula": ct.get("formula", ""), "inputs": fields(ct.get("inputs") or {}), "scenarios": []}
    for sc in ct.get("scenarios") or []:
        ok = sc.get("passed", sc.get("pass"))
        view["scenarios"].append({"label": str(sc.get("label", "")), "ok": ok,
                                  "fields": fields(sc, skip=("label", "passed", "pass"))})
    extra = []
    if ct.get("two_stage_interpretation"):
        t = ct["two_stage_interpretation"]
        extra.append(f"{t.get('interpretation', '')}：更换周期约 {t.get('cycle_days')} 天")
    for c in ct.get("corroboration") or []:
        note = (f"按每批装填 {_fmt_val(c.get('m_fill_kg'))} kg，考虑吸附上限后，"
                f"估算年废炭量为 {_fmt_val(c.get('annual_waste_kg'))} kg")
        if c.get("vs_reported_waste"):
            note += f"，占填报量的 {c['vs_reported_waste']}"
        if c.get("vs_risk_table_max_storage"):
            note += f"。单次换炭产生量占最大存量的 {c['vs_risk_table_max_storage']}"
        extra.append(note + "。")
    view["notes"] = extra
    return view


def _evidence(f: dict, code: str, img_url) -> list[dict]:
    imgs = {}
    for p in f.get("evidence_images") or []:
        m = re.search(r"_P(\d+)\.png$", p)
        name = re.split(r"[/\\]", p)[-1]
        if m and re.fullmatch(r"[\w.-]+\.png", name):
            imgs[int(m.group(1))] = img_url(name)
    pages: dict[int, dict] = {}
    for e in f.get("traceable_evidence") or []:
        pg = int(e.get("page") or 0)
        g = pages.setdefault(pg, {"page": pg, "image": imgs.get(pg), "items": []})
        g["items"].append({"asset_id": e.get("asset_id", ""), "summary": e.get("summary", ""), "quote": e.get("quote", "")})
    for pg, url in imgs.items():
        pages.setdefault(pg, {"page": pg, "image": url, "items": []})
    return [pages[k] for k in sorted(pages)]


def list_projects(out_dir: Path) -> list[dict]:
    """按核查结果时间倒序，刚提交的报告优先。"""
    res = []
    for p in sorted(Path(out_dir).glob("*_findings.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        d = _load(p)
        if not d or "meta" not in d:
            continue
        m = d["meta"]
        if not CODE_RE.fullmatch(m.get("code", "")) or p.name != f"{m['code']}_findings.json":
            continue
        title, kind = pretty_name(m.get("pdf", p.stem))
        comparison = _comparison(Path(out_dir), m["code"])
        tally = {s: 0 for s in SEV_ORDER}
        for f in d.get("findings", []):
            tally[f.get("severity", "INFO")] = tally.get(f.get("severity", "INFO"), 0) + 1
        top = d["findings"][0] if d.get("findings") else None
        rc = _load(Path(out_dir) / f"{m['code']}_rootcause.json")
        head = None
        if rc:
            causes = rc.get("diagnosis", {}).get("root_causes") or []
            if causes:
                head = causes[0].get("desc")
        res.append({"code": m["code"], "title": title, "kind": kind, "file": m.get("pdf", ""), "pages": m.get("pages"),
                    "seconds": m.get("seconds"), "n_findings": len(d.get("findings", [])), "tally": tally,
                    "top": {"category": top["category"], "severity": top["severity"]} if top else None,
                    "root_head": head, "coverage": m.get("coverage") or {},
                    "cross_status": comparison["cross"].get("status") if comparison else None,
                    "pages_parsed": (d.get("routing") or {}).get("pages_parsed")})
    return res


def report_bundle(out_dir: Path, code: str, img_url) -> dict | None:
    if not CODE_RE.fullmatch(code):
        return None
    d = _load(Path(out_dir) / f"{code}_findings.json")
    if not d or d.get("meta", {}).get("code") != code:
        return None
    m = d["meta"]
    title, kind = pretty_name(m.get("pdf", code))
    findings = []
    for f in d.get("findings", []):
        findings.append({
            "id": f["audit_id"], "severity": f.get("severity", "INFO"), "severity_cn": SEVERITY_CN.get(f.get("severity"), ""),
            "category": f.get("category", ""), "capability": f.get("capability", ""), "conclusion": f.get("conclusion", ""),
            "pages": sorted({int(e.get("page") or 0) for e in f.get("traceable_evidence") or []}),
            "evidence": _evidence(f, code, img_url), "calc": _calc_view(f.get("calculation_trace")),
            "standards": f.get("standard_reference") or [], "params": f.get("parameter_sources") or [],
            "gate": (f.get("gate") or {}).get("passed"), "note": f.get("note", "")})
    rc = _load(Path(out_dir) / f"{code}_rootcause.json")
    return {"code": code, "title": title, "kind": kind, "meta": {k: v for k, v in m.items() if k != "dual_extraction"},
            "dual": m.get("dual_extraction"), "routing": d.get("routing"), "findings": findings,
            "blocked": len(d.get("blocked") or []), "passed": d.get("passed_checks") or [],
            "comparison": _comparison(Path(out_dir), code), "rootcause": rc, "severity_cn": SEVERITY_CN}


def evolution_bundles(out_dir: Path) -> list[dict]:
    res = []
    for p in sorted(Path(out_dir).glob("*_evolution.json")):
        d = _load(p)
        if not d or "notice" not in d:
            continue
        pid = d["notice"].get("id", p.stem.replace("_evolution", ""))
        card = Path(out_dir) / f"{pid}_提案卡.md"
        rules = []
        for h in d.get("hypotheses", []):
            rid = h["rule_id"]
            v = (d.get("verification") or {}).get("per_rule", {}).get(rid, {})
            verdict = (d.get("verdicts") or {}).get(rid, ["", ""])
            pos = v.get("positive") or {}
            src = h.get("source") or {}
            rules.append({"id": rid, "statement": h.get("statement", ""), "chain": h.get("chain") or src.get("chain", ""),
                          "generator": h.get("generator") or src.get("generator", ""), "scope": h.get("scope", {}), "require": h.get("require_any", []),
                          "positive": {"report": pos.get("report", ""), "status": pos.get("status", ""), "reason": pos.get("reason", ""),
                                       "hits": [{"asset_id": x.get("asset_id"), "page": x.get("page"), "keyword": x.get("keyword"),
                                                 "context": x.get("context", "")} for x in (pos.get("scope_hits") or [])[:3]]},
                          "negatives": [{"report": n.get("report"), "status": n.get("status")} for n in v.get("weak_negatives") or []],
                          "n_decidable": v.get("n_decidable"),
                          "trigger_rate": v.get("negative_trigger_rate"), "verdict": verdict[0], "verdict_why": verdict[1]})
        res.append({"id": pid, "notice": d["notice"], "rules": rules, "extra": d.get("extra") or [],
                    "consistency": (d.get("verification") or {}).get("consistency") or [],
                    "seconds": d.get("seconds"), "has_card": card.exists()})
    return res
