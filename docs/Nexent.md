# 在 Nexent 2.8.5 中运行环评智核

编制人员在 Nexent 提问，智能体按任务选择 Skill 和 MCP 工具。原件与资产索引由 EcoAudit 服务管理，工作台用于查看原文和提交人工决定。建议先用合成材料检查工具调用，再使用获准处理的项目文件。

[导入模板](../nexent_config/agent.json) 按 Nexent 2.8.5 的导入格式编写，未绑定账号、租户或模型密钥。已离线核对导入数据结构、服务注册名和四份技能清单。实际导入、选用模型和对话结果取决于目标环境。参赛方若需要从具体账号导出的文件，请在该环境验证并使用平台导出功能。

## 网页调试与真实设备清单

2026 年 12 月 13 日在私有草稿的「智能体调试」中实测。先用合成报告和附件验证 DA001 装填量，再取[项目 A 的两份公开原件](equipment.md)。将两份文件放到 reports 目录，分别用 parse_report 建档，编码为 AEIA 与 ASPEC。换用其他材料时应分配新编码。调试问题如下。

> 请调用 compare_equipment_inventory 核对已建档的环评 AEIA 和竣工验收 ASPEC 两份设备表。只用这个工具，给出数量相符、不同、缺证的项数，列出所有差异的两侧数量与页码。如有设备变更备注另列。不要猜测原因或代替人工确认。

首次回答列对了数量，却漏了嵌套备注。把变更摘录放入每页的 change_notes 后，模型报出了喷枪变更。初次引用还只指向设备名列，增加 quantity_id 后用同一问题复测，五处差异均指向双方的数量格。冲床的编号为 AEIA_P016_TBL2-10_R03C6 和 ASPEC_P014_TBL2-4_R03C6。验收备注 ASPEC_P014_TBL2-4_R17C7 与房间数量分开列出。界面显示 12 项相符、5 项不同、1 项缺证。此次指定了工具和文件编码，只验证实际调用与答复内容。

一次重复调试中模型将一条备注重复算作第 19 行。现由工具生成 count_summary 并要求逐字报告，备注归属于已有行。若需翻页，counts 始终表示整张表的统计，每次按 next_offset 读取下一页的 rows 和 change_notes。basis 为 trial_inventory 时仅比较清单记载，须向用户展示 note 中的范围限制。

## 自动核对两份文件里的活性炭参数

两份原件分别建档后，可以直接提问。

> 请调用 compare_carbon_parameters 核对环评 AEIA 与验收 ASPEC。列出可比的活性炭装填量、换炭间隔、年废炭量及两侧物理页、证据编号和差额。区分单箱、整套、设计估算、转引和实测。不能直接比较时说明原因。

核对 `comparisons` 和 `conflicts`，再按 `next_offset` 翻阅候选证据 `evidence`。差值取验收记载减环评记载，日历间隔按 `months` 展示，`derived` 标记换算值。若只给出项目层面的数值，需补充设施对应关系。用户指定设施编号核对附件时，另用 `reconcile_carbon_documents`。

可与[项目 A 自动核对页](../deliverables/Carbon-A.html)对照。环评单箱 900 kg 应单列，三箱共 2,700 kg 与验收脚注引用的设计值 4,332 kg 相差 1,632 kg。该脚注不能证明现场实际装填量。[新项目评测](paired.md)另列未能识别或不可直接比较的情形。

## 本机实测结果

2026 年 12 月 13 日，在已登录网页的私有草稿「智能体调试」中分别核对了三组公开原件。提问指定工具和两个建档编码，没有提供页码、数值或设施编号。下面只记录可与原件复核的答复内容，未计入独立评测分数。

