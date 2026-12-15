# 环评智核：基于华为 ModelEngine Nexent 的工业园区环保管家可进化决策智能体（V11 正式版）

**初赛材料入口**　[下载完整 ZIP](环评智核_华为ICT大赛初赛提交包.zip) · [提交清单](初赛提交清单.md) · [四个真实问答](../README.md) · [真机验收记录](../docs/phase34.md) · [团队复建说明](../nexent_config/park_release/README.md)

## 两份初赛文档

| 材料 | 内容 | 下载 |
|---|---|---|
| 一　环评智核开发设计文档 | 园区审核场景、方案设计、知识图谱、智能体、原始数据、处理方法与验证依据 | [Word](环评智核开发设计文档.docx) · [PDF](环评智核开发设计文档.pdf) |
| 二　Nexent 平台上智能体整体设计思路及详细说明 | 模型、角色分工、工具与技能、原生知识库、调用关系、调试迭代及示例问答 | [Word](Nexent平台上智能体整体设计思路及详细说明.docx) · [PDF](Nexent平台上智能体整体设计思路及详细说明.pdf) |

建议从百花胶带的验收报告读起。先看为什么低于表列限值仍要调取用胶记录，再到材料二核对标准专家实际检到了哪份标准、主控采信了哪些原件。要查具体工具和用时，可在[脱敏问答记录](../docs/phase34-evidence.json)定位 `bai11`。

## Nexent 原生对话

[材料二第 18–23 页](Nexent平台上智能体整体设计思路及详细说明.pdf#page=18)保留登录后 6 个会话的 7 轮提问与答复节选。第 21 页接着百花首答追问一年只能换四次时的装填下限。第 22 页可看到原生会话列表和从通报查回原件的过程。可放大查看[全部原图](../scripts/submission/screens/)并对照[图号及耗时](../scripts/submission/guide.md#看图核对)。第五章引用的 V11 计时来自历史冻结轨迹。

## V11 配套文件

| 要查什么 | 文件及说明 |
|---|---|
| 谁负责哪一步 | [团队配置 JSON](../nexent_config/park_release/agent.json) · [团队与技能 ZIP](../nexent_config/park_release/team.zip) · [发布配置和文件指纹](../nexent_config/park_release/release.json)。Nexent 2.8.5 上由一位主控协调四位专家 |
| 怎样分工、取证和算账 | [6 个 Skill 清单](../nexent_config/park_release/skills.json) · [13 个只读 MCP 工具清单](../nexent_config/park_release/mcp.json) · [MCP 服务源码](../mcp_servers/review_mcp.py)。各技能正文随团队 ZIP 提供 |
| 法规和通报从哪里来 | [语料目录](../nexent_config/kb_corpus/) · [配置、文件清单及 SHA-256](../nexent_config/park_release/knowledge.json) · [原生检索验证](../docs/phase34-kb.md)。**11 + 3** 包括 11 份生态环境法规标准与复核通报语料，以及 3 份预算、政府采购合同、制造采购的跨领域规则泛化验证语料。原生检索单独挂载 |
| 怎样验证知识更新确实有用 | [另一家企业上的审批前后对照](../docs/phase34-learning.md) · [发布、回滚与恢复的记录](../docs/phase34-learning-proof.json) · [武汉通报规则与 8 家企业逐企回查](../docs/phase34-notice.md) |

## 如何复建团队

按[复建说明](../nexent_config/park_release/README.md)在接收环境建立私有知识库，启动只读 MCP 服务，授权待核档案。请在配置副本中替换服务地址、索引并核实模型名称。先发布四位专家，再让主控绑定目标环境的实际发布版本。

公开包已通过 Nexent 原生格式校验，尚未在第二个租户执行导入。私有租户标识、企业原件、完整会话和审批凭据均未随包发布。8 家企业、13 份材料是已归档样本组成的验证范围。使用其他档案时，结论取决于证据覆盖和标准适用条件。

## 重新生成初赛文档与提交包

在已配好文档生成环境、所需素材和依赖的仓库根目录执行。两条命令分别用于生成文档和打包，交付文件以[初赛提交清单](初赛提交清单.md)为准。

```sh
python scripts/submission/build.py
python scripts/submission/package.py
```

## 历史归档

以下文件用于追溯旧版，均不属于本次 V11 初赛交付。需要部署园区团队时，请使用上方的 V11 配套文件。

- [旧版设计文档](EcoAudit-Design.docx) · [旧版离线演示](EcoAudit-Demo.html)
- [单智能体同机导入包](EcoAudit-Agent.zip) · [旧版 Docker Desktop 导入包](EcoAudit-DockerDesktop.zip) · [单智能体配置](../nexent_config/agent.json)
- `Equipment-*.html` 和 `Carbon-*.html` 是早期项目的静态核对页，示例见[伟强设备清单](Equipment-A.html)和[活性炭参数](Carbon-A.html)。[旧版核对记录](../docs/paired.md) · [旧版人工选证与复算](../docs/supplement.md) · [早期调用记录](../docs/nexent-trace.json)
