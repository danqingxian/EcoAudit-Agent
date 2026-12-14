# 环评智核 · EcoAudit-Agent

**初赛产品设计 · 园区环保管家版（待审）**　[这周先去哪家厂，到了现场查什么？](docs/phase1/README.md) · [离线演示](docs/phase1/walkthrough.html) · [公开案例与依据](docs/phase1/research.md) · [五阶段计划及本轮修订](docs/EcoAudit_3.0_Preliminary_Plan.md)

以下是现有运行版本的说明。第一阶段的交互原型与拟议流程还没有接入运行版本。

**面向工业涂装项目的环评送审前复核助手**　｜　华为 ICT 大赛创新赛 · 赛题三　｜　ModelEngine Nexent

**Day 11–12**　[自然提问与冻结盲测验收](docs/day11-12.md) · [单体与分层实机对照](docs/day11-12-orchestration.md) · [四级消融](docs/day11-12-blindtest.md) · [真人建图计时](docs/day11-12-effort.md)

**v2.1 升级分支**　[1+4 真机验收与原生导出步骤](docs/day9-10.md) · [四条轨迹核验记录](docs/day9-10-traces.json) · [原生知识库](docs/day9-10-kb.md) · [六个渐进式技能](skills/v2)。下方现成导入包保留单智能体基线，五智能体部署请使用 [v2 部署脚本](scripts/verify_nexent_team.py)。

一份环评报告中，计算活性炭更换周期时用了 **1,080 kg**，隔页的设备参数表却写着 **300 kg**。编制人员送审前要弄清楚，两个数各指哪部分设备？按照这套更换计划，能否支撑报告填写的年削减量？如果改了装填量，固废表又该怎么核对？

环评智核把散落在正文、表格、工艺流程图和附件里的证据放到一起。工程师可以查看原页和单元格，按不同假设复算，记录需要向设计人员确认的问题，导出一份带出处的复核记录。

[**下载离线交互演示**](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/EcoAudit-Demo.html) · [**开发设计文档（Word）**](deliverables/EcoAudit-Design.docx) · [**Nexent 同机导入包**](deliverables/EcoAudit-Agent.zip) · [**Docker Desktop 导入包**](deliverables/EcoAudit-DockerDesktop.zip) · [**十份公开报告实测**](docs/validation.md) · [**选题复审与开源项目对照**](docs/review.md)

## 核对同一项目的设备清单和活性炭参数

[下载伟强项目逐行核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-A.html) · [六组环评与验收材料的首次测试和回归](docs/equipment.md) · [环评与采购标书](docs/procurement.md) · [涂装参数复核](docs/coating.md)

台州伟强项目的环评第 16 页列了 20 台冲床，验收第 14 页列了 12 台。两个表都写了 1 个水性漆喷漆房，验收备注却把房内喷枪改成了 1 把。用浏览器打开核对页，选择「变更备注待核」查看原文位置。设备数量变化需结合建设阶段和变更依据复核。

[下载伟强项目活性炭核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Carbon-A.html) · [新项目首次测试、修复与回归](docs/paired.md)

同一项目环评第 34 页写明单箱约 900 kg、三箱共 2,700 kg。验收第 59 页脚注引用的设计值为 4,332 kg。两份文件记载的总量相差 1,632 kg，现场装填量仍需查运行台账。

六组新项目分四轮首次测试，设备严格命中 0/159，活性炭证据覆盖 6/31。修复跨页表头、合并单元格、项目名称和计量口径后，原样本复测分别为 156/159、31/31。设备数量差异检出 12/14，剩余两行因型号冲突待核。新格式仍需人工检查漏表情况，具体见[逐项结果与原件](docs/paired.md)和[Nexent 网页实测](docs/Nexent.md)。

安装依赖后，依次传入完整环评和验收 PDF，无需指定页码、排口或数值。

```sh
python scripts/compare_equipment.py eia.pdf acceptance.pdf --out out/my-case
```

