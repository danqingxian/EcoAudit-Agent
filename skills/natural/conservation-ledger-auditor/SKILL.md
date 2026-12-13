---
name: conservation-ledger-auditor
description: 处理环评跨档、排口对齐与根因补证，执行制造采购或财政原件核算，识别容量和物料平衡冲突。
---

# 账本复核

已有定位结果就沿用。无编码或没有实档行时用 `v2_locate(query=用户原问题)`，检查 status。每次只执行一个业务工具，直接输出返回值，避免混合多项观察。

## 财政或采购原件

按 matches 中的 label、rule、subject 与 cross_document 选择正确核查行。预算整体执行率找决算除年初预算且 subject 为 total 的行，指定科目则精确匹配编码。采购分项合计对履约报告找跨档验收行，数量乘单价另查分项行。不要拿目录分页偏移替代命中行自身的 offset。

依次调用 `v2_review_page(project, offset=命中行偏移, limit=1)` 和 `v2_verify_review(project, offset=同一偏移, review_id=前一行返回的标识)`。提供两侧原件 Asset_ID、单位、计算、五项 checks、passed、错误及限制。年初口径单列，父子科目不加总。验收报告所引金额不能证明逐项实收。合成示例 v2_demo 或自填数字 v2_evaluate 不能替代实档复验。

## 环评与工程

- 跨阶段装填或排口差异用 `v2_align(project)`，再用 `v2_diagnose(project)`。报告设施候选、身份充分性、原始双方、before/after 的名次及 supplementary_ids。保留 ClaimError 和 ScopeBridgeAssumption，不得强制合并。请建档技能反查原文。
- 平衡、容量和可行性先用 `v2_checks(project)`，识别约束两侧和单位。涉及修复、方案或锁定冲突，继续用 read_skill_md 读取 `counterfactual-remediator`，用定位所得 case 进入沙盘，必须查级联页。
