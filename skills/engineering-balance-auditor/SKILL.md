---
name: engineering-balance-auditor
description: 复核工业涂装报告的装填量、年换炭批次、削减量和废炭量，核对设备清单与报告的差异。适用于整份核查、按原文复算和参数变更试算。
tags:
  - 工程复核
  - 活性炭
  - 跨文档核对
---

# 固定设施与核算范围

整份核查调用 `audit_report(report, project_code, use_llm=False)`，将 `meta.coverage.message` 原样放入答复。返回值为空时交代缺少哪些证据。查看附件或复算按以下步骤继续。

## 跨文件核对

确认报告和附件已分别建档。调用 `reconcile_carbon_documents(report_codes=["DEMO", "SPEC"], facility_id="DA001")` 时用实际编码替换示例。检查 `evidence` 中的来源和 `comparisons` 中每个字段的状态。

- `review` 表示有不同候选值，保留各自口径和原始出处。
- `consistent` 仅确认对应字段在当前资料中一致。
- `insufficient` 表示缺少可比证据。整体 `partial` 不代表所有参数都已核对。
- 项目名或设施无法匹配时停止合并，给出原因。排口编号一致仍须核对设备数量、单级与整套、版本以及统计期。

## 依据原文复算

从同一报告的 `search_assets(project_code, keyword)` 或上一步 `evidence` 中取得四项原文 ID。每行须同时出现可唯一识别的编号、字段和数值，质量须有单位。

| 证据字段 | 工具参数 |
| --- | --- |
| 装填量 fill_kg | fill_id |
| 年更换次数 cycles | cycles_id |
| 年吸附量 removed_kg | removal_id |
| 废活性炭年产生量 waste_kg | waste_id |

调用 `review_carbon_balance(project_code, fill_id, cycles_id, removal_id, waste_id)`，全部参数传证据 ID，禁止传入猜测的数值。对每个可比的装填量分别运行一次。逐组引用 `expected_kg`、`reported_kg`、`delta_kg`、`formula`、`tolerance` 和 `note`。若年更换次数不等于报废批次、存在脱附再生或跨年度结存，要求补充记录。

## 其他问题

试算采用 `audit_activated_carbon` 或 `check_replacement_cycle`，注明吸附比例的出处、单位和假设。检查入方与出方用 `check_mass_balance`。询问成分或危废时按需调用 `compute_component_mass`、`screen_tvoc`、`query_standard`、`match_hazwaste_code`。只有用户询问优先核实哪处时才调用 `diagnose_root_cause`，返回排序仅供复核。

## 人工选证

缺设备编号或跨表口径不明确时，先用 `search_assets(project_code="DEMO", keyword="", page=2, carbon_candidates=True)` 按实际编码和页码检索。返回的每项包含来源和版本指纹。仅可从 selectable 为真的候选中提议选项，原文出现多种口径时把各自的依据列全。提示用户在已完成核查的报告工作台选择“人工选证复算”。证据的 selectable 不能代替复核人同意。引文必须包括完整数值、符号和单位。

若无法绑定设施编号，先调用 search_assets 找到同一报告的原文并向用户展示。仅在复核人确认设施范围、年度、批次、无再生回用及每项原文后，将 selection 传给 review_carbon_balance。不得代填 confirmed 或编造 confirmation。提供 facility、basis（total 或 per_set）、sets 及 fill、cycles、removed、waste 四组证据。每组须有 asset_ids、quote、value 和 unit。单套方案另需 set_evidence。若未确认，列出仍缺的条件。