打开 `out/my-case/comparison.html` 看设备数量和变更备注，打开 `carbon.html` 看装填量、换炭间隔、频次和年废炭量。两份同名 JSON 保留原件指纹及证据编号。项目名无法唯一匹配时停止比对。缺少共同设施编号时，参数差异仅供项目层面复核。

## 先看一个复核过程

下载页首的离线交互演示，用浏览器打开即可。演示中的“海棠涂装示范线”及两份 PDF 都是合成材料。打开「跨文件核对」，查看 DA001 的三条装填量证据。设备清单的 1.08 t 与报告第 1 页的 1,080 kg 相符，第 2 页的 300 kg 仍需核实。

假设每批整套更换，全年使用 4 批，吸附比例按报告的 15% 取值，需吸附的有机物为 527.4 kg/年。

| 每批整套装填量 | 年吸附上限 | 与目标的差额 | 应核实的问题 |
| ---: | ---: | ---: | --- |
| 1,080 kg | 648 kg | 余 120.6 kg | 清单和正文的设备范围是否一致 |
| 300 kg | 180 kg | 缺 347.4 kg | 300 kg 是否仅指单箱或单级 |

同一处改动会影响废炭量。「跨文件核对」先按填报值做算术检查，300 × 4 + 527.4 = 1,727.4 kg。这个假设超过了设备在上述条件下的吸附能力。「疑点详情」把吸附量限制在 180 kg，得到 300 × 4 + 180 = 1,380 kg。两种结果的区别在于是否考虑了吸附上限。遇到再生回用、跨年库存或分批换炭，需要另行确认物料去向。

## 本地运行

推荐 Python 3.11。完成依赖安装后，合成示例、规则核查、工作台和本地测试均可离线运行，无需模型密钥。

```sh
git clone https://github.com/danqingxian/EcoAudit-Agent.git
cd EcoAudit-Agent
python -m venv .venv
```

