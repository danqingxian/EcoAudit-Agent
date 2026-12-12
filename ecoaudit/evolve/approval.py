"""规则审批台的数据与流程（策划书 4.9 人工审批门禁）。

职责分离：智能体只能“提出提案”（propose_rules_from_notice）和“查询审批状态”；
批准 / 驳回 / 退回补充只能由审批专家在审批台页面上提交（见 mcp_servers/approval_page.py），
提交后才快照本体、规则生效、版本号 +1、定向回扫，并生成《规则变更审批单》。

存储：
  state/rules/proposals/{提案编号}.json   提案（含提案卡、候选规则与验证结论、状态）
  state/rules/approvals.json               审批记录（追加写）
  {out}/approvals/{记录编号}_审批单.md           可打印的审批单
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Callable

from ecoaudit.evolve import rules as R

def _prop_dir() -> Path:             # 每次按 rules.RULE_DIR 现算，便于测试时整体换目录
    return R.RULE_DIR / "proposals"


def _log_path() -> Path:
    return R.RULE_DIR / "approvals.json"


DECISIONS = {"approve": "批准", "reject": "驳回", "return": "退回补充"}
STATUS_CN = {"needs_evidence": "待补充证据（不可批准）", "pending": "待审批", "approved": "已批准", "partially_approved": "部分批准", "rejected": "已驳回",
             "returned": "已退回补充", "rolled_back": "已回滚（规则已失效）",
             "closed": "已办结（部分批准，其余驳回）"}


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _check_id(pid):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", pid):
        raise ValueError("提案编号格式无效。")


@R.serialized
def save_proposal(meta: dict, rules: list, verdicts: dict, card_md: str, affected: list[str]) -> dict:
    """从原始验证记录计算状态，不信任客户端或旧缓存给出的审批标签。"""
    _check_id(meta["id"])
    candidates = []
    for r in rules:
        result, why = R.validated(r)
        if verdicts.get(r["rule_id"], [""])[0] != "可提交审批" and result == "可提交审批":
            result, why = "待验证", "提案状态与验证结果不一致，请重新提交。"
        candidates.append({"rule_id": r["rule_id"], "statement": r["statement"], "verdict": result,
                           "verdict_reason": why, "generator": r["source"].get("generator", ""),
                           "digest": R._digest(r)})
    status = "pending" if any(c["verdict"] == "可提交审批" for c in candidates) else "needs_evidence"
    rec = {"proposal_id": meta["id"], "status": status, "created_at": _now(), "notice": meta, "rules": candidates,
           "affected_reports": affected, "card_markdown": card_md, "kg_version_at_proposal": R.current_version()}
    R.write_json(_prop_dir() / f"{meta['id']}.json", rec)
    return rec


def list_proposals(status: str | None = None) -> list[dict]:
    if not _prop_dir().exists():
        return []
    out = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(_prop_dir().glob("*.json"))]
    return [p for p in out if status is None or p["status"] == status]


def get_proposal(pid: str) -> dict | None:
    _check_id(pid)
    p = _prop_dir() / f"{pid}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def records() -> list[dict]:
    return json.loads(_log_path().read_text(encoding="utf-8")) if _log_path().exists() else []


def _append_record(rec: dict):
    R.RULE_DIR.mkdir(parents=True, exist_ok=True)
    log = records()
    log.append(rec)
    R.write_json(_log_path(), log)


def _ver(rec: dict) -> str:
    return f"{rec['kg_from']} → {rec['kg_to']}" if rec["kg_from"] != rec["kg_to"] else f"{rec['kg_to']}（未变化）"


def _hit_line(h: dict) -> str:
    where = "、".join(e.get("asset_id", "") for e in h.get("evidence", [])[:3]) or "—"
    return f"- {h['report']}：{h['rule_id']} → {h.get('status', 'VIOLATION')}（命中位置 {where}）"


def _sheet_md(rec: dict, prop: dict | None) -> str:
    L = [f"# 规则变更审批单　{rec['record_id']}", "",
         "| 项目 | 内容 |", "|---|---|",
         f"| 提案编号 | {rec['proposal_id']} |",
         f"| 来源通报 | {(prop or {}).get('notice', {}).get('title', '')}（{(prop or {}).get('notice', {}).get('date', '')}）第 {(prop or {}).get('notice', {}).get('item', '')} 条 |",
         f"| 审批结论 | **{rec['decision_cn']}** |",
         f"| 涉及规则 | {'、'.join(rec['rules']) or '—'} |",
         f"| 审批人 | {rec['approver']} |",
         f"| 操作渠道 | {rec['channel']} |",
         f"| 审批意见 | {rec['opinion'] or '（无）'} |",
         f"| 审批时间 | {rec['at']} |",
         f"| 知识库版本 | {_ver(rec)} |", ""]
    if prop:
        L += ["## 候选规则与验证结论", "", "| 规则 | 表述 | 验证结论 | 本次处理 |", "|---|---|---|---|"]
        for r in prop["rules"]:
            if rec["decision"] == "approve":
                act = "批准" if r["rule_id"] in rec["rules"] else ("此前已批准" if r.get("approved") else "未批准（保持待审）")
            else:
                act = "此前已批准（不受影响）" if r.get("approved") else rec["decision_cn"]
            L.append(f"| {r['rule_id']} | {r['statement']} | {r['verdict']}（{r['verdict_reason']}） | {act} |")
        L.append("")
    if rec.get("backscan_hits") is not None:
        L += ["## 生效后定向回扫", ""]
        L += [_hit_line(h) for h in rec["backscan_hits"]] or ["- 已入库报告中没有命中。"]
        L.append("")
    L += ["---", "本审批单由环评智核规则审批台生成。规则须经人工批准后才生效，智能体只能提出提案、查询审批状态。"]
    return "\n".join(L) + "\n"


@R.serialized
def decide(pid: str, decision: str, approver: str, opinion: str, rule_ids: list[str] | None,
           backscan: Callable[[], list[dict]] | None, out_dir: str | Path, *, channel: str = "审批台") -> dict:
    """审批台提交。返回审批记录；参数不合法时抛 ValueError（页面上提示，不改变任何状态）。"""
    prop = get_proposal(pid)
    if not prop:
        raise ValueError(f"找不到提案 {pid}")
    if prop["status"] in ("returned", "needs_evidence") and decision == "approve":
        raise ValueError("需补充证据并重新验证后才可批准。")
    if prop["status"] not in ("pending", "returned", "partially_approved", "needs_evidence"):
        raise ValueError(f"提案 {pid} 当前状态为“{STATUS_CN.get(prop['status'], prop['status'])}”，不能重复审批")
    if decision not in DECISIONS:
        raise ValueError("请选择审批结论")
    approver = (approver or "").strip()
    opinion = (opinion or "").strip()
    if not approver:
        raise ValueError("请填写审批人姓名")
    if decision in ("reject", "return") and not opinion:
        raise ValueError("驳回或退回补充时必须填写审批意见")
    valid = {r["rule_id"] for r in prop["rules"]}
    rule_ids = list(dict.fromkeys(rule_ids or []))
    if decision == "approve" and not set(rule_ids) <= valid:
        raise ValueError("包含非本次提案的规则，禁止批准。")
    if decision == "approve" and not rule_ids:
        raise ValueError("请勾选要批准的规则")
    kg_from = R.current_version()
    hits = None
    open_rules = [r["rule_id"] for r in prop["rules"] if not r.get("approved")]
    if decision == "approve":
        # 对整批先校验，避免部分规则写入后才发现其余候选不合格。
        for row in prop["rules"]:
            if row["rule_id"] not in rule_ids:
                continue
            if row.get("approved") or row.get("verdict") != "可提交审批":
                raise ValueError(f"{row['rule_id']} 已批准或未通过验证。")
            entry = R.preflight(row["rule_id"])
            if entry["source"].get("id") != pid or R._digest(entry) != row.get("digest"):
                raise ValueError("候选规则与验证记录不一致，请重新验证。")
        for rid in rule_ids:
            R.approve(rid, approver, f"{channel}批准；意见：{opinion or '无'}")
        hits = [h for h in backscan() if h["rule_id"] in rule_ids] if backscan else None
        approved = set(rule_ids) | {r["rule_id"] for r in prop["rules"] if r.get("approved")}
        for r in prop["rules"]:
            if r["rule_id"] in rule_ids:
                r["approved"] = True
        prop["status"] = "approved" if approved >= valid else "partially_approved"
    elif decision == "reject":
        rest = {r["rule_id"] for r in prop["rules"] if not r.get("approved")}
        for r in prop["rules"]:
            if r["rule_id"] in rest:
                r["rejected"] = True
        prop["status"] = "closed" if len(rest) < len(valid) else "rejected"
        pfile = R.RULE_DIR / "proposed.json"
        if pfile.exists():
            cur = json.loads(pfile.read_text(encoding="utf-8"))
            R.write_json(pfile, [x for x in cur if x["rule_id"] not in rest])
    else:
        prop["status"] = "returned"
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 1_000_000_000:09d}"
    rec = {"record_id": f"SP-{pid}-{stamp}", "proposal_id": pid, "decision": decision, "decision_cn": DECISIONS[decision],
           "rules": rule_ids if decision == "approve" else open_rules, "approver": approver, "opinion": opinion, "at": _now(),
           "kg_from": kg_from, "kg_to": R.current_version(), "backscan_hits": hits, "channel": channel}
    out_dir = Path(out_dir) / "approvals"
    out_dir.mkdir(parents=True, exist_ok=True)
    sheet = out_dir / f"{rec['record_id']}_审批单.md"
    sheet.write_text(_sheet_md(rec, prop), encoding="utf-8")
    rec["sheet"] = str(sheet)
    prop.setdefault("history", []).append({k: rec[k] for k in ("record_id", "decision_cn", "approver", "opinion", "at", "kg_to")})
    R.write_json(_prop_dir() / f"{pid}.json", prop)
    _append_record(rec)
    return rec


@R.serialized
def rollback(version: str, operator: str, reason: str, channel: str = "审批台") -> dict:
    operator, reason = (operator or "").strip(), (reason or "").strip()
    if not operator or not reason:
        raise ValueError("回滚需要填写操作人和原因")
    kg_from = R.current_version()
    R.rollback(version, operator, reason)
    active = {r["rule_id"] for r in R.active_rules()}
    for p in list_proposals():
        removed = [r for r in p["rules"] if r.get("approved") and r["rule_id"] not in active]
        if removed:
            for row in removed:
                row.update(approved=False, verdict="已回滚", verdict_reason="规则已失效，需重新验证。")
            p["status"] = "rolled_back" if not any(r.get("approved") for r in p["rules"]) else "partially_approved"
            p.setdefault("history", []).append({"record_id": "", "decision_cn": "回滚", "approver": operator, "opinion": reason,
                                                "at": _now(), "kg_to": R.current_version()})
            R.write_json(_prop_dir() / f"{p['proposal_id']}.json", p)
    rec = {"record_id": f"RB-{time.strftime('%Y%m%d-%H%M%S')}", "proposal_id": "", "decision": "rollback", "decision_cn": "回滚",
           "rules": [], "approver": operator, "opinion": reason, "at": _now(), "kg_from": kg_from, "kg_to": R.current_version(),
           "backscan_hits": None, "channel": channel}
    _append_record(rec)
    return rec


def status(query: str = "") -> dict:
    """供智能体查询：按提案编号或规则编号查状态与审批记录；不传则返回全部提案概况。"""
    props = list_proposals()
    if query:
        props = [p for p in props if p["proposal_id"] == query or any(r["rule_id"] == query for r in p["rules"])
                 or query.startswith(p["proposal_id"])]
    out = []
    for p in props:
        recs = [r for r in records() if r["proposal_id"] == p["proposal_id"] and r["at"] >= p["created_at"]]
        out.append({"proposal_id": p["proposal_id"], "status": STATUS_CN.get(p["status"], p["status"]),
                    "rules": [{"rule_id": r["rule_id"], "verdict": r["verdict"], "approved": bool(r.get("approved"))} for r in p["rules"]],
                    "records": [{k: r.get(k) for k in ("record_id", "decision_cn", "rules", "approver", "opinion", "at", "kg_from", "kg_to",
                                                         "backscan_hits", "sheet")} for r in recs]})
    return {"kg_version": R.current_version(), "active_rules": [r["rule_id"] for r in R.active_rules()], "proposals": out}
