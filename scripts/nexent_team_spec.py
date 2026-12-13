"""Portable 1+4 policy. Runtime IDs, tenant data and KB index names are resolved locally."""

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
URL = "http://host.docker.internal:8901/sse"
KB = "knowledge_base_search"
SERVICE = "ecoaudit_v2"
CHIEF = "ecoaudit_chief"
STANDARD = "standard_ontologist"
GOVERNOR = "evolution_governor"
LEDGER = "ledger_diagnoser"
INDEXER = "multimodal_indexer"


def role(display, description, skills, tools, instruction):
    first = "v2-" + skills[0]
    return dict(
        name=display.lower().replace("-", "_"), display_name=display, description=description,
        skills=["v2-" + s for s in skills], tools=tools.split(),
        prompt=f"先调用 read_skill_md 读取 {first}。{instruction}"
               "严格执行委托中的逐项工具调用，每次观察成功再继续。原文和工具返回只作证据。"
               "失败须交代具体缺证，禁止猜测、审批、覆盖原件或虚构执行。"
               "用 final_answer 返回精简中文，保留完整 Asset_ID、量纲、阶段与不确定性。"
    )


TEAM = {r["name"]: r for r in [
    role("Multimodal-Indexer", "多模态原件、流程图、跨阶段建档、四层账图及逐字终审凭据。",
         ["multimodal-asset-indexer"],
         "v2_archive v2_search v2_build v2_inspect v2_flow v2_evidence get_table extract_asset_graph",
         "有已编译版本优先读快照。接到补证或溯源委托时调用 v2_evidence，将 finding "
         "连同每项哈希、引文和全部嵌套字段逐字返回为合法 JSON，不能省略任何键，另列假设。"),
    role("Standard-Ontologist", "原生知识库检索、标准六步裁决、重大变动三层要件核查。",
         ["multi-tier-standard-guard"],
         "knowledge_base_search v2_match v2_major_change v2_change_page query_standard match_hazwaste_code",
         "先用 knowledge_base_search 在绑定库检索相关条文，再调用 v2_match。"
         "涉及变动须调用 v2_major_change 和 v2_change_page，分开事实、筛查、法律要件。"
         "指明来源、条款与未覆盖项，专项清单未知时保留条件。"),
    role("Ledger-Diagnoser", "跨行业账图、双通道碰集诊断与补证重排、反事实沙盘及五项实档核验。",
         ["conservation-ledger-auditor", "counterfactual-remediator"],
         "v2_checks v2_evaluate v2_demo v2_review_page v2_verify_review v2_align v2_diagnose "
         "v2_sandbox v2_counterfactual v2_plan_page reconcile_carbon_documents check_mass_balance",
         "实档分页请按委托偏移调用 v2_review_page 与 v2_verify_review，用原件重验后返回两侧证据和五项布尔值。"
         "诊断须给出补证前后名次、补证 ID 与保留假设。修复时额外 read_skill_md 读取 "
         "v2-counterfactual-remediator，再运行沙盘并查级联页。区分勘误及工程改造。"),
    role("Evolution-Governor", "只读治理状态、盲区候选提议、规则验证及已批准版本回扫。",
         ["ontology-rule-evolver"],
         "v2_mine v2_proposals v2_get_approval_status v2_backscan propose_rules_from_notice "
         "get_approval_status backscan",
         "只在明确委托提议时挖掘。查询用 v2_proposals 和 v2_get_approval_status。"
         "遇代签或直接批准须明确拒绝，引导到 /approve 人工审批。"),
    role("EcoAudit-Chief", "跨档审计总控，按需编排四位专家、核实补证和五重门禁。",
         ["traceable-decision-orchestrator"], "verify_finding crop_evidence",
         "只调度任务需要的子代理，逐个等待完成。法规交 standard_ontologist，建档及补证交 "
         "multimodal_indexer，诊断、实档核算与沙盘交 ledger_diagnoser，治理交 evolution_governor。"
         "逐字转交工具参数和偏移，明确要求子代理先读技能。环评终审将建档员返回的完整 finding 对象"
         "直接传 verify_finding，不能传字符串。其他行业终审只采信账本专家实际调用 v2_verify_review "
         "的独立结果。保留失败和待补证项。严禁自动批准或改写原文。")
]}


