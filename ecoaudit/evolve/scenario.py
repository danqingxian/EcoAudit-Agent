"""场景三命令行：python -m ecoaudit.evolve.scenario --notice 通报.doc --item 1 --positive 公示表.pdf --code CQTL2025 \
                     --negatives out/NJ2025_assets.json out/HN2024_assets.json [--approve 规则ID --approver 姓名]"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from ecoaudit.evolve import rules as R
from ecoaudit.evolve.notice import parse_notice, make_meta
from ecoaudit.evolve import approval as A
from ecoaudit.parser.assets import AssetIndex
from ecoaudit.parser.loader import index_any


def wording_checks(idx: AssetIndex) -> list[dict]:
    """附带输出：危险废物去向表述歧义（危废段落后紧接“转运至生活垃圾收集点”且无“资质单位”）。"""
    out = []
    for buf, spans in R.doc_views(idx):
        for m in re.finditer(r"危险废物贮存点[^。]{0,80}?。(经统一收集后转运至[^。]{0,30}?生活垃圾[^。]{0,40}?。)", buf):
            seg = buf[m.start(): m.end() + 40]
            if "资质" not in seg:
                a = next((x for s0, s1, x in spans if s0 <= m.start(1) < s1), None)
                out.append({"category": "危废去向表述歧义", "severity": "INFO",
                            "conclusion": "固废段落在危险废物贮存点（设防渗漏托盘）之后紧接“" + m.group(1)
                                          + "”，整段没有委托有资质单位处置的表述。可能是生活垃圾一句缺了主语，请核对原报告。",
                            "asset_id": a.asset_id if a else None, "page": a.page if a else None})
        if out:
            break
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--notice", required=True)
    ap.add_argument("--item", type=int, default=1)
    ap.add_argument("--positive", required=True, help="被通报项目的报告或公示文本（PDF）")
    ap.add_argument("--code", default="CQTL2025")
    ap.add_argument("--negatives", nargs="*", default=[], help="已入库报告的 *_assets.json（弱反例）")
    ap.add_argument("--out", default="out")
    ap.add_argument("--approve", help="专家批准的规则 ID")
    ap.add_argument("--approver", default="")
    ap.add_argument("--no-llm", action="store_true")
    a = ap.parse_args(argv)
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    nt = parse_notice(a.notice)
    it = next((x for x in nt["items"] if x["item"] == a.item), None)
    if not it:
        ap.error("没有找到该条目，请核对通报格式和序号。")
    meta = make_meta(nt, it)
    if not re.fullmatch(r"[A-Za-z0-9_\-\u4e00-\u9fff]{1,64}", a.code):
        ap.error("项目编码仅允许字母、汉字、数字、下划线或短横线。")
    pos, _ = index_any(a.positive, a.code)
    pos.to_json(out / f"{a.code}_assets.json")
    negs = [AssetIndex.from_json(p) for p in a.negatives]

    from ecoaudit.llm import get_llm
    llm = get_llm(False if a.no_llm else None)
    hyps = R.propose_hypotheses(it["problem"], meta, llm)
    v = R.verify(hyps, pos, negs)
    affected = sorted({x["report"] for x in R.backscan([pos] + negs, [vars(h) for h in hyps])})
    card = R.proposal_card(meta, hyps, v, affected)
    R.save_proposed(hyps)
    extra = wording_checks(pos)
    secs = time.time() - t0
    if extra:
        card += "\n## 附带输出\n\n" + "\n".join(
            f"- [{e['severity']}] {e['category']}：{e['conclusion']}（`{e['asset_id']}`，第 {e['page']} 页）" for e in extra)
    card += (f"\n\n—— 从导入通报到生成提案卡耗时 {secs:.1f} 秒（"
             + (f"离线模板 + 大模型 {llm.model} 生成假设" if llm else "离线模板生成假设；配置大模型后由大模型补充假设") + "）\n")
    (out / f"{meta['id']}_提案卡.md").write_text(card, encoding="utf-8")
    res = {"notice": meta, "hypotheses": [vars(h) for h in hyps], "verification": v,
           "verdicts": {h.rule_id: R.accept(v, h.rule_id) for h in hyps}, "extra": extra, "seconds": round(secs, 1)}
    proposal = A.save_proposal(meta, res["hypotheses"], res["verdicts"], card, affected)
    res["status"] = proposal["status"]
    if a.approve:
        if not a.approver.strip():
            ap.error("批准前须指定 --approver。")
        rec = A.decide(meta["id"], "approve", a.approver, "本地命令行人工批准", [a.approve],
                       lambda: R.backscan([pos] + negs), out, channel="本地命令行")
        res["status"] = A.get_proposal(meta["id"])["status"]
        res["approval"] = {"from": rec["kg_from"], "to": rec["kg_to"], "record_id": rec["record_id"]}
        res["backscan"] = rec["backscan_hits"]
    (out / f"{meta['id']}_evolution.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"verdicts": res["verdicts"], "extra": len(extra), "seconds": res["seconds"],
                      "approval": res.get("approval", {}).get("to"), "backscan": res.get("backscan")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
