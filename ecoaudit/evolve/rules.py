"""通报提炼候选规则，以关联证据、可判定反例与候选冲突检查控制审批。
UNKNOWN 表示资料不足，NOT_APPLICABLE 表示范围不符。两者都不能作为通过的反例。
VIOLATION 是请人复核的疑点，PASS 只表示完成了这一项检查。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from functools import wraps
from pathlib import Path

from ecoaudit.parser.assets import AssetIndex
from ecoaudit.evolve.evidence import run_rule, compact

KDIR = Path(os.environ.get("ECOAUDIT_STATE", Path(__file__).resolve().parents[2] / "state"))
RULE_DIR = KDIR / "rules"
SNAP_DIR = KDIR / "snapshots"
VERSION_FILE = KDIR / "kg_version.json"

# 领域小本体：特征因子 → 关联工序 / 关联物料类别（用于把一条通报泛化成规则）
FACTOR_ONTOLOGY = {
    "TP": {"synonyms": ["总磷", "TP"], "processes": ["表调", "磷化"],
           "materials": ["三聚磷酸钠", "磷酸盐", "磷酸钠", "磷酸三钠", "焦磷酸钠", "六偏磷酸钠", "磷酸二氢锌", "含磷"]},
    "氟化物": {"synonyms": ["氟化物"], "processes": ["陶化", "酸洗"], "materials": ["氟锆酸", "氟钛酸", "氢氟酸", "氟化"]},
    "镍": {"synonyms": ["总镍", "镍"], "processes": ["磷化", "电镀镍"], "materials": ["镍盐", "硝酸镍", "硫酸镍"]},
}


@dataclass
class Rule:
    rule_id: str
    statement: str
    scope: dict
    require_any: list[str]
    needs: list[str]
    source: dict
    status: str = "proposed"
    created: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M"))
    validation: dict = field(default_factory=dict)


_STATE_LOCK = threading.RLock()


def serialized(func):
    """审批与快照共用进程内锁。部署时一个知识目录只由一个 MCP 进程负责写入。"""
    @wraps(func)
    def locked(*args, **kwargs):
        with _STATE_LOCK:
            return func(*args, **kwargs)
    return locked


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        try:
            os.replace(tmp, path)
        except PermissionError:
            if os.name != "nt":
                raise
            # 部分 Windows 沙箱允许写入但禁止同目录重命名。
            path.write_bytes(Path(tmp).read_bytes())
    finally:
        Path(tmp).unlink(missing_ok=True)


# ---------------- 文本视图 ----------------
def doc_views(idx: AssetIndex) -> list[tuple[str, list[tuple[int, int, object]]]]:
    """两种拼接视图：①行级资产按页顺序 ②单元格资产按（列, 页, 行）顺序（适配公示表这类窄列跨页表格）。"""
    views = []
    for assets in ([a for a in idx.assets if a.kind != "CELL"],
                   sorted([a for a in idx.assets if a.kind == "CELL"], key=lambda a: (a.col or 0, a.page, a.row or 0))):
        buf, spans = "", []
        for a in assets:
            t = re.sub(r"\s+", "", a.text)
            spans.append((len(buf), len(buf) + len(t), a))
            buf += t
        views.append((buf, spans))
    return views


# ---------------- 假设生成 ----------------
HYP_SYSTEM = ("你是环评复核规则工程师。根据一条环评文件质量抽查通报，提出 2～3 条可在其他报告上执行的核查规则假设。"
              "规则必须能用关键词判定：scope.process_any 为工序关键词，scope.material_any 为原辅料/成分关键词，"
              "require_any 为报告中应当出现的评价因子（含同义写法），needs 为判定所需信息（process / material）。"
              "chain 说明该规则与通报推理链的对应关系。只输出 JSON 对象。")


def llm_hypothesis_prompt(notice_item: str) -> str:
    return ('输出格式：{"rules": [{"statement": "...", "scope": {"process_any": [...], "material_any": [...]}, '
            '"require_any": [...], "needs": ["process"], "chain": "..."}]}\n\n通报：' + notice_item)


def _valid_rule(h: dict) -> bool:
    if not isinstance(h, dict) or not isinstance(h.get("scope"), dict) or not isinstance(h.get("needs"), list):
        return False
    sc = h["scope"]
    lists_ok = all(isinstance(sc.get(k, []), list) and all(isinstance(x, str) and x for x in sc.get(k, []))
                   for k in ("process_any", "material_any"))
    return (isinstance(h.get("statement"), str) and lists_ok and (sc.get("process_any") or sc.get("material_any"))
            and isinstance(h.get("require_any"), list) and h["require_any"]
            and all(isinstance(w, str) and w for w in h["require_any"] + h["needs"])
            and set(h.get("needs", [])) <= {"process", "material"} and h.get("needs"))


def propose_hypotheses(notice_item: str, notice_meta: dict, llm=None) -> list[Rule]:
    """模板假设（离线、可复现）+ 大模型假设（配置了大模型时）。仅有关键词的模型候选保留待人工核实。"""
    rules = _template_hypotheses(notice_item, notice_meta)
    if llm is not None:
        try:
            data = llm.chat_json(HYP_SYSTEM, llm_hypothesis_prompt(notice_item))
            raw = data.get("rules", []) if isinstance(data, dict) else data
        except Exception as e:  # 大模型不可用时退回模板
            raw = []
            notice_meta = dict(notice_meta, llm_error=str(e)[:200])
        seen = {json.dumps(r.scope, sort_keys=True, ensure_ascii=False) for r in rules}
        k = 0
        for h in (raw if isinstance(raw, list) else []):
            if not _valid_rule(h):
                continue
            sc = {key: h["scope"][key] for key in ("process_any", "material_any") if h["scope"].get(key)}
            sig = json.dumps(sc, sort_keys=True, ensure_ascii=False)
            if sig in seen:
                continue
            seen.add(sig)
            k += 1
            rules.append(Rule(f"{notice_meta['id']}-L{k}", h["statement"], sc, h["require_any"], h["needs"],
                              dict(notice_meta, chain=h.get("chain", ""), generator="llm")))
    return rules


def _template_hypotheses(notice_item: str, notice_meta: dict) -> list[Rule]:
    t = re.sub(r"\s+", "", notice_item)
    if ("活性炭" in t and re.search(r"遗漏|缺少|未给出|未明确|未说明", t)
            and re.search(r"装填量|填装量", t) and "更换周期" in t):
        if notice_meta.get("derived_check") == "carbon_fill_scope":
            return [Rule(
                f"{notice_meta['id']}-CS", "活性炭装填量跨页记载不同且设备归属不清时，核对逐箱装填记录",
                {"check": "carbon_fill_scope", "process_any": ["活性炭吸附"]},
                ["设施编号", "装填口径", "更换台账"], ["process", "waste"],
                dict(notice_meta, generator="template",
                     chain="通报指出装填量和更换周期依据不足。园区衍生检查仅复核装填量的口径，不认定原通报同案复现。"),
            )]
        return [Rule(f"{notice_meta['id']}-C1", "单套活性炭吸附设施已核算废炭量时，复核一次装填量和更换周期",
                     {"check": "carbon_basis", "process_any": ["活性炭吸附"]},
                     ["一次装填量", "更换周期"], ["process", "waste"],
                     dict(notice_meta, chain="单套吸附装置 → 废活性炭年产生量 → 装填量与更换周期依据",
                          generator="template"))]
    fm = re.search(r"遗漏(.{0,12}?)特征因子([A-Za-z一-鿿]+?)的", t)
    factor = fm.group(2) if fm else None
    key = next((k for k, v in FACTOR_ONTOLOGY.items() if factor and (factor == k or factor in v["synonyms"])), None)
    if not key:
        return []
    onto = FACTOR_ONTOLOGY[key]
    agent = re.search(r"未结合(.{1,10}?)的组分[（(]含有(.{1,12}?)[）)]", t)
    agent_proc = agent.group(1).rstrip("剂") if agent else None
    substance = agent.group(2) if agent else None
    procs = sorted(dict.fromkeys(onto["processes"] + ([agent_proc] if agent_proc else [])), key=lambda x: x != agent_proc)
    h1 = Rule(f"{notice_meta['id']}-H1", f"发现{'或'.join(procs)}工序时，先核对原料组分和废水去向",
              {"process_any": procs}, onto["synonyms"], ["process"],
              dict(notice_meta, chain="工序仅提示需要补证，不能单独推定漏项", generator="template", review_only=True))
    if not substance or not agent_proc:
        return [h1]
    h2 = Rule(f"{notice_meta['id']}-H2",
              f"若{agent.group(1)}含{substance}，复核{agent_proc}废水评价因子中的{key}",
              {"material_any": [substance], "process_any": [agent_proc]}, onto["synonyms"], ["material", "process"],
              dict(notice_meta, chain=f"{agent.group(1)}组分（{substance}）→ {agent_proc}废水 → 特征因子 {key}",
                   generator="template"))
    return [h1, h2]


def _digest(rule):
    src = rule if isinstance(rule, dict) else asdict(rule)
    definition = {k: src[k] for k in ("rule_id", "statement", "scope", "require_any", "needs", "source")}
    return hashlib.sha256(json.dumps(definition, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def verify(rules: list[Rule], positive: AssetIndex, negatives: list[AssetIndex]) -> dict:
    """先核对正例身份，再按项目去重反例，仅统计证据齐全且适用的项目。"""
    out = {}
    for r in rules:
        pos = run_rule(r, positive)
        expected = compact(r.source.get("project_name") or r.source.get("project"))
        if r.scope.get("check") == "carbon_fill_scope":
            # The notice project and the park's independently reviewed positive
            # control are different. Neither name can substitute for the other.
            case = r.source.get("local_control", {})
            if (not expected or r.source.get("derived_check") != "carbon_fill_scope"
                    or not r.source.get("url") or not case.get("project")
                    or case.get("sha256") != positive.source_sha256
                    or compact(case["project"]) != pos["project_name"]):
                pos.update(status="UNKNOWN", reason="园区衍生检查的正例原件或独立核验项目未匹配。")
        elif pos["status"] != "UNKNOWN" and (not expected or expected != pos["project_name"]):
            pos.update(status="UNKNOWN", reason="正例项目名称与通报不一致或无法确认，需补被通报项目原件。")
        seen_ids, seen_names = {positive.project_code}, {pos["project_name"]}
        neg = []
        for n in negatives:
            check = run_rule(r, n)
            name = check["project_name"]
            if check["report"] in seen_ids or (name and name in seen_names):
                check.update(status="UNKNOWN", reason="重复项目不计入反例统计。")
            neg.append(check)
            seen_ids.add(check["report"])
            seen_names.add(name)
        decidable = [x for x in neg if x["status"] in ("PASS", "VIOLATION")]
        trig = [x for x in decidable if x["status"] == "VIOLATION"]
        out[r.rule_id] = {
            "positive": pos, "positive_pass": pos["status"] == "VIOLATION",
            "positive_pending": pos["status"] == "UNKNOWN",
            "weak_negatives": neg, "negative_count": len(neg), "n_decidable": len(decidable),
            "negative_trigger_count": len(trig),
            "negative_trigger_rate": len(trig) / len(decidable) if decidable else None,
            "definition_sha256": _digest(r),
            "source_complete": bool(r.source.get("title") and r.source.get("item") and r.source.get("quote")),
        }
    cons = []
    for i, idx in enumerate([positive] + negatives):
        res = {rid: (x["positive"] if i == 0 else x["weak_negatives"][i-1])["status"]
               for rid, x in out.items()}
        dec = {k: v for k, v in res.items() if v in ("PASS", "VIOLATION")}
        cons.append({"report": idx.project_code, "results": res,
                     "consistent": len(set(dec.values())) == 1 if len(dec) > 1 else None})
    v = {"per_rule": out, "consistency": cons}
    for r in rules:
        # 绑定本次验证原始证据和规则定义，审批不能仅凭前端“可提交”标签放行。
        r.validation = {"per_rule": {r.rule_id: out[r.rule_id]}, "consistency": cons}
    return v


def accept(v: dict, rule_id: str, max_neg_rate: float = 0.2) -> tuple[str, str]:
    x = v.get("per_rule", {}).get(rule_id)
    if not x or not x.get("source_complete"):
        return "待验证", "需补通报原文、出处及验证记录。"
    pos = x["positive"]
    if pos["status"] == "UNKNOWN":
        return "待验证", pos.get("reason") or "正例缺少判定依据。"
    if pos["status"] != "VIOLATION":
        return "未通过", "规则未复现已知疑点。"
    if len({e["asset_id"] for e in pos["scope_hits"]}) < 2:
        return "待验证", "缺少两处可独立查阅的正例证据。"
    if not x.get("n_decidable") or x.get("negative_trigger_rate") is None:
        return "待验证", "至少需要一份独立、适用且可判定的对照报告。"
    if x["negative_trigger_rate"] > max_neg_rate:
        return "未通过", "适用弱反例触发率过高。"
    if any(c.get("consistent") is False and c["results"].get(rule_id) in ("PASS", "VIOLATION")
           for c in v.get("consistency", [])):
        return "未通过", "可比较的候选在同一项目上判定冲突，需核实。"
    return "可提交审批", "正例疑点可复现，有适用对照且未见候选冲突。结果仅供人工审核。"


# ---------------- 提案卡、审批、版本、回扫 ----------------
def proposal_card(notice_meta: dict, rules: list[Rule], v: dict, affected: list[str]) -> str:
    L = [f"# 规则变更提案卡　{notice_meta['id']}", "",
         f"- 来源：{notice_meta['title']}（{notice_meta['date']}）附件第 {notice_meta['item']} 条",
         f"- 对象：{notice_meta['project']}", f"- 通报原文：{notice_meta['quote']}",
         f"- 依据：{notice_meta['basis']}", f"- 当前本体版本：{current_version()}", "", "## 候选规则与验证记录", ""]
    for r in rules:
        x = v["per_rule"][r.rule_id]
        verdict, why = accept(v, r.rule_id)
        if r.scope.get("check") == "carbon_fill_scope":
            L += ["- 园区内部复核提示。正例为独立档案，不是原通报的企业，不能认定违规。",
                  "- 园区正例：" + r.source["local_control"]["project"], "- 通报链接：" + r.source["url"]]
        L += [f"### {r.rule_id}：{r.statement}", "",
              f"- 生成方式：{'大模型' if r.source.get('generator') == 'llm' else '离线模板'}；推理链：{r.source.get('chain', '')}",
              f"- 适用范围：{json.dumps(r.scope, ensure_ascii=False)}；需核对：{'/'.join(r.require_any)}",
              f"- ① 正例（{x['positive']['report']}）：**{x['positive']['status']}** {x['positive']['reason']}",
              "  - 命中位置：" + ("；".join(f"`{h['asset_id']}`“{h['context'][:40]}”" for h in x["positive"]["scope_hits"][:3]) or "无可核实记录"),
              f"- ② 弱反例：" + "，".join(f"{n['report']}={n['status']}" for n in x["weak_negatives"])
              + f"（可判定 {x['n_decidable']}/{x['negative_count']}，触发率 "
              + (f"{x['negative_trigger_rate']:.1%}" if x["n_decidable"] else "无法计算") + "）",
              f"- 结论：**{verdict}**（{why}）", ""]
    L += ["## ③ 一致性", ""]
    for c in v["consistency"]:
        label = {True: "一致", False: "有冲突", None: "无可比较的候选"}[c["consistent"]]
        L.append(f"- {c['report']}：{c['results']} → {label}")
    ready = any(accept(v, r.rule_id)[0] == "可提交审批" for r in rules)
    if ready:
        L += ["", "## 影响范围", "", f"候选预查涉及 {len(affected)} 份材料，实际回扫以批准的规则为准。",
              "、".join(affected) or "无"]
    L += ["", "## 审批", "", "仅可批准验证通过的候选，其余需补充证据。" if ready
          else "暂无可审批的规则，需补充证据。", ""]
    return "\n".join(L)


def current_version() -> str:
    if VERSION_FILE.exists():
        return json.loads(VERSION_FILE.read_text(encoding="utf-8"))["version"]
    return "KG_v0.1"


def _bump(v: str) -> str:
    major, minor = v.replace("KG_v", "").split(".")
    return f"KG_v{major}.{int(minor) + 1}"


def proposed_rules():
    p = RULE_DIR / "proposed.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


@serialized
def save_proposed(rules: list[Rule]):
    ids = {r.rule_id for r in rules}
    if any(r["rule_id"] in ids for r in active_rules()):
        raise ValueError("同号规则已生效，需先核查版本后再提案。")
    cur = [r for r in proposed_rules() if r["rule_id"] not in ids]
    write_json(RULE_DIR / "proposed.json", cur + [asdict(r) for r in rules])


def validated(rule):
    """拒绝未验证的旧记录和验证后被修改的规则。"""
    rid = rule["rule_id"]
    v = rule.get("validation", {})
    item = v.get("per_rule", {}).get(rid, {})
    if item.get("definition_sha256") != _digest(rule):
        return "待验证", "规则未经验证或定义已改变，请重新验证。"
    return accept(v, rid)


def active_rules() -> list[dict]:
    p = RULE_DIR / "active.json"
    rules = json.loads(p.read_text(encoding="utf-8")) if p.exists() else []
    return [r for r in rules if r.get("status") == "active" and validated(r)[0] == "可提交审批"]


def preflight(rule_id):
    entry = next((x for x in proposed_rules() if x["rule_id"] == rule_id), None)
    if not entry or validated(entry)[0] != "可提交审批":
        raise ValueError(f"{rule_id} 未通过验证，禁止批准。")
    return entry


@serialized
def approve(rule_id: str, approver: str, quote: str = "") -> dict:
    if not approver.strip():
        raise ValueError("请填写审批人姓名")
    r = preflight(rule_id)
    old = current_version()
    if not re.fullmatch(r"KG_v[0-9]+[.][0-9]+", old):
        raise ValueError("知识库版本格式错误")
    snap = SNAP_DIR / old
    # 仅规则列表发生变化。保留历史快照和审批记录，不恢复已经拒绝的候选。
    if not (snap / "rules__active.json").exists():
        write_json(snap / "rules__active.json", active_rules())
    r.update(status="active", approved_by=approver, approved_at=time.strftime("%Y-%m-%d %H:%M"), approval_quote=quote)
    write_json(RULE_DIR / "active.json", [x for x in active_rules() if x["rule_id"] != rule_id] + [r])
    write_json(RULE_DIR / "proposed.json", [x for x in proposed_rules() if x["rule_id"] != rule_id])
    log = _version_log()
    new = _bump(old)
    while any(entry["to"] == new for entry in log):
        new = _bump(new)
    log.append({"from": old, "to": new, "change": f"新增规则 {rule_id}", "by": approver, "at": r["approved_at"], "quote": quote})
    write_json(VERSION_FILE, {"version": new, "log": log})
    return {"from": old, "to": new, "rule": r}


def _version_log() -> list[dict]:
    return json.loads(VERSION_FILE.read_text(encoding="utf-8"))["log"] if VERSION_FILE.exists() else []


@serialized
def rollback(version: str, by: str = "", reason: str = "") -> dict:
    if not re.fullmatch(r"KG_v[0-9]+[.][0-9]+", version):
        raise ValueError("知识库版本格式错误")
    old = current_version()
    log = _version_log()
    ancestor = old
    for entry in reversed(log):
        if entry["to"] == ancestor and "rollback_to" not in entry:
            ancestor = entry["from"]
            if ancestor == version:
                break
    else:
        raise ValueError("目标版本不是当前版本的历史前身。")
    snap = SNAP_DIR / version / "rules__active.json"
    if not snap.is_file():
        raise FileNotFoundError(f"没有 {version} 的规则快照")
    write_json(RULE_DIR / "active.json", json.loads(snap.read_text(encoding="utf-8")))
    log.append({"from": old, "to": version, "change": f"回滚到 {version}", "by": by, "quote": reason,
                "rollback_to": version, "at": time.strftime("%Y-%m-%d %H:%M")})
    write_json(VERSION_FILE, {"version": version, "log": log})
    return {"version": version}


def backscan(indexes: list[AssetIndex], rules: list[dict] | None = None) -> list[dict]:
    """只对落在规则适用范围内的存量报告重新核查，输出新疑点并标注通报出处。"""
    rules = rules if rules is not None else active_rules()
    out = []
    for idx in indexes:
        for r in rules:
            res = run_rule(r, idx)
            if res["status"] == "NOT_APPLICABLE":
                continue
            out.append({"report": idx.project_code, "rule_id": r["rule_id"], "statement": r["statement"],
                        "status": res["status"], "evidence": res["scope_hits"][:3], "reason": res["reason"],
                        "capability": "守恒对账" if r["scope"].get("check") in {"carbon_basis", "carbon_fill_scope"} else "特征污染物",
                        "source": f"{r['source']['title']} 附件第 {r['source']['item']} 条"})
    return out
