"""Stage a park-specific review check for /approve. No approval or credential is exposed here."""

from dataclasses import asdict
from pathlib import Path
import argparse
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if __name__ == "__main__":
    os.environ["ECOAUDIT_STATE"] = str(ROOT / "out/park-review/rulebook")

from ecoaudit.evolve import approval, rules
from ecoaudit.park_evolution import PARK_REGISTRY
from mcp_servers.review_mcp import _loader, authorized

WUHAN = dict(
    id="PARK-WH113",
    title="武汉市生态环境局关于2022年第2轮环评文件质量技术复核情况的通报（武环函〔2022〕113号）",
    date="2022-06-09",
    item=2,
    project="上海天原集团胜德塑料有限公司武汉分公司新增四台注塑机建设项目",
    quote="未明确其碘值、装填量、更换周期等参数；废活性炭产生量有误。",
    basis="附件第2项第4点，限于单一活性炭吸附个案。园区只提取装填口径核对问题，不新增法定要求。",
    url="https://hbj.wuhan.gov.cn/fbjd_19/zc/sthjjwj/xgwj/202206/t20220610_1985699.html",
    derived_check="carbon_fill_scope",
)


def stage(binding, positive, controls, *, registry=PARK_REGISTRY):
    """Only an operator can name and pin the real positive and comparison originals."""
    if rules.KDIR.resolve() != Path(registry).resolve():
        raise ValueError("必须单独配置园区审批目录，不能写入演示规则库。")
    if not controls or len(set([positive, *controls])) != len(controls) + 1:
        raise ValueError("须指定真实正例和不同原件的独立对照。")
    root, state = authorized(binding)
    docs = {d["code"]: d for d in state["documents"]}
    selected = [docs[c] for c in [positive, *controls]]
    if (any(d["stage"] != "eia" or d["kind"] != "环评" or not d["company"] for d in selected)
            or len({d["company"] for d in selected}) != len(selected)):
        raise ValueError("请从不同企业中选择环评报告原件。")
    if approval.get_proposal(WUHAN["id"]):
        raise ValueError("该提案已登记，请查阅原审批记录，不能覆盖历史。")
    scope, load = _loader(root, selected)
    indices = scope.indexes(load)
    src = dict(WUHAN, local_control=dict(project=docs[positive]["project"], sha256=docs[positive]["sha256"]),
               independent_controls=[docs[c]["sha256"] for c in controls])
    candidates = rules.propose_hypotheses(src["quote"], src)
    if len(candidates) != 1 or candidates[0].scope["check"] != "carbon_fill_scope":
        raise ValueError("未提取到唯一的装填口径园区核查条件")
    result = rules.verify(candidates, indices[positive], [indices[c] for c in controls])
    verdicts = {r.rule_id: rules.accept(result, r.rule_id) for r in candidates}
    card = rules.proposal_card(src, candidates, result, [positive])
    rules.save_proposed(candidates)
    return approval.save_proposal(src, [asdict(r) for r in candidates], verdicts, card, [positive])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", type=Path, required=True)
    parser.add_argument("--positive", required=True, help="已由人员核对的园区原件编号")
    parser.add_argument("--control", action="append", required=True, help="独立对照原件编号，可多次指定")
    args = parser.parse_args()
    proposal = stage(args.binding, args.positive, args.control)
    print(proposal["proposal_id"], proposal["status"], proposal["rules"][0]["verdict"])