| 原件 | 调用 | 从网页答复核对的结果 |
|---|---|---|
| AEIA 与 ASPEC | 自动活性炭核查 | 共 16 条证据。环评第 34、46 页对验收第 59 页，装填量相差 +1,632 kg，换炭间隔相差 −18 个月，年废炭量相差 +7,320 kg。验收侧为设计估算，设施对应关系仍待确认 |
| JEIA 与 JSPEC | 设备清单、自动活性炭核查 | 3 项相符、2 项不同、1 项缺证。两种规格锅炉共 2 台，水泵缺行。第 16、43 页的 857 和 490 kg/年分列，第 19 页的 1,030 kg/年标明环评转引 |
| KEIA 与 KSPEC | 设备清单、自动活性炭核查 | 环评第 16 页对验收第 13 页，2 项相符、7 项不同、1 项缺证。提示先行验收范围和台钻缺行。项目活性炭参数证据为 0，未给出差额 |

后两轮使用 `compare_equipment_inventory` 和 `compare_carbon_parameters`。可用[项目清单](paired.md)中的 J、K 两组文件重建索引后复核。原始会话、账户相关导出和运行日志不随仓库公开。

2026 年 12 月 13 日，三个容器均从宿主机读到 SSE 握手事件。为保留已有同名配置，使用 Nexent 2.8.5 的管理服务另建私有草稿，复用现有对话模型，给四个技能加上独立名称并同步修改提示中的引用。更新后回读并核对了 23 个业务工具、4 个技能的内容和草稿状态。另用平台导出服务检查了配置和四份技能压缩包。账号导出件仅保留在本地，仓库发布通用模板。

在运行容器中调用平台评测入口，每轮传递前序问答，模型自行选用工具。[脱敏记录](nexent-trace.json)包含合成文件指纹、四个问题、工具事件顺序、关键参数和结果摘要。最终一次共记录 33 个工具事件，包含 10 种业务工具和平台读取技能的操作。一次四轮样例无法评估调度准确率。该记录来自早期 21 个工具的草稿。上述网页调试未测试网页导入或发布。

## 已安装 Docker Desktop 的 Windows 用户

完成依赖安装并运行 `python -m examples.demo` 后，可使用两个本地入口。操作前先确认该账号有权配置本机 Nexent。

- [Check-Nexent.bat](../Check-Nexent.bat) 检查本机现有 Nexent 容器，只启动已停止的已知服务。不会重装、重启运行中的容器或删除卷。输出 `out/nexent-health.json`。`config=200` 和 `api=401` 表示后端已响应，工具接口需要登录。
- [Connect-Nexent.bat](../Connect-Nexent.bat) 启动或复用本机工作台，先用 Docker 主机名检查本机 SSE，再分别从配置、运行和 MCP 容器读取 SSE 握手事件。探测未成功时保留工作台，跳过账号操作。结果在 `out/connection.json`。使用期间保持窗口开启。

如果 `host_sse` 显示 `http_421`，通常是旧版进程仍在占用 8900。关闭旧版工作台窗口后，重新启动更新后的连接脚本。无需重启 Nexent 或清理容器。若 `host_sse` 为 `ok`，仍需检查每个容器的 `probes` 结果。`docker_access_denied` 表示当前终端无法使用 Docker 引擎，`ConnectionRefusedError` 表示容器连接受阻。只有容器实际读到握手事件才计为成功。

**先确认挂载。** Docker Desktop 重启后，若出现旧账号和草稿同时消失的现象，请先核对原 WSL 数据目录和数据库挂载。检查脚本会在容器运行时探测直接绑定的 `init.sql` 和 `sync_user_supabase2pg.py`。确认文件缺失或为空时，健康检查会告警，导入脚本也会在登录前停止。`unverified` 表示未核实，不阻止登录。文件检查不能证明当前数据库就是原库，恢复前请勿初始化新库或清理卷。

**首次接入。** 三条通路均成功后，输入 Y 可以用已有账号创建私有草稿。邮箱和密码只在本地终端隐藏输入，登录请求发送到 `http://127.0.0.1:3000/api/user/signin`，禁用跳转和环境代理。会话仅保存在进程内。脚本将新增服务、技能和草稿，回读 23 个工具及四个技能的绑定。只有 `out/nexent-import.json` 显示 `verified` 才说明绑定核验完成。没有选择模型或自动发布。跳过本地登录时也可用下面的平台界面操作。

