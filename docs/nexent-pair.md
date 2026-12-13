# Nexent 2.8.5 私有主从联调

本次用合成档案 DEMO、SPEC 验证 1 个主控和 1 个子代理的版本、技能、工具及结果回传。所有模型调用都走现有 Nexent 配置，会消耗模型额度。此用例仅证明调用链可用，不能用来估算陌生项目准确率或 1+4 的收益。

## 运行

在受信任的本地 Docker 主机上从仓库根目录执行。使用具备容器操作权限的管理员账号。脚本只适配 `nexent-config`、`nexent-runtime` 的 `nexent:v2.8.5` 镜像及现有涂装私有基线。基线编号在本次环境为 3，换部署时填写本机实际编号。要求 EcoAudit MCP 已注册在 `http://host.docker.internal:8900/sse`，并已分别索引演示报告和设备清单为 DEMO、SPEC。

```powershell
# 仅校验基线并导出，不创建或调用智能体
.\.venv\Scripts\python.exe scripts\verify_nexent_pair.py --baseline-id 3

# 首次导入隔离主从配置、生成 PRIVATE 版本并实跑
.\.venv\Scripts\python.exe scripts\verify_nexent_pair.py --baseline-id 3 --apply

# 复测已有版本，不创建智能体或版本
.\.venv\Scripts\python.exe scripts\verify_nexent_pair.py --baseline-id 3 --run

# 离线门禁测试，不连接平台
.\.venv\Scripts\python.exe -m pytest -q tests\test_nexent_pair.py
```

## 导入和版本校验

2.8.5 的 `management/services/agent/transfer.py` 在通用导入中会先尝试生成 V1，随后才向 v0 绑定技能和关系，且创建参数未显式指定 PRIVATE。只确认草稿有技能无法证明实际子调用带着技能。

为保证私有范围，脚本经 `docker exec` 向本地容器传入固定的两角色配置，直接调用平台原生服务。它不会调用市场导入、发布到市场、注册 A2A、更新模型或刷新 MCP。基线必须是没有已发布版本和子代理的 `ecoaudit_coating_review` 私有草稿，启用仓库声明的 23 个工具和 4 个 `coating-` 技能。

1. 先导出基线，回读 ZIP、工具参数、技能正文摘要和模型可用状态。导出包只保存在 Git 忽略的 `out/nexent-pair-*/baseline.zip`。其中包含 `agent.json` 和四个技能 ZIP，含环境相关配置，请留在本机。还原时仍需同名可用模型和 MCP 服务，并须重新核对私有范围及技能绑定。没有执行覆盖式还原。
2. 按 `scripts/nexent_pair_worker.py` 的 `PAIR` 清单先建私有子草稿，绑定技能及工具，回读后调用 `publish_version_impl` 生成私有子版本。在主草稿中锁定实际子版本，完成主配置后生成私有主版本。依次复查两层 v0、实际版本、模型、权限、技能和工具及父子关系。固定名称若已存在，只允许完整匹配后复用。创建中断可能留下部分私有对象，脚本会在重跑时报告冲突，不会自动覆盖或清理。
3. 通过 Nexent 的 `prepare_agent_run` 和 `agent_run` 显式运行主版本。检查有效执行树、MCP 白名单、无知识库工具挂载和无外部 A2A。关联子调用开始与结束的 invocation ID、版本和执行标识，检查两侧技能内容、工具实参及返回证据。主控检索结果只取委托前的日志，避免将子代理回传计作主控独立检索。
4. 核对主答复含三个装填量证据 ID、1080 kg、300 kg、4 次及待核实提示。最后重读基线及主从配置。每次运行独立保存 `report.json`，只记录受限字段和摘要。判定通过要求进程退出码为 0、`runtime.passed` 与 `unchanged` 都为真。比较不同运行的基线用 `baseline_digest`，ZIP 自带时间戳可能使 `archive_sha256` 不同。

## 2026 年 12 月 13 日实测

| 角色 | 实际版本 | 读取技能 | 调用工具 |
| --- | --- | --- | --- |
| 主控 | `agent:5:v1` | `coating-multimodal-asset-indexer` | `search_assets(SPEC, DA001)` |
| 子代理 | `agent:4:v1` | `coating-engineering-balance-auditor` | `reconcile_carbon_documents([DEMO, SPEC], DA001)` |

首次创建后的运行耗时 31.85 秒。增加知识库挂载、调用次序及更换次数等检查后，以 `--run` 复测耗时 22.69 秒。接入新版终审门禁并刷新 MCP 服务后再运行一次，耗时 28.36 秒。计时从准备运行开始，到解析观察器事件为止，未计入备份和导入。三次均只委托一次，主控保留 `DEMO_P001_TXT_L004`、`DEMO_P002_TXT_L003`、`SPEC_P001_TXT_L003` 三条证据，基线配置和技能正文摘要保持一致。主从本身只调用表中的两个业务工具。五重门禁由独立的真实原件 SSE 测试覆盖。