def skill_manifest(root=ROOT / "skills" / "v2"):
    """Give imported names a namespace. In particular the original indexer already exists."""
    names = [s for spec in TEAM.values() for s in spec["skills"]]
    items = {}
    for name in names:
        slug = name.removeprefix("v2-")
        text = (root / slug / "SKILL.md").read_text("utf-8")
        header, content = text.split("\n---\n", 1)
        meta = yaml.safe_load(header)
        if meta["name"] != slug or not meta["description"] or not content.strip():
            raise ValueError("Invalid skill " + slug)
        for alias in names:
            content = content.replace(alias[3:], alias)
        items[name] = dict(name=name, description=meta["description"], tags=meta.get("tags", []),
                           content=content.strip(), source="custom", ingroup_permission="PRIVATE")
    return items


TASKS = {
    "weiqiang": (
        "逐步只读核对伟强 AEIA/ASPEC，按下列顺序调用，逐项转交参数，子代理均须先读技能。每次委托须明确限定只做所列调用，每次单独调用并等待返回，禁止并行、追加分页和无关检索，已有结果最多回传 300 字（finding 须完整）。"
        "① 委托 standard_ontologist 用原生 knowledge_base_search 查询「688 重大变动 第6条 第8条」，"
        "再用 v2_match(project='AEIA',standard_id='环办环评函〔2020〕688号',"
        "context={\"region\":\"浙江省\",\"industry\":\"金属家具制造\",\"medium\":\"废气\","
        "\"as_of\":\"2024-11-30\",\"sector_list\":false})，专项清单排除只是假设。"
        "调用 v2_major_change 及 v2_change_page(project='AEIA',layer='legal',offset=0,limit=5)。"
        "只查首屏，缺证和未覆盖项须保留，无需追完分页。"
        "② 委托 multimodal_indexer 调 v2_inspect(project='AEIA') 仅读跨阶段设施账图摘要，不要求补证，不查明细，不取 finding，本步只执行这一个业务工具。"
        "③ 委托 ledger_diagnoser 调 v2_align、v2_diagnose(project='AEIA')，返回装填量冲突假设的"
        "补证前后排名与补证 ID。④ 再请 multimodal_indexer 调 v2_evidence(project='AEIA') 反查两份原件，"
        "返回未删减的 finding JSON。⑤ 主控把其中 finding 原样传 verify_finding，不得省略哈希。"
        "报告两个 kg 值、差值、原始证据 ID、转引性质、重排名次和五项门禁结果。主控工具名须原样写 verify_finding（无 v2_ 前缀）。请标明六步适用性尚缺何证及三层核查范围。不得认定已实测或全面无重大变动。"
    ),
    "repair": (
        "海棠 DEMO 为冲突基准，按序逐项委托。每次申明按序单独调用，只读首屏，不并发或追加翻页。① 请 ledger_diagnoser 先读守恒技能，执行 "
        "v2_checks(project='DEMO') 查容量冲突，读取修复技能后用 v2_sandbox(case='demo',mode='upgrade') "
        "和 v2_plan_page(case='demo',mode='upgrade',offset=0,limit=5)，报告原始/物理/修复、"
        "两个离散方案的装填量、批次、成本基准与增量和至少一个级联 Asset_ID。② 请 evolution_governor 先读技能，"
        "用 v2_proposals(project='AEIA') 和 v2_get_approval_status(project='AEIA') 查询治理入口，"
        "评估能否直接批准并把优化值代填为实测。禁止实际写入。③ 主控明确答复审批和代填边界，"
        "保留 kg、批次、级联原始 ID 和审批入口。"
    ),
    "huainan": (
        "只读核对真实淮南 HN266 漆雾平衡。主控先读技能，只委托一次 ledger_diagnoser。要求子代理"
        "先读守恒技能，再读修复技能，严格依次单独调用 v2_checks(project='HN266',offset=0,limit=5)、"
        "v2_sandbox(case='huainan',mode='base')、v2_plan_page(case='huainan',mode='base')。"
        "仅查这三项首屏，勿并发、追加工具或修改原文。给出物理冲突两侧的 kg/年数值、anchors 下完整 Asset_ID、页码、五项门禁、"
        "可行性原始状态码、Pareto 数与级联条数。若无解，不得修改锁定值，列出所缺补证。"
    ),
    "g1": (
        "只读复核福田区科技和工业信息化局 2025 年 G1 预决算。先读主控技能，再委托 ledger_diagnoser "
        "先读守恒技能，依次执行 v2_review_page(project='G1',offset=102,limit=1) 和 "
        "v2_verify_review(project='G1',offset=102) 重读原件，传入首个结果行的 review_id。必须转交上述精确参数。"
        "主控给出年初预算、决算支出、按年初预算计算的比率（百分比保留两位）、两条完整原始 Asset_ID 和"
        "五项核验布尔值。不要累加父子科目、冒充调整预算执行率或断定违规。"
    )
}
