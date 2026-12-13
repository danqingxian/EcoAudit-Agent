---
name: counterfactual-remediator
description: 对已定位的工程矛盾试算可行改动，比较离散 Pareto 方案、填报勘误与全书级联影响。用于修复委托，不能代填实测数据。
---

# Ledger-Diagnoser｜反事实修复

按需从 `conservation-ledger-auditor` 切换到本技能。先核对场景、原件版本、冲突和允许调整的范围，保留诊断时的矛盾值。

## 先划定权限

- LOCKED 锁定已核实事实和实测，不能为消除残差而改写。
- CORRIGIBLE 只允许有独立补证的歧义值提出副本勘误。注明前提与证据编号，勘误没有物理效果。
- TUNABLE 在设备能力、批次整数、离散档位和操作边界内搜索。扩容要单列假设，不能冒充现有能力。
- DERIVED 依赖上游重算。不得直接指定想要的废炭量、成本或周期。

## 执行与复核

1. 原件沙盘调用 `v2_sandbox(case, mode, version)`。海棠 DEMO 对应 demo，可选 base 或 upgrade，淮南 HN266 对应 huainan，大华 GEIA 对应 dahua，后两者仅 base。仅按委托选择模式，不用其他案例代查。用户自定场景另用 `v2_counterfactual(project, scenario, version)`，结果为假设试算，provenance_verified=false。
2. 并列原始填报态 original、物理可实现态 physical、满足所列约束的合规修复态 repair。保留单位和 assumptions。核对 status、errors、gate、search.complete。锁定冲突无解时列出冲突及最小补证需求。未搜完不能声称全局最优或确定无解。
3. 按工具实际返回区分工程 pareto 与 report_only，逐方案列 ID、调整项、目标成本和可行条件。用 `v2_plan_page(case, mode, plan_id, version, offset, limit)` 查同版本方案的 values 与 edits，沿 edits.next_offset 翻页。汇总全书受影响的章节、原始 Asset_ID、旧值、新值及关联费用。未核完须说明覆盖范围。

把权限冲突、待证的设备上限或箱数交 EcoAudit-Chief 反查。只交付修改建议及真实门禁结果，不覆盖原件，不以工程条件通过代替法规合规认定。
