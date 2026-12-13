---
name: multimodal-asset-indexer
description: 定位多模态原件、阶段和账图，交叉核对排口与流程图，向终审提供不可改写的原文证据。
---

# 原件与补证

项目未知时用 `v2_locate(query=原问题)`。matched 后沿用 project。documents 内的编码用于查具体文件，不能把项目名当编码。

1. 建档概况用 `v2_inspect(project)`。保留 version、四阶段、缺档和证据性质，简短报告已有范围。仅核对概况时到此为止。
2. 工序、设备或排口问题按需查 `v2_flow(project, version)`。矢量箭头不足时标明缺图。查明细用 `v2_search(project_code, keyword=原文关键词)`，有编号优先 `v2_search(project_code, asset_id=编号)`。表格用 `get_table(project_code, table)` 核对单位、列头与备注。辨别单箱、整套和项目。
3. 反向补证和跨档装填合计终审，调用 `v2_evidence(project, version)`，首次可省略版本。原样交还完整 finding JSON，附 assumptions 和 supplementary_ids。必须保留每个 SHA-256、quote、单位、阶段、计算和条件。无唯一合计保留缺证。主控或平铺核验者随后直接把对象交给 verify_finding。
4. 仅明确授权新建时用 `v2_archive(documents=编码到文件名)` 或 `v2_archive(real_project=实档编码)`。环境项目按真实阶段填 eia、procurement、permit、acceptance，用 `v2_build(project, documents, flow=True)`。只读任务禁止重建、改写原件或以另一编码冒充缺档。
