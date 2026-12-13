---
name: counterfactual-remediator
description: 对已核实工程差异试算物理可行性、设备升级与运行调整。比较成本、级联章节、锁定无解及补证需求。
---

# 工程修复与锁定

使用定位结果 case。用户明确允许扩容、换设备或比较增容与提频，且该场景支持设备升级时，选择 mode=upgrade。仅运营调整或其他场景用 base。无授权不要改变任何真实参数或正式报告。

1. `v2_sandbox(case, mode)` 返回原始、物理与修复三态。按 anchors 给出两侧 Asset_ID、页码、冲突量和单位。报告五项 gate 及 status。LOCKED 事实不可改，CORRIGIBLE 只做有补证的副本勘误，TUNABLE 尊重设备能力和整数批次，DERIVED 随上游复算。
2. 对每个 pareto 候选列出方案编号、工程量、费用与影响条数。annual_total 为年总额，annual_increment 为相对 cost_basis 的年变化，固定变更与调整幅度单列。report_only 无工程效果。
3. 必须调 `v2_plan_page(case, mode, version=沙盘版本)` 看推荐方案的级联清单，按需传 plan_id。至少给一处原始证据、旧值和新值。除明确全量要求外只报首屏与总数。即使无解也核对清单条数，明确给出 infeasible 或 unknown 原状态码、候选数、仍缺的材料。禁止编造方案或代填实测。自定义 `v2_counterfactual(project, scenario)` 仅供假设试算。
