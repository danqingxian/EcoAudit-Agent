# 园区环保审核团队 · Nexent 2.8.5 复建包

本包从私有团队 V11 的原生导出文件核验生成。公开模板使用包内编号 1–5 连接主控与四个专家，目标平台会分配自己的智能体编号。私有租户、账号、数据库编号、知识库索引、授权档案清单和企业原件均未打包。

## 文件与用途

| 文件 | 用途 |
|---|---|
| [agent.json](agent.json) | 五个角色的模型显示名、系统提示、工具及技能绑定，主控管理四位专家 |
| [team.zip](team.zip) | 同一份 agent.json 及六个独立技能 ZIP，每个技能内有一份 SKILL.md |
| [skills.json](skills.json) | 六个技能的用途、角色、归档成员名称及 SHA-256 |
| [mcp.json](mcp.json) | 13 个去重后的只读 MCP 工具、参数和可调用角色。说明文字与当前仓库的 [ReviewTools](../../mcp_servers/review_mcp.py) 一致 |
| [knowledge.json](knowledge.json) | 标准专家额外挂载的 Nexent 原生检索工具、向量模型、检索参数及 14 份公开语料的路径和指纹。路径相对 [nexent_config](../) |
| [release.json](release.json) | 发布来源、模型推理参数、运行预算及以上文件指纹。预算由运行脚本执行 |

## 在接收环境复建

1. 使用已有的 Nexent 2.8.5 部署和具备访问权限的账号，确认可用的对话模型。源环境的模型列表为 `deepseek-flash`、`deepseek-v4-pro`，两者都关闭深度思考。目标环境须核实模型名称及参数，避免平台自动选用其他模型。
2. 按[原生法规库说明](../../docs/phase34-kb.md)准备自己的私有库。配置 `qwen3-vl-embedding` 和 2,560 维向量，逐项验证文件摘要。园区版检索使用全文模式，最多返回 3 项，关闭重排。
3. 按[授权与 MCP 操作说明](../../docs/phase2-nexent-rework.md)为目标环境自己的材料授权，配置 `ecoaudit_review` 服务并核对 13 个工具。公开模板中的 `http://ecoaudit-review.invalid/sse` 不可访问，`ecoaudit-park-unbound` 也没有绑定任何实际知识库。制作本地副本，分别替换 `mcp_info[].mcp_url` 和标准专家 `knowledge_base_search` 的 `params.index_names`。只填入获授权的地址与索引。替换后如需 ZIP 导入，在副本中同步更新根目录的 agent.json。
4. 导入技能及配置后检查每个角色与技能的关联，核对推理参数。平台 2.8.5 原生导入会引用目标子代理的 V1，不能直接还原来源环境的版本序号。先发布四个专家，再让主控绑定目标环境已经回读核实的版本，最后发布主控。按[部署脚本](../../scripts/phase2_nexent.py)复核主从调用、授权范围和检索命中。不要向公开仓库回传填写真实索引后的文件。

本次在源环境完成了原生归档、配置字段与关联关系核对，以及 Nexent 自带 `ExportAndImportDataFormat` 对公开 JSON 的模式校验。未在另一租户执行导入。流程中仍需人工核验适用标准，聊天工具不具有知识审批和回滚权限。

## 本地重新导出

在已完成上述园区部署的源环境，从仓库根目录运行。脚本比对当前激活记录、原生归档摘要、基线快照、角色及提示词、技能正文、工具参数和语料摘要，整个过程不修改 Nexent。

```powershell
.\.venv\Scripts\python.exe -B -X utf8 scripts/export_park_release.py
.\.venv\Scripts\python.exe -B -X utf8 scripts/export_park_release.py --check
```

默认从 `out/phase2/nexent-review/active.json` 定位原生归档，也可用 `--release` 指定包含部署记录及 team.zip 的已核验版本目录。另一套部署须用 `--kb-report` 指定该环境由 `scripts/nexent_kb.py --park --report` 生成的只读检索报告。原生 agent.json 和 team.zip 的未脱敏副本只写入本机 `out/phase34/export/`。本目录中的文件用于公开复建。执行 `--check` 仅比较现有文件，不写入。
