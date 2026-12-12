"""离线验证示例。python -m ecoaudit.evolve.demo

仅使用三份合成报告及模拟审批人。临时知识目录退出即删除，不接触运行中的规则库。
行业问题来源：辽宁省生态环境厅 2024 年第一批复核第 4、10 项。
https://sthj.ln.gov.cn/sthj/hjgl/jsxmgl/jsxmhjjg/2024072211163358544/index.shtml
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ecoaudit.evolve import approval as A
from ecoaudit.evolve import rules as R
from ecoaudit.evolve.notice import make_meta, parse_notice
from ecoaudit.parser.loader import index_any


def write_samples(root: Path):
    """写入供 MCP 或 CLI 使用的合成材料。已存在不同内容的同名文件时终止。"""
    example_notice = {
        "issuer": "教学演示", "title": "合成复核通报", "date": "2026年1月1日",
        "items": [{"item": 1, "project": "青竹涂装示范线",
                   "problem": "废活性炭产生量缺少取值依据，遗漏活性炭一次填装量和更换周期。"}]
    }

    def report(name, details):
        return (f"建设项目环境影响报告表（教学用合成材料）\n项目名称：{name}涂装示范线\n"
                "建设内容：本项目设置1套活性炭吸附装置处理喷漆废气。\n"
                "固体废物：废活性炭产生量为 2.2 t/a。\n" + details)

    samples = {
        "示例_通报.txt": json.dumps(example_notice, ensure_ascii=False, indent=2),
        "示例_青竹正例.txt": report("青竹", ""),
        "示例_银杏对照.txt": report("银杏", "活性炭一次装填量为500 kg，每3个月更换一次。"),
        "示例_木棉回扫.txt": report("木棉", "活性炭一次装填量为500 kg。"),
    }
    root.mkdir(exist_ok=True, parents=True)
    for name, text in samples.items():
        p = root / name
        if p.exists() and p.read_text(encoding="utf8") != text:
            raise FileExistsError(f"同名文件内容不同，已停止：{p}")
    for name, text in samples.items():
        p = root / name
        if not p.exists():
            with p.open("x", encoding="utf8") as f:
                f.write(text)
    return list(samples)


def run(root: Path):
    """使用合成通报和模拟短报告演示，文件仅位于临时目录。"""
    write_samples(root)
    nt = parse_notice(root / "示例_通报.txt")
    meta = make_meta(nt, nt["items"][0])
    pos = index_any(root / "示例_青竹正例.txt", "FLAG")[0]
    neg = index_any(root / "示例_银杏对照.txt", "OK")[0]
    unseen = index_any(root / "示例_木棉回扫.txt", "RECHECK")[0]
    candidates = R.propose_hypotheses(meta["quote"], meta)
    value = R.verify(candidates, pos, [neg])
    rid = candidates[0].rule_id
    verdicts = {rid: R.accept(value, rid)}
    card = R.proposal_card(meta, candidates, value, [unseen.project_code])
    R.save_proposed(candidates)
    A.save_proposal(meta, [vars(r) for r in candidates], verdicts, card, [unseen.project_code])
    before = R.backscan([unseen])
    rec = A.decide(meta["id"], "approve", "模拟复核人", "仅在临时目录演示", [rid],
                   lambda: R.backscan([unseen]), root, channel="本地模拟")
    rb = A.rollback(rec["kg_from"], "模拟复核人", "结束演示")
    return {
        "synthetic": True, "rule": rid, "positive": value["per_rule"][rid]["positive"]["status"],
        "control": value["per_rule"][rid]["weak_negatives"][0]["status"], "verdict": verdicts[rid],
        "version": [rec["kg_from"], rec["kg_to"], rb["kg_to"]],
        "before": before, "after_approval": rec["backscan_hits"], "after_rollback": R.backscan([unseen]),
        "records": [r["decision_cn"] for r in A.records()],
    }


def demo():
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        knowledge = root / "knowledge"
        with patch.multiple(R, KDIR=knowledge, RULE_DIR=knowledge / "rules", SNAP_DIR=knowledge / "snapshots",
                            VERSION_FILE=knowledge / "kg_version.json"):
            return run(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="合成报告验证演示，默认使用临时目录。")
    parser.add_argument("--samples", type=Path, help="只写入模拟通报及三份合成报告，用于手动验证。")
    args = parser.parse_args()
    result = write_samples(args.samples) if args.samples else demo()
    print(json.dumps(result, ensure_ascii=False, indent=2))