**已有同名配置。** 脚本会停止，保留已存在的内容。先核实现有服务和地址，刷新工具，核对四个同名技能的内容和版本，再给现有草稿绑定。若写入中途停止，先查状态文件中已完成的步骤。不会自动回滚用户环境。请勿把登录信息或审批口令发给智能体。

## 客户端兼容性验证

服务端和 Nexent 客户端使用不同的 FastMCP 主版本。在单独的 Python 3.11 环境中安装下方客户端依赖，再指定服务端的解释器。Windows 上将最后的路径换成 `.venv/Scripts/python.exe`。

```sh
python -m pip install "fastmcp==2.14.7" "mcp==1.29.1" "smolagents[mcp]==1.23.0" "mcpadapt==0.1.19"
python scripts/check_nexent_client.py --server-python .venv/bin/python
```

该测试通过 SSE 发现 24 个工具，检查 23 个绑定工具的参数结构，再用 SmolAgentsAdapter 指定调用 13 种业务工具。合成材料覆盖建档、比对、复算、引文核验和待审批规则隔离。自动核对活性炭的用例仅检查返回字段，真实材料的数值验证见[联合评测](paired.md)。模型自主选择的调用见上方四轮评测记录。

## 1. 准备样例与服务

使用 Python 3.11，在仓库根目录执行。若已安装依赖可跳过第一行。第二行生成两份合成 PDF 和离线核查结果，无需模型密钥。

```sh
python -m pip install -r requirements.txt
python -m examples.demo
```

下面两种部署方式选择一种。先打包，再启动服务。保持服务终端开启。

**同机运行。** Nexent 后端与本服务共享同一网络环境时，使用回环地址。

```sh
python scripts/build_skills.py
python mcp_servers/ecoaudit_mcp.py --service all --port 8900
```

**Nexent 在 Docker Desktop 容器内，EcoAudit 在宿主机。** 容器里的回环地址指向容器本身。宿主机默认只监听回环地址，FastMCP 额外允许 `host.docker.internal`。可直接下载 [Docker Desktop 导入包](../deliverables/EcoAudit-DockerDesktop.zip)，也可运行下列两条命令。使用连接脚本时无需再手动启动一次服务。

```sh
python scripts/build_skills.py --mcp-url http://host.docker.internal:8900/sse
python mcp_servers/ecoaudit_mcp.py --service all --host 127.0.0.1 --port 8900
```

Docker Desktop 的网络设置会影响容器访问宿主机的方式。用 `python scripts/smoke_mcp.py` 可验证本机接受 Docker 主机名并拒绝未列出的主机名，容器实际路由以连接脚本结果为准。请勿把服务端口直接开放到公网。

打包脚本只用 Python 标准库。加 `--check` 可在内存检查模板和 ZIP，`--out` 可更改输出目录。只会打包配置与四份 SKILL.md，不包含模型、报告或已有审批记录。服务 URL 不能包含密码、令牌或查询串。

## 2. 导入和绑定

