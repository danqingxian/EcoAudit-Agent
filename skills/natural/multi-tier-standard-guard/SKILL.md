---
name: multi-tier-standard-guard
description: 知识库条款定位与项目适用性六步核查。重大变动分开查工程变化、风险筛查和法定要件。
---

# 法规和标准

先调用 `knowledge_base_search(query=标准号和争议条件)`，沿用绑定库。重大变动检索“688 重大变动 第6条 第8条”，危废检索废物名称和产生工序。记录实际命中的文件、条号、出处，摘编不足时说明。

涉及项目时，用已定位 project 调 `v2_match(project, context, standard_id)`。context 为字典，只填已知的 region、industry、process、medium、as_of（年-月-日）、mode、monitor、pollutant 等字段，不明可传空字典。污染影响类归属 pollution_impact 与行业专项清单 sector_list 需证据。标准号用原编号，如“环办环评函〔2020〕688号”“DB32/4439-2022”“DB33/2146-2018”“GB 37822-2019”。未知可省略。按返回的地域、行业工艺、时点、监测口径、排除和替代从严六步交代缺证。区分排气筒、企业边界和厂房外，不能跨口径从严。没有项目依据时只说明条款边界与待补信息。

涉及重大变动，继续用 `v2_major_change(project)` 读取原件形成的事实、筛查和法律要件，再用 `v2_change_page(project, layer="legal")` 看要件及缺证。按问题需要查 facts 或 screening。未指定全量时报告首屏与总量，无须穷尽翻页。先查专项清单，分别核实设备工艺、措施和排放后果，保留法定排除情形。工程预警不能直接认定为法定变动，未覆盖所有要件不得全面排除。