Windows PowerShell 在项目目录执行以下命令。macOS 或 Linux 可先运行 `source .venv/bin/activate`，再将下方的 `.\.venv\Scripts\python.exe` 换成 `python`。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m examples.demo
.\.venv\Scripts\python.exe mcp_servers/ecoaudit_mcp.py --port 8900
```

打开[示例报告](http://127.0.0.1:8900/report/DEMO#comparison)或[上传自己的材料](http://127.0.0.1:8900/upload)。服务保留在前台，按 Ctrl+C 结束。下次可以直接运行 `start_mcp.bat` 或 `./start_mcp.sh`。示例的 `DEMO`、`SPEC` 编码留给演示使用，实际文件的每个版本请分配独立编码。

下列命令均在已激活的虚拟环境中运行。只核查一份文件时可直接使用命令行。

```sh
python -m ecoaudit.cli "reports/涂装_演示报告.pdf" --code CHECK01 --out out --no-llm
```

输出包括 `out/CHECK01_疑点清单.md`、证据截图、原文索引及可供程序读取的 JSON。需部署容器时，仓库提供 `docker compose up --build` 配置，报告、结果和规则存放在独立卷中。本次验收使用本机 Python 环境。

### 自动核查缺少证据时

本地工作台的[人工选证复算](http://127.0.0.1:8900/report/DEMO#supplement)会列出候选原文、页码、单位及不可选的原因。先把同一设施的装填量、年报废批数、年吸附量和年废炭量选齐，再确认设备范围和计量口径。系统保留原件指纹，原件被替换后要求重新建档。结果可连同证据导出。离线 HTML 只演示既有核查结果。

Windows 上已有 Nexent 的用户可查看[Docker 连接与私有草稿配置](docs/Nexent.md)。前端有响应时，仍需分别确认后端、容器到 MCP 的连接、登录后的工具绑定以及模型实际调用。

## 赛题要求如何落到业务上

| 能力 | 本项目的实现 | 可检查的证据 |
| --- | --- | --- |
| 异构材料识别 | PDF、Word、TXT 共用核查规则，PDF 保留原页、文字行和单元格，识别部分矢量流程图 | [工艺图的节点、箭头与候选关系](docs/asset-graph.md) |
| 低资源领域知识更新 | 从少量工序、物料、因子和工程参数出发，用通报提出候选规则，要求原报告与适用对照，审核后再回查旧报告 | [领域知识](ecoaudit/knowledge/) · [规则验证与版本记录](ecoaudit/evolve/) |
| Nexent 编排 | 4 个技能分工建档、核算、溯源、规则更新。MCP 服务可见 24 个工具，模板绑定其中 23 个业务工具 | [接入与验收对话](docs/Nexent.md) · [智能体模板](nexent_config/agent.json) |
| 跨文档推理与追溯 | 自动核对环评与验收中的设备数量和活性炭参数。已知设施编号时可按编号核对附件，保留原值、换算和复核条件 | [整份文件核对](docs/paired.md) · [按设施编号比对](ecoaudit/reconcile.py) · [按原文选证复算](docs/supplement.md) |

在 Nexent 中可试问「请核对演示报告和设备清单中的 DA001。哪一个装填量得到附件支持？请保留另一种口径，列出原页、计算过程和需要补充的材料。」

**本机联调结果。** Nexent 2.8.5 的三个容器均连通工作台。私有草稿绑定了 23 个业务工具和 4 个技能。早期版本通过 Nexent 运行服务完成[四轮评测对话](docs/nexent-trace.json)，在两份合成材料上读图、核对附件、用两组原文证据复算，并在用户要求直接定稿时保留了人工确认。另在[网页调试](docs/Nexent.md)中核对真实设备清单，确认数量列及变更备注对应的单元格编号。私有草稿未发布。

## 验证与复现

```sh
python -m pytest -q tests
python scripts/smoke_mcp.py
python -m ecoaudit.evolve.demo
python scripts/build_skills.py --check
```

公开仓库自带合成测试。需要外部原件的测试会显示跳过。另用十份公开 PDF 验证了实际处理范围，其中淮南报告第 135、137 页分别列出 1 和 2 吨/年的废润滑油。新增的两份迁建报告暴露了跨期误报。在区分原有与迁建工程后，保留了对计量口径的追问。纯扫描件返回未读取到有效文字。[实测记录](docs/validation.md)列出各份报告的原件链接、散列值、页码和结果。程序测试通过数不代表行业检出率。真实设备表另做[按项目留出的测试](docs/equipment.md)。其中部分首次测试整组未能识别，修复后的回归结果单独列出。

`python scripts/build_preview.py` 生成离线演示，`python scripts/build_skills.py` 生成导入包。安装 `python -m pip install "python-docx>=1.1,<2"` 后可运行 `python scripts/build_design.py` 生成设计文档。新文件都写入 `dist/`，仓库中的 [deliverables](deliverables/) 保留发布时的副本。

## 使用边界

- 目前聚焦工业涂装的活性炭治理及关联固废，另有部分物料平衡、危废代码和评价因子检查。所有疑点由专业人员确认。**零疑点不等于整份报告通过。**
- 扫描件需要先做 OCR。图像中的箭头、复杂折线和缺少设备标识的多设施数据仍需人工核对。Word、TXT 页码可能是估算值。
- 地方文件和工程参考值有适用条件，不能当作全国统一限值。规则发布和回滚由人在审批台操作，聊天指令不能批准规则。
- 本地服务默认只监听回环地址。只处理有权使用的文件，勿向公网开放。连接 Nexent 或自行启用模型后，片段可能进入模型服务或日志。真实 PDF、私有运行记录、审批记录和模型密钥均不随仓库分发。

源码按 [Apache-2.0](LICENSE) 发布。外部报告及引用文件的权利归相应权利人所有。