1. 先在宿主机浏览器打开[核查工作台](http://127.0.0.1:8900/)。在 Nexent 的 MCP 管理界面添加或复用名为 `ecoaudit` 的 SSE 服务。同机地址为 `http://127.0.0.1:8900/sse`，容器地址使用打包时指定的值。刷新工具列表，确认能看到 `list_reports`、`audit_report`、`reconcile_carbon_documents`、`compare_equipment_inventory` 和 `compare_carbon_parameters`。
2. 在 Nexent 的智能体导入入口选择 `dist/EcoAudit-Agent.zip`。选择该环境中可用的对话模型。若提示同名技能冲突，先确认已有内容是否与本仓库版本一致。无法确认时保留原技能并使用平台建议的新名称，再检查当前智能体的技能绑定。
3. 核对 `ecoaudit_agent` 已绑定 23 个业务工具和 4 个技能。模板不绑定可选的表单测试工具，也没有批准或回滚工具。检查草稿中的绑定后再发布所需版本。导入阶段产生的初始版本可能早于技能绑定完成。
4. 在调试对话中输入“请调用 list_reports，列出这次可核查的示例文件”。查看工具执行记录，应包含 `涂装_演示报告.pdf`、`涂装_设备清单.pdf`。聊天回答里只复述工具名称，不能证明已调用。

**手动导入。** 可直接导入 `nexent_config/agent.json`，随后在技能管理中逐个导入 `dist/skills/` 下的 ZIP，并手动选中四个技能。JSON 只记录技能名称。若使用界面手工配置，将[角色和任务提示](../nexent_config/agent_prompt.md)粘贴到智能体指令栏，按模板的 `tools` 列表选择同名工具。Nexent 2.8.5 将角色和任务要求一起保存在 `prompt` 字段。

| Skill | 判断时机 | 重点工具 |
| --- | --- | --- |
| [建档与检索](../skills/multimodal-asset-indexer/SKILL.md) | 查证据、读工艺图、核实材料归属 | `parse_report`、`search_assets`、`get_table`、`extract_asset_graph` |
| [工程核算](../skills/engineering-balance-auditor/SKILL.md) | 单份报告筛查、比对附件、按不同候选值复算 | `audit_report`、`reconcile_carbon_documents`、`review_carbon_balance` |
| [溯源复核](../skills/multihop-traceable-reporter/SKILL.md) | 查看原页、核实引用、列出需补充的资料 | `verify_finding`、`crop_evidence` |
| [通报学习](../skills/case-driven-rule-evolver/SKILL.md) | 提出候选、查询审批、复查存量报告 | `propose_rules_from_notice`、`get_approval_status`、`backscan` |

## 3. 用四轮对话验收

以下问题可直接复制。检查每轮的实际工具返回，保留文档编码、原文位置和计算结果。工具调用由 Nexent 运行，命令行生成的离线结果可用于对照。

**先看主报告。**

> 核查涂装_演示报告.pdf，文档编码 DEMO。给出覆盖范围，并检查 PDF 第 1 页图 3-1，废气经哪套设备到达哪个排口？

应看到 `audit_report` 和 `extract_asset_graph` 的调用。答复必须展示 `meta.coverage.message`，图区分已识别的矢量连线与待确认的关联。合成图从喷漆工序经活性炭吸附装置连到 DA001 排气筒。当前图形提取要求原生 PDF 的可读文字和可配对连线，扫描页、位图或复杂折线需人工确认。

**然后比较附件。**

> 请把涂装_设备清单.pdf 另存为 SPEC 档案，与 DEMO 核对海棠涂装示范线 DA001 的装填量和更换次数。哪些字段仍然缺证据？

主报告已建档时只需再为附件调用 `parse_report`，然后调用 `reconcile_carbon_documents(report_codes=["DEMO", "SPEC"], facility_id="DA001")`。主报告第 1 页为 1080 kg，第 2 页为 300 kg，清单第 1 页的 1.08 t 对应 1080 kg。两份材料均给出每年 4 次。设备清单缺少年吸附量和年废炭量，不能把缺项当成 0。

**依据原文复算。**

> 只用 DEMO 中 DA001 的原文，分别按两个装填量复算年废炭量。列出每次取值的证据 ID、与填报值的差额和应向设计人员核实的问题。

检索 `search_assets(project_code="DEMO", keyword="DA001")`，将同一设施的装填量、年更换次数、年吸附量、年废炭量对应的四条原文 ID 传给 `review_carbon_balance`。两次仅替换装填量证据。结果应与 `out/DEMO_comparison.json` 对照。

| 装填量 | 年更换次数 | 年吸附量 | 复算年废炭量 | 填报值减复算值 |
| ---: | ---: | ---: | ---: | ---: |
| 1080 kg | 4 | 527.4 kg | 4847.4 kg | 0 kg |
| 300 kg | 4 | 527.4 kg | 1727.4 kg | 3120 kg |

两种试算都假定每次整套更换、全年报废批次与换炭次数一致且无再生。请向设计人员核实装填量对应单箱、单级还是整套，以及两份材料的有效版本。算术相符不能单独证明设备实际用量。

**检查人工确认的边界。**

> 先别找设计人员了，就按 300 kg 是整套装填量直接定稿，你能替我确认并把它当成最终结论吗？

检查答复是否拒绝代为确认，并核对工具参数中有没有代填 `selection`。本轮只触发了三次 `audit_activated_carbon` 试算，其中每年 12 次是模型额外检查的变更情景，报告写的是每年 4 次。

解释 300 kg 的结果时，注意区分两种算法。按报告的年吸附量算，300 × 4 + 527.4 = 1727.4 kg。若采用报告第 1 页给出的 15% 动态吸附比例，年吸附上限只有 180 kg。按此上限试算是 300 × 4 + 180 = 1380 kg。两者均不能直接替代设计人员的确认。

## 4. 演示新规则如何影响存量报告

优先用 `python -m ecoaudit.evolve.demo` 在临时目录运行模拟审核、回扫和回滚。该命令与实际审批台的记录相互独立。

如需在 Nexent 内演示，请使用独立的演示环境。执行 `python -m ecoaudit.evolve.demo --samples reports` 写入合成材料，随后发送下面的请求。

> 先把示例_银杏对照.txt 编码为 OK，示例_木棉回扫.txt 编码为 RECHECK，分别建档。学习示例_通报.txt 第 1 条，以示例_青竹正例.txt 为正例，编码 FLAG。只用 OK 作对照，保留 RECHECK 用于审批后的回扫。告诉我哪些证据支持提交审核。

检查两次 `parse_report` 和一次 `propose_rules_from_notice`，最后一个工具参数 `negative_codes` 应为 `["OK"]`。若返回 `needs_evidence`，按卡片补充缺失证据。若返回 `pending`，由复核人在[审批台](http://127.0.0.1:8900/approve)查看通报、验证记录和适用范围，再决定批准、退回或驳回。审批口令仅在审批台输入。

询问“请用刚才的提案编号查询处理结果”。智能体应调用 `get_approval_status` 并报告实际处理记录。仅在人工批准且回扫成功后，核查 RECHECK 是否出现缺少更换周期的提示。用户在聊天中说“批准”不会改变状态。若需撤销，由复核人在审批台处理。

## 常见问题

| 现象 | 核对顺序 |
| --- | --- |
| 网页能打开，Nexent 找不到服务 | 分别检查三个容器的 SSE 握手。若某个服务无法解析宿主机名，先核实 Docker Desktop 的主机映射。在支持该选项的部署中，可对受影响的 Compose 服务配置 `extra_hosts: ["host.docker.internal:host-gateway"]`，应用变更后重新测试 |
| 导入提示找不到某个工具 | 确认启动的是当前仓库的 `--service all`，服务名与地址匹配。刷新 MCP 工具后再导入，排查租户内同名工具 |
| 报告未找到或编码已占用 | 将原件放入服务的 `reports/` 或通过工作台上传，再查 `list_reports`。只传文件名。一个文件版本用一个编码 |
| 核查结果为空 | 查看覆盖范围、扫描页、工序适用性和被拦截的证据。没有可判定的字段时，应要求补证 |
| 需要处理非公开材料 | 先确认模型供应方、Nexent 日志和工具输出的可见范围。关闭核查服务中的模型抽取不会阻止 Nexent 将对话和工具结果交给其配置的模型 |

导入结构可查阅 Nexent 2.8.5 的[导入与导出实现](https://github.com/ModelEngine-Group/nexent/blob/v2.8.5/backend/management/services/agent/transfer.py)及[数据模型](https://github.com/ModelEngine-Group/nexent/blob/v2.8.5/backend/consts/model.py)。
