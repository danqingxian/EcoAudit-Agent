# EcoAudit-OS 2.0：百倍升维总纲与工程重构作战蓝图

**项目全称**：环评智核 2.0（EcoAudit-OS）——基于 `VeriGraph-Core` 神经符号内核的工业全周期存量资产认知与反事实合规决策智能体

**参赛赛道**：华为 ICT 大赛 · 创新赛【赛题三：基于华为 ModelEngine Nexent 打造可进化决策智能体】

**工程基准仓**：`https://github.com/danqingxian/EcoAudit-Agent`（无损承接现有 30 个 `pytest` 测试套件与 16 套真实公开工程原件资产）

## 一、 顶层破局：什么是真正的“100 倍升维”？

现有项目之所以让人感到“格局局促、业务别扭、不像智能体”，根本原因在于它被困在了“单点被动查错脚本（1x）”**的思维牢笼里：拿着离线正则去比对两份 PDF 里冲床有几台、活性炭填了多少千克，既没有激活企业沉睡的跨周期数据资产，也没有给出任何**“决策（Decision）”**，更主动放弃了赛题点名的**“低资源半自动化本体构建”**与**“跨行业迁移”。

要把项目做到 **100 倍好**，绝对不是去堆砌跑不通的空中楼阁，而是完成从 **“静态表格找茬工具”** 到 **“神经符号工业资产数字账本 + 反事实合规决策大脑”** 的五维范式跃迁：

| 核心维度 | 1x 仓库现状（防御性脚本） | 10x 常规修补（及格线参赛队） | 100x 降维打击目标态（国赛冲冠级 EcoAudit-OS 2.0） | 
| ----- | ----- | ----- | ----- | 
| **资产组织视角** | 孤立 PDF 文件对比（甚至出现“送审前对比竣工验收”的业务错位） | 改口叫“历史文档检索 + 单报告审核” | **物理设施时空数字账本（Temporal Asset Graph）**：以园区/企业物理产线与治污单元（如 `DA001`）为锚点，穿透挂载**环评批复—采购标书—排污许可—竣工验收**四态存量资产，自动执行国家《重大变动清单》量化分级预警 | 
| **决策智能深度** | 只报错不给解（输出“1,080 kg 与 300 kg 不一致，请人工核实”） | 用大模型写一段泛泛的文字整改建议 | **反事实合规修复沙盘（Counterfactual Sandbox）**：在守恒约束网络上反向求解 **Pareto 最小代价整改处方**，并自动推演**跨章节级联波及图（Blast Radius）**——改 1 个参数，精准定位全书哪 6 张关联表需同步重算 | 
| **知识图谱与低资源算法（25%）** | 写死 3 个因子（TP/氟化物/镍）静态字典 + 1 部江苏地标 JSON，主动放弃本体扩写 | 用大模型 Prompt 抽三元组塞进图库，幻觉高、无原创算法 | **首创 `PhyReg-Onto` 神经符号本体引擎**：① 法规条文自动编译为多级从严偏序超图（`SUPERSEDES`）；② **物理守恒残差自监督消歧**（用物料/热力学守恒闭合度替代人工标注筛选低资源实体对齐）；③ 图覆盖信息增益主动学习人机确认 | 
| **Nexent 编排耦合（25%）** | 单 Agent 平铺硬塞 23 个工具，主打 `--no-llm` 离线运行，架空平台 | 单 Agent 调几个 MCP 工具 + 简单 RAG | **Nexent `1+4` 假设驱动认知编排**：1 个主控决策 Agent + 4 个专精 Sub-agents + **Nexent 原生混合知识库**联动，跑出“知识库查法规 $\rightarrow$ 算账发现残差 $\rightarrow$ 生成冲突假设反向跨文档补证 $\rightarrow$ Reiter 碰集剪枝 $\rightarrow$ 像素级溯源门禁”双螺旋闭环 | 
| **能力沉淀与跨界（25%+10分）** | 锁死“工业涂装活性炭”，跨行业迁移为 0 | 换一套提示词假装能审医疗或金融文本 | **抽离行业无关内核 `VeriGraph-Core` + 声明式领域包（Domain Pack）**：底层“单元格 `Asset_ID` + 守恒 HS-tree 诊断 + 反事实修复 + 像素溯源”完全通用；仓库直接内置**环保环评旗舰包 + 先进制造 BOM 稽核包 + 政务财政决算勾稽包**三域实测闭环 | 

## 二、 五大“百倍级”核心创新设计（逐项锁死赛题采分命门）

### 支柱一：物理产线四态时空账本 + 反事实合规修复沙盘（重塑“业务价值验证 25%”）

#### 1. 激活沉睡存量资产的真实路径：建设项目全周期“四态穿透”稽核

在生态环境评估中心、工业园区管委会及大型制造集团 EHS 部门的档案库中，长期沉睡着同一企业跨越数年的异构文档：**① 环评批复稿（设计承诺态）** $\rightarrow$ **② 设备采购技术标书（工程采购态）** $\rightarrow$ **③ 排污许可证副本（法定许可态）** $\rightarrow$ **④ 竣工环保验收监测报告（建成实测态）**。

* **无损升华现有代码**：仓库中现有的 `ecoaudit/equipment*.py`（台州伟强等 6 组环评 vs 验收设备核对，`156/159` 命中）、`carbon_compare.py`（`31/31` 活性炭参数覆盖）以及 `scripts/verify_procurement.py`（环评 vs 采购标书核对）全部保留，统一收编进“全周期时空资产对齐引擎”。

* **法定重大变动自动界定**：当跨文档穿透发现“冲床由 20 台变为 12 台、喷漆房喷枪变更、活性炭总装填量由设计 4,332 kg 缩水至 2,700 kg”时，智能体不再只吐出一张静态 HTML 差异表，而是联动《污染影响类建设项目重大变动清单（试行）》规则库，从**生产能力增幅、产污工序变化、治理设施处理效率/规模负向偏离**三个维度输出法定决策结论：**【属于非重大变动（纳入验收报告说明）】**、**【触发重大变动预警（须重新报批环评，严禁未批先验）】** 或 **【口径/分期差异待补运行台账】**。

#### 2. 从“查错智能体”进化为“决策智能体”：反事实合规修复引擎（Counterfactual Repair Engine）

审出错误只是业务的起点，**如何以最小工程与合规代价修好错误**才是真正的决策痛点。基于现有的 `ecoaudit/reason/ledger.py` 约束网络，新增反向求解模块 `ecoaudit/reason/counterfactual.py`：

* **数学形式化定义**：设报告填报变量向量为 $\mathbf{x}^0 = (x_1^0, \dots, x_n^0)$，守恒等式与法规不等式约束集为 $\mathcal{C} = \{g_k(\mathbf{x}) = 0, h_m(\mathbf{x}) \le 0\}$。当检测到冲突（$\mathbf{x}^0$ 违反 $\mathcal{C}$）且 Reiter 碰集树给出高后验根因变量子集 $S^* \subseteq \{1,\dots,n\}$ 时，求解最小扰动合规修复问题：
  

  $$
  \min_{\mathbf{x}} \sum_{i=1}^{n} w_i \cdot \mathbb{I}(x_i \neq x_i^0) + \lambda \sum_{i=1}^{n} c_i \left(\frac{x_i - x_i^0}{x_i^0}\right)^2 \quad \text{s.t. } g_k(\mathbf{x}) = 0,\; h_m(\mathbf{x}) \le 0
  $$

  
  其中 $w_i$ 为修改第 $i$ 项数据的业务固定成本（例如修改正文笔误成本极低 $w_i=1$，变更已采购设备规格成本极高 $w_i=100$），$c_i$ 为工程经济成本弹性系数。

* **跨章节级联波及图（Blast Radius Tracing）**：由于每个变量节点均绑定了精确的 `Asset_ID`（页码、表号、单元格坐标），一旦选定某套修复方案（例如将 `DA001` 年换炭批次由 4 批调增至 12 批以满足 527.4 kg/a 有机物削减需求），引擎沿约束超图做有向传播，自动列出《全书联动修改清单》：

  1. 第 3 章工程分析表（更新换炭频次与动态吸附核算式）；

  2. 第 4 章固废产生与处置汇总表（废活性炭 `900-039-49` 产生量由 1.38 t/a 联动更新为 4.13 t/a）；

  3. 第 5 章危废暂存间贮存能力校核段（校核最大贮存周期与面积是否仍满足《危险废物贮存污染控制标准》）；

  4. 第 7 章环保运行费用概算表（联动调增年换炭与危废委外处置费）。

### 支柱二：`PhyReg-Onto` 低资源神经符号本体构建与动态标准对齐引擎（正面封顶“算法创新性 25%”）

彻底终结 `rules.py` 中“仅硬编码 `TP`、`氟化物`、`镍` 三个因子且不自动扩写”的短板，新建 `ecoaudit/ontology/` 包，打造具有鲜明学术原创性与低资源效率优势的四层动态领域知识图谱（持久化为带版本快照的 `NetworkX` 属性超图，并支持一键导出 Neo4j Cypher / JSON-LD）：

#### 1. 四层统一领域本体 Schema（约 20 类核心节点、16 类语义与约束边）

* **L1 多模态资产证据层（Asset Layer）**：`Document`（含 SHA-256 与生命周期阶段标签）、`Section`、`StructuredTable`、`TableCell`、`FlowDiagramNode`、`EvidenceAnchor`（统一 `Asset_ID`）。

* **L2 物理与工程实体层（Engineering Layer）**：`ProductionLine`、`ProcessStep`（工序）、`RawMaterial`（原辅料/MSDS 组分）、`PollutantFactor`（污染因子）、`AbatementFacility`（治理设施）、`DischargeOutlet`（排口）、`HazWasteStream`（危废流）。

* **L3 法规与多级标准层（Normative Layer）**：`StandardDoc`（国标/行标/省市地标/危废名录/重大变动清单）、`LimitClause`（浓度/速率/去除率限值条款）、`ExclusionCondition`（豁免与行业排除谓词），内置 **`SUPERSEDES`（版本替代）** 与 **`STRICTER_THAN`（地标严于国标动态覆盖）** 偏序推理边。初期即内置《大气污染物综合排放标准》（GB 16297）、《挥发性有机物无组织排放控制标准》（GB 37822）、江苏涂装地标（DB32/4439-2022）、浙江涂装地标（DB33/2146）、广东表面涂装标（DB44/814）及《国家危险废物名录（2025年版）》核心工业条目。

* **L4 守恒算子与进化规则层（Evolution Layer）**：`ConservationOperator`（声明式守恒方程模板）、`DiagnosticRule`（复核通报归纳规则）、`OntologyProposal`（待审批本体扩展提案）、`SnapshotVersion`（`KG_v1.0 → KG_v1.1` 不可篡改快照树）。

#### 2. 原创核心算法：物理守恒自监督本体对齐（Physics-Informed Self-Supervised Ontology Alignment）

在环评、制造、政务等低资源专业领域，最大的痛点是**没有人工标注的 NER/实体对齐训练集**，且不同编制单位写法千差万别（如“喷漆废气一级活性炭箱”、“吸附浓缩单元 A”、“有机废气二级治理设施”到底是不是同一个物理实体？“二甲苯”、“混合芳烃溶剂”、“稀释剂 VOCs 挥发份”如何对齐组分关系？）。

* **核心思想**：不依赖昂贵的人工标注语料，而是利用**工程文档天然存在的物理与化学守恒定律作为免费的“自监督验证信号（Self-Supervised Verifier）”**！

* **三步走算法流水线**：

  1. **Top-Down 法规骨架锚定 + Bottom-Up 少样本候选生成**：利用大模型在法规 Schema 约束下，从无标注存量报告（如仓库现有的 16 份真实报告）的文本、表格表头和矢量工艺流程图（`asset_graph.py`）中批量抽取候选实体别名、上下游流向边 `flow_to` 与候选参数组 $\{e_1, e_2, \dots, e_k\}$，给出初始语义置信度 $p_{\text{sem}}$。

  2. **物理守恒闭合度自监督重打分（核心创新公式）**：将候选对齐组合代入对应的声明式守恒算子（如总物料平衡 $M_{\text{in}} = M_{\text{product}} + M_{\text{gas}} + M_{\text{liquid}} + M_{\text{solid}}$、VOCs 组分挥发平衡、活性炭动态吸附—危废三角方程），计算相对守恒残差 $\varepsilon_{\text{phys}}$，更新神经符号联合后验置信度：
     

     $$
     P(A \mid \mathcal{D}, \mathcal{C}_{\text{phys}}) = \sigma\left( \alpha \cdot \text{logit}(p_{\text{sem}}(A)) - \beta \cdot \min_{c \in \mathcal{C}_{\text{phys}}} \frac{|r_c(A)|}{\tau_c} + \gamma \cdot \text{TopoConsist}(A, G_{\text{flow}}) \right)
     $$

     
     其中 $r_c(A)$ 为对齐假设 $A$ 下的守恒方程残差，$\tau_c$ 为工程容差阈值，$\text{TopoConsist}(A, G_{\text{flow}})$ 为该对齐与矢量工艺流程图节点连通拓扑的一致性得分！**能算平物理账、对上流程图的候选概念关联自动获得高置信度；算不平账的幻觉抽取被物理定律自动淘汰！**

  3. **图覆盖信息增益主动学习（IG-Driven Human-in-the-Loop）**：对处于模糊带 $[\theta_{\text{low}}, \theta_{\text{high}})$ 的候选本体节点/同义词/派生边，按确认该节点后能新解锁多少存量未解析表格行的**图覆盖增益** $\Delta \text{Cov}(e)$ 降序排列，推送至升级版 `/approve` 审批台。专家只需审核 Top-K 高增益提案即可快速完成整个细分行业的本体扩充。

### 支柱三：Nexent `1+4` 假设驱动多智能体编排与原生知识库双螺旋（拿满“编排与深度集成 25%”）

彻底改变“单 Agent 平铺 23 个工具 + 默认 `--no-llm`”的反智能体设计，深度利用 **ModelEngine Nexent v2.8.5** 的 **Sub-agents（A2A 协同）、MCP 协议、渐进式 Skills 与原生知识库（RAG）** 四大核心机制：

#### 1. `1 主控 + 4 专精 Sub-agents` 职责与工具分域挂载架构

每个子智能体上下文仅挂载 **5～7 个高内聚原子 MCP 工具**，彻底消除 `DeepSeek` 等模型在面对 20+ 相似工具时的路由错乱与多步中断（同时所有 MCP 服务仍在单进程 `ecoaudit_mcp.py` 多路由或轻量端口组下运行，内存占用 `< 1.5 GB`，完美适配总决赛单卡算力）：

| 智能体角色 | 挂载的渐进式 Skill | 专属挂载的原子 MCP 工具（共 25 个，分域隔离） | 核心职责边界 | 
| ----- | ----- | ----- | ----- | 
| **`EcoAudit-Chief`（主控决策智能体）** | `trace-decision-orchestrator` | 调用下属 4 个 Sub-agents + `verify_finding`、`crop_evidence` | 意图路由、跨子代理假设调度、最终四维证据链组装与像素级溯源门禁终审 | 
| **`SubAgent-1: Multimodal-Indexer`（多模态资产认知）** | `multimodal-asset-indexer`、`flow-topology-checker` | `list_reports`、`parse_report`、`search_assets`、`get_table`、`extract_asset_graph`、`align_lifecycle_entities` | PDF/Word/RTF 统一建档签发 `Asset_ID`、跨页续表还原、矢量+VLM 工艺流程图节点与正文排口拓扑交叉核对、跨周期设施锚点对齐 | 
| **`SubAgent-2: Standard-Ontologist`（标准本体与法规对齐）** | `multi-tier-standard-guard` | **Nexent 原生知识库检索工具** + `query_ontology_graph`、`resolve_applicable_standard`、`screen_tvoc`、`match_hazwaste_code`、`mine_ontology_candidates` | 检索 Nexent 知识库中的法规/重大变动原文，执行国标/地标从严覆盖推理、危废排除条件判定与 `PhyReg-Onto` 低资源本体挖掘提案 | 
| **`SubAgent-3: Ledger-Diagnoser`（神经符号核算与推演）** | `conservation-ledger-auditor`、`counterfactual-remediator` | `evaluate_conservation_dsl`、`compare_lifecycle_ledger`、`review_carbon_balance`、`diagnose_root_cause`、`simulate_counterfactual_repair` | 执行声明式守恒方程组核算、环评-标书-验收跨周期变动量化、Reiter HS-tree 最小碰集根因定位、最大熵减追问与反事实最小代价整改推演 | 
| **`SubAgent-4: Evolution-Governor`（规则自进化与资产回扫）** | `case-driven-rule-evolver` | `propose_rules_from_notice`、`verify_rule_triple_gate`、`get_governance_status`、`backscan_asset_repository` | 从官方复核通报归纳新规则与新本体映射、执行“正例复现+弱反例≤20%+一致性哈希”三重门禁、查询 `/approve` 审批状态并增量回扫存量档案库 | 

#### 2. 真正的“检索—推理—反向检索（Retrieve $\rightarrow$ Reason $\rightarrow$ Re-Retrieve）”双驱动轨迹

在材料 2 的调用关系图与真实 Trace 中，展示极具说服力的 **5 步认知闭环**（严禁前台一键调用 `audit_report` 黑盒脚本）：

1. **法规先行检索（Nexent 原生知识库驱动）**：用户要求复核某涂装技改项目，`Standard-Ontologist` 先查 Nexent 知识库与本体图谱，锁定适用江苏 `DB32/4439-2022`、蜂窝炭吸附上限规范及《重大变动清单》阈值；

2. **多模态初筛建档**：`Multimodal-Indexer` 提取工艺流程图（识别 `喷漆房 → 干式过滤 → 活性炭吸附 DA001 → 15m 排气筒`）及主表参数；

3. **推理触发矛盾（神经符号算账驱动）**：`Ledger-Diagnoser` 运行守恒算子发现工程表装填量 `300 kg` 无法闭合年削减量 `527.4 kg/a`，产生残差报警；

4. **冲突假设驱动反向跨文档/跨章节二次检索（Reason** $\rightarrow$ **Re-Retrieve）**：主控智能体根据 Reiter 碰集候选假设，自动指挥 `Multimodal-Indexer` 跨章节搜索“一次装填量 / 单箱 / 设备清单 / 采购标书”，在第 1 页及附件设备清单中捞出 `1,080 kg (1.08 t)` 关键补证，收窄碰集后验概率至 `89.4%`；

5. **反事实开方 + 溯源门禁放行**：`Ledger-Diagnoser` 生成两套联动整改处方与全书波及表，主控调用 `verify_finding` 逐字核验所有引文数字无截断、调用 `crop_evidence` 生成原页红框截图后交付用户。

### 支柱四：抽离通用内核 `VeriGraph-Core` 与声明式领域包（通杀“通用推广价值 + 10 分跨行业迁移附加分”）

把仓库中原本写死在活性炭上的逻辑，提炼为一套“任何存在多文档表格/文本勾稽与法规阈值约束的行业都能 30 分钟接入”的声明式架构！

#### 1. 代码分层解耦：`ecoaudit/core/`（通用内核） + `domains/`（可插拔领域资产包）

通用内核完全不知道“活性炭”或“冲床”是什么，它只认识 4 个抽象原语：

* **`AssetAnchor`**：带 SHA-256 指纹与物理坐标（页/表/行/列/图框）的多模态数据单元格；

* **`EntityAlignGraph`**：跨文档/跨阶段同名或同编号实体的时空对齐图；

* **`DeclarativeConstraintDSL`**：支持四类通用算子——`SUM_BALANCE`（加总守恒）、`RATIO_CAPACITY_BOUND`（容量/效率不等式上界）、`CROSS_DOC_DRIFT`（跨周期偏离阈值）、`CONDITION_EXCLUSION`（条件派生与豁免名录匹配）；

* **`HittingSetAndRepairEngine`**：通用的 Reiter HS-tree 根因诊断器 + 最小扰动反事实求解器 + 逐字防截断溯源门禁。

#### 2. 声明式领域算子配置示例（`domains/eco_eia/constraints.yaml` vs 跨行业迁移包）

只需切换一份 YAML 配置文件与对应的行业 `.SKILL.md`，同一套 MCP 服务即可在三大行业间无缝切换运行：

```
# 示例 1：主赛道旗舰包 domains/eco_eia/constraints.yaml（环保环评与全周期稽核）
domain_id: eco_eia_vocs
display_name: 工业环评与全周期环保资产合规稽核
lifecycle_stages: [eia_approval, procurement_spec, discharge_permit, acceptance_monitor]
operators:
  - id: OP_CARBON_CAPACITY_UPPER
    type: RATIO_CAPACITY_BOUND
    description: 活性炭年动态吸附容量上限校核
    formula: "removal_kg_yr <= fill_mass_kg * annual_batches * adsorption_ratio_s"
    tolerance: 0.03
    remediation_weights: {fill_mass_kg: 15.0, annual_batches: 5.0, removal_kg_yr: 80.0}
  - id: OP_HAZWASTE_MASS_CONSERVATION
    type: SUM_BALANCE
    description: 废活性炭危废产生量物料守恒校核
    formula: "reported_waste_kg_yr == fill_mass_kg * annual_batches + adsorbed_voc_kg_yr"
    tolerance: 0.05
  - id: OP_MAJOR_CHANGE_ABATEMENT_DROP
    type: CROSS_DOC_DRIFT
    description: 环评批复至竣工验收治污设施装填规模负向重大变动预警
    compare: {baseline_stage: eia_approval, target_stage: acceptance_monitor, metric: fill_mass_kg}
    alert_if: "(target - baseline) / baseline <= -0.20"

```

```
# 示例 2：跨行业轻量化迁移包 A domains/mfg_bom_audit/constraints.yaml（先进制造供应链稽核）
domain_id: mfg_bom_audit
display_name: 高端装备“采购技术协议—生产BOM—到货验收单”跨文档工程守恒稽核
lifecycle_stages: [technical_agreement, production_bom, arrival_acceptance]
operators:
  - id: OP_BOM_COMPONENT_CONSERVATION
    type: SUM_BALANCE
    description: 总装BOM子件定额汇总与采购合同总重/总件数守恒校核
    formula: "assembly_total_qty == sum(subcomponent_qty_i * unit_multiplier_i)"
    tolerance: 0.001
  - id: OP_ACCEPTANCE_SPEC_DRIFT
    type: CROSS_DOC_DRIFT
    description: 采购技术协议与到货验收单关键设备数量及功率负向偏离拦截
    compare: {baseline_stage: technical_agreement, target_stage: arrival_acceptance, metric: rated_qty}
    alert_if: "target < baseline"

```

> **答辩绝杀效果**：仓库中直接附带 `domains/mfg_bom_audit/`（先进制造 BOM 与到货验收稽核）和 `domains/gov_budget_audit/`（政务专项预算批复与竣工决算跨表勾稽审计）两套真实脱敏小样本与一键验证脚本 `scripts/verify_cross_industry.py`，实测证明**核心 Python 引擎代码零行修改，仅新增约 120 行 YAML 领域配置与 1 份领域 Skill，即刻完成跨行业迁移并保持 100% 像素级溯源与碰集根因定位能力**！

### 支柱五：`EcoAudit-Bench v1.0` 权威评测基准 + 双屏穿透反事实工作台（锁死“系统交互体验 + 真实数据集评测附加分”）

#### 1. 把手头的散装样本正式升格为 `EcoAudit-Bench v1.0`

你们仓库里已经有 **10 份真实公开环评报告（NJ 85 页、HN 259 页等）+ 6 组真实同项目“环评+验收”配对 PDF + 采购标书核对样本 + 错例注入引擎（`ecoaudit/reason/inject.py`）**。将其规范化整理为可开源复现的评测基准集，在开发设计文档中呈现 **4 组硬核消融实验表**：

| 实验编号 | 对比基线（Baselines） vs 本系统方案 | 核心评测指标 | 证明的核心技术论点 | 
| ----- | ----- | ----- | ----- | 
| **Exp-1：跨文档稽核与防幻觉消融** | ① 纯 LLM 长文本直读；② 传统分块向量 RAG；③ `EcoAudit-OS`（神经符号双驱动 + `verify_finding` 门禁） | 跨页/跨文档冲突检出 F1、引文数值精确匹配率（Exact Quote Fidelity）、假引文幻觉率 | 依托仓库已验证的 `156/159`（98.1%）设备对齐、`31/31`（100%）活性炭证据覆盖与防截断门禁，证明**假引文幻觉率严格压降至 0%** `[对比基线数据待实测回填]` | 
| **Exp-2：多引擎协同补盲消融** | ① 仅守恒账图；② 守恒账图 + 单点法规阈值算子 + 矢量工艺流程图拓扑核查 | 孤立参数错例检出率、图文不一致检出率、Reiter Top-1 根因命中率 | 彻底补齐单一守恒账图对孤立错数的漏检盲区，量化多模态图文+账图协同增益 `[待实测回填]` | 
| **Exp-3：`PhyReg-Onto` 低资源建图效率实验** | ① 纯人工专家标注构建本体；② 纯 LLM 零样本抽取；③ `PhyReg-Onto`（物理守恒自监督 + 信息增益主动确认） | 实体/关系对齐 F1、单位节点人工审核耗时（秒/节点）、覆盖 16 份真实文档所需人工点击次数 | 正面量化回答赛题第 3 个 25%**“低资源场景下半自动化本体构建效率优势明显”** `[待实测回填]` | 
| **Exp-4：规则自进化与存量资产激活实验** | 初始 `KG_v1.0` 静态规则库 vs 喂入省市复核通报经三重验证审批演进至 `KG_v1.3` 后执行 `backscan` | 候选规则准入精确率（弱反例误报率 $\le 20\%$）、存量报告库增量隐患检出数、版本回滚耗时 | 证明智能体具备安全可控的持续自进化与沉睡资产价值激活能力 `[待实测回填]` | 

#### 2. Studio 双屏穿透交互体验升级（在现有 `ecoaudit/studio/` 基础上轻量增强）

保留现有的本地 Web 工作台与 `/approve` 审批台，与 Nexent 聊天窗口通过深链接（Deep Link）无缝联动，重点突出三个极具视觉冲击力的交互界面：

1. **左屏：原件像素级溯源与工艺拓扑对照视图**（点击任意疑点，直接展示 `crop_evidence` 红框标注的 PDF 原页表格切片 + 矢量流程图节点高亮）；

2. **中屏：四态时空资产漂移时间轴 & Reiter 碰集根因概率榜**（直观展示某治理设施从“环评设计 $\rightarrow$ 采购标书 $\rightarrow$ 竣工验收”的参数跳变幅度与《重大变动清单》红黄绿灯定性）；

3. **右屏：交互式“反事实合规整改沙盘”与本体/规则统一审批台**（展示系统自动求出的方案 A / 方案 B 最小代价修复对比表及全书级联修改清单；审批台同时支持审核“新通报规则”与“`PhyReg-Onto` 新挖掘本体概念”）。

## 三、 现有 GitHub 仓库无损重构映射表（不破坏全部 30 个现有 `pytest`）

一切升级均采用“内核抽离 + 增量扩展 + 兼容包装”策略，确保现有全部测试绿灯通过：

| 现有仓库路径 | 现有资产评估 | 100x 升维改造动作 | 
| ----- | ----- | ----- | 
| `ecoaudit/parser/*`、`tracer.py` | 极扎实（PDF/Word/RTF 行格级 `Asset_ID`、SHA-256 指纹、防数字截断门禁、`bbox` 裁图） | **100% 保留**；将其接口注册为 `VeriGraph-Core` 的通用资产层基类，供跨行业包直接调用 | 
| `ecoaudit/asset_graph.py` | 已实现 PDF 矢量工艺流程图节点与箭头提取（`observed` / `needs_review`） | **保留并增强**：增加与正文工程表排口/治理设施节点的**图文拓扑一致性校验算子**（抓“图上有治理工序、表里漏核算”或“排口编号错配”），并支持可选 VLM 扫描图降级提取 | 
| `ecoaudit/equipment*.py`、`carbon_compare.py`、`reconcile.py` | 已在 6 组真实环评-验收配对样本上跑出 `156/159` 与 `31/31` 高精度 | **保留核心算法，升级业务语义**：封装为 `lifecycle_reconciler.py`（支持环评—标书—排污许可—验收多阶段对齐），新增 `major_change_guard.py` 对照《重大变动清单》输出法定分级结论 | 
| `ecoaudit/reason/ledger.py` | 523 行硬核 Reiter HS-tree 冲突驱动最小碰集诊断与后验归一化 | **王牌保留并向两端延伸**：前端接入 `declarative_dsl.py` 读取 YAML 通用守恒/阈值算子（不再写死单一公式）；后端新增 `counterfactual.py` 求解最小代价整改方案与全书级联波及表 | 
| `ecoaudit/knowledge/*.json`、`evolve/rules.py` | 目前最薄弱处（仅 1 部江苏地标、9 条危废、3 个硬编码静态因子字典） | **重点升维扩容**：新建 `ecoaudit/ontology/`（四层 `NetworkX` 动态属性超图 + 多省地标/国标 `SUPERSEDES` 偏序对齐 + `PhyReg-Onto` 物理守恒自监督本体挖掘器）；将本体节点提案与 `evolve/approval.py` 的快照版本树 `KG_v1.x` 打通 | 
| `mcp_servers/ecoaudit_mcp.py`、`nexent_config/*`、`skills/*` | 单 Agent 平铺 23 个工具，4 个粗粒度 Skill，提示词偏离线脚本 | **编排重构**：扩展为 25 个职责清晰的工具，在 `nexent_config/` 下提供 `1 主控 + 4 Sub-agents` 完整导入配置包与 **6 个正交 `.SKILL.md`**，配置 Nexent 原生知识库文档包（`nexent_kb_docs/`），废除前台默认 `--no-llm` 叙事 | 
| `domains/`（**新增目录**） | 目前无跨行业抽象 | **新增三域配置包**：`domains/eco_eia/`（环保环评旗舰包）、`domains/mfg_bom_audit/`（先进制造 BOM 稽核迁移包）、`domains/gov_budget_audit/`（政务财政决算勾稽迁移包） | 
| `scripts/build_design.py`、`README.md` | 仅 7 页简报，满篇防御性免责声明 | **彻底重写**：升级为旗舰开源主页 `README.md`，并分拆生成符合国赛评审规范的 **《材料 1：开发设计文档（35+ 页详版）》** 与 **《材料 2：Nexent 平台智能体设计说明与调试实操专篇》** | 

## 四、 官方提交双文档重构标准目录与答辩“黄金 5 分钟”剧本

### 1. 《材料 1：开发设计文档（Word）》标准八章结构（覆盖全部官方必含项）

1. **第一章 项目概述与行业价值闭环**：政企环保存量数据沉睡痛点、全周期四态资产激活路径、“跨文档稽核 $\rightarrow$ 根因诊断 $\rightarrow$ 反事实整改决策 $\rightarrow$ 存量回扫”业务闭环、赛题评分项逐一映射表。

2. **第二章 整体方案与 `VeriGraph-Core` 五层解耦架构**：感知解析层、四层动态知识图谱层、神经符号推理与反事实沙盘层、Nexent `1+4` 双驱动编排层、交互治理与跨行业领域包层。

3. **第三章 原始数据说明与多模态异构数据处理**：10 份公开环评报告 + 6 组环评/验收/标书配对原件 + 多级标准与复核通报原始数据构成；PDF 跨页续表还原、Word/RTF 编码清洗、矢量/VLM 工艺流程图拓扑提取与 SHA-256 单元格级 `Asset_ID` 规范。

4. **第四章 低资源领域知识图谱半自动化构建方案（核心算法专章 A）**：四层 20 类本体 Schema、多级法规标准 `SUPERSEDES` 偏序编译、`PhyReg-Onto` 物理守恒自监督实体对齐数学模型、图覆盖信息增益主动确认与版本快照回滚机制。

5. **第五章 神经符号冲突诊断、反事实推演与规则自进化算法（核心算法专章 B）**：声明式守恒与阈值算子 DSL、Reiter HS-tree 最小碰集与最大熵减序贯追问、最小扰动反事实合规修复模型与级联波及追踪、通报规则三重验证准入算法。

6. **第六章 基于 ModelEngine Nexent 的智能体构建与 MCP/Skills 深度集成**：`1+4` 主从 Sub-agents 协同拓扑、Nexent 原生知识库与 MCP 双螺旋检索-推理执行流、25 个原子 MCP 接口契约表、6 个可复用 `.SKILL.md` 分层设计、逐字像素级溯源门禁。

7. **第七章 `EcoAudit-Bench` 真实脱敏数据集评测与多行业轻量化迁移验证**：4 组定量消融实验完整数据表、典型真实项目端到端穿透案例、先进制造 BOM 稽核与政务决算审计零代码改内核迁移验证。

8. **第八章 系统交互工作台展示、开源复现指南与演进规划**。

### 2. 《材料 2：Nexent 平台智能体整体设计思路及详细说明》专篇要点

* **平台配置全景清单**：主控与 4 个 Sub-agents 的模型选型参数、System Prompt 设计原则、6 个渐进式 Skill 触发边界、Nexent 原生知识库分块与混合检索配置、MCP SSE 容器网络架构图。

* **真实调用关系图与多轮轨迹解析**：基于真实 `nexent-trace.json` 拆解“法规检索 $\rightarrow$ 算账报警 $\rightarrow$ 跨文档补证 $\rightarrow$ 碰集收敛 $\rightarrow$ 反事实处方 $\rightarrow$ 门禁裁图”完整工具调用序列。

* **硬核调试迭代经验复盘表（评委极看重的真实性证明）**：如实呈现 ① 6 组真实配对样本从首次测试 `0/159` 到修复跨页表头延续、合并单元格、计量口径后达到 `156/159` 与 `31/31` 的四轮工程排障记录；② 单 Agent 挂 23 工具注意力分散拆分为 `1+4` Sub-agents 的稳定性对比；③ Docker Desktop `host.docker.internal` SSE 握手与协议修复重试（`enable_protocol_repair_retry`）实操经验。

* **同步提交文件清单与导入复现说明**：`agent.json`（及子代理配置）、`skills/`、`nexent_kb_docs/`、`ecoaudit_mcp.py` 映射关系一览表。

### 3. 总决赛答辩“黄金 5 分钟”高潮演示剧本

* **0:00–1:30 真实跨周期爆雷揪出**：在 Nexent 拖入某真实企业《环评报告》与《竣工验收/设备清单》，智能体 20 秒穿透四态账本，不仅抓出装填量与冲床台数异动，直接亮出红灯预警——**“治污设施实际规模负向偏离超阈值，触发《重大变动清单》第 X 条，存在未批先变合规风险！”**，左侧同步弹出 PDF 原页红框裁图。

* **1:30–3:00 Reiter 根因定位 + 反事实沙盘开处方**：面对多表数值打架，展示 Reiter HS-tree 锁定最高后验病根，随后点击“生成反事实合规修复方案”——屏幕瞬间列出方案 A/B 成本对比，并高亮全书 4 个章节需联动修改的关联单元格坐标！

* **3:00–4:00 现场喂通报自进化 + 唤醒沉睡档案库**：现场输入一条最新省厅复核通报，智能体自动归纳候选规则并扩展本体节点，经三重门禁校验显示“弱反例误报率 $\le 20\%$，可提交审批”；评委在 `/approve` 点下批准，`KG_v1.1` 生成并自动 `backscan` 回扫园区历史报告库，当场揪出 2 份历史存量报告的同类隐蔽漏项！

* **4:00–5:00 30 秒跨行业降维迁移**：不改一行 Python 核心代码，现场加载 `domains/mfg_bom_audit/constraints.yaml` 制造业领域包，拖入一份《装备采购技术协议》与《到货验收单》，同一套 Nexent 智能体瞬间完成跨文档 BOM 守恒稽核与像素级溯源！全场收官！

## 五、 14 天落地排期与直接喂给 Claude Code 的分阶段施工指令（Prompts）

不要一次性让 Claude 乱改整个仓库！按以下 **4 个原子阶段**，每次复制一段指令给 Claude Code（在仓库根目录下执行），每做完一阶段跑一次 `python -m pytest -q tests` 确保零回归：

### Phase 1（第 1–4 天）：抽离 `VeriGraph-Core` 声明式算子内核 + 构建 `PhyReg-Onto` 四层知识图谱与半自动本体模块

直接复制以下 Prompt 给 Claude Code：

```
你现在是 EcoAudit-OS 2.0 的核心系统研发工程师。请严格在不破坏现有 30 个 pytest 测试用例全部通过的前提下，执行【Phase 1：声明式守恒内核抽离与 PhyReg-Onto 四层动态领域知识图谱构建】：

1. 【抽离声明式约束算子 DSL（ecoaudit/core/declarative_dsl.py）】
- 在保留现有 `ecoaudit/calc/carbon.py` 和 `ecoaudit/reason/ledger.py` 原有接口向后兼容的基础上，设计一套通用的 YAML/JSON 声明式算子加载与求值器，支持 4 类通用算子：`SUM_BALANCE`（加总守恒）、`RATIO_CAPACITY_BOUND`（容量/效率上界不等式）、`CROSS_DOC_DRIFT`（跨周期文档偏离度阈值）、`CONDITION_EXCLUSION`（条件派生与名录豁免匹配）。
- 创建 `domains/eco_eia/constraints.yaml`，将物料总平衡、VOCs 平衡、活性炭“削减量—装填量—更换频次—废炭危废量”三角守恒、单点规范经验区间硬约束（如换炭周期上限、吸附比例上限，用于兜底不参与守恒的孤立错数）以及《污染影响类建设项目重大变动清单》负向偏离阈值全部配置化，并能自动编译为 `ledger.py` 中的 `Var`、`Claim` 与 `Constraint` 对象。

2. 【构建正式的四层动态领域知识图谱与 PhyReg-Onto 半自动本体引擎（ecoaudit/ontology/）】
- 彻底改变目前仅靠 `standards.json`（单部地标）和 `rules.py` 中 3 个硬编码因子字典的做法。使用 `networkx` 构建持久化四层属性超图（`ecoaudit/ontology/graph_store.py`），涵盖 L1 资产证据层、L2 工程实体层、L3 多级法规标准层、L4 守恒与进化规则层（共约 20 类节点及 `SUPERSEDES`、`STRICTER_THAN`、`DERIVES_POLLUTANT`、`GOVERNED_BY` 等核心关系边），支持快照导出与版本回滚（与 `state/kg_version.json` 打通）。
- 扩充法规标准种子库（`domains/eco_eia/ontology_seed.yaml`）：纳入国标 GB 16297、GB 37822，江苏 DB32/4439-2022、浙江 DB33/2146、广东 DB44/814 多级排放标准（实现多级标准时效与从严自动裁决 `resolve_applicable_standard`），扩充《国家危险废物名录（2025年版）》常见涂装/化工/表面处理条目与特征污染因子本体（不少于 25 类常见工序与因子映射）。
- 实现 `PhyReg-Onto` 低资源半自动本体构建器（`ecoaudit/ontology/phyreg_builder.py`）：支持从无标注环评/验收文档的表格、正文及 `asset_graph.py` 流程图节点中抽取候选工序同义词、原辅料-污染物关联及设施参数（支持真实 LLM 接口提取 + 规则引导特征回退），创新的核心打分逻辑为：结合语义相似度、流程图拓扑一致性以及“代入声明式守恒算子后的物理残差闭合度”计算联合后验置信度，按双阈值分流（高置信自动挂载对齐，中置信生成 `OntologyProposal` 推送至 `/approve` 审批台人工确认），并提供计算“相比纯人工建图效率提升”的评测脚本 `scripts/evaluate_ontology_efficiency.py`。

完成后请新增对应的单元测试 `tests/test_ontology_phyreg.py` 与 `tests/test_declarative_dsl.py`，运行全量 `pytest` 确保 100% 通过。

```

### Phase 2（第 5–7 天）：全周期四态重大变动界定 + 反事实最小代价合规修复沙盘 + 图文拓扑核查

直接复制以下 Prompt 给 Claude Code：

```
请继续在不破坏全部既有测试的前提下，执行【Phase 2：全周期四态穿透、反事实合规修复引擎与流程图拓扑一致性核查】：

1. 【反事实最小代价合规修复与跨章节波及追踪引擎（ecoaudit/reason/counterfactual.py）】
- 基于 `ledger.py` 的冲突变量与 Reiter HS-tree 最小碰集诊断结果，实现 `simulate_counterfactual_repair(ledger, diagnosis, weights)`：针对冲突守恒方程与法规限值不等式，求解满足全部约束的 Pareto 最优修复方案集（例如：方案 A 调整一次装填量、方案 B 调整年更换批次、方案 C 调整前端收集或二级治理效率），对比各方案的参数调整幅度与工程代价评分。
- 实现跨章节级联波及追踪（Blast Radius）：根据被修改变量在报告中关联的下游守恒算子与 `Asset_ID`，自动输出《全书联动修改清单》（精确列出受波及的章节、表号、页码、字段原值与联动目标重算值）。

2. 【全周期四态台账穿透与《重大变动清单》量化分级（ecoaudit/lifecycle_reconciler.py）】
- 整合现有的 `equipment.py`、`carbon_compare.py` 与采购标书核对逻辑，支持对同一企业/项目的 `环评批复 (eia)`、`采购技术协议 (procurement)`、`竣工验收 (acceptance)` 等多阶段文档按设施/产线锚点建立时空演进账本。
- 新增重大变动界定器：依据产能增幅、产污环节增减、关键治污设施处理规模/装填量负向缩水比例，自动输出绿灯（一致/正常波动）、黄灯（口径差异/一般变动需验收说明）、红灯（疑似触发《重大变动清单》需重新报批预警），彻底消除“送审前看验收”的旧叙事，升级为“园区/企业全周期存量资产合规稽核”。

3. 【工艺流程图与正文工程表拓扑交叉核查（增强 ecoaudit/asset_graph.py）】
- 新增 `check_flow_table_consistency`：将 `extract_asset_graph` 从 PDF 提取的工序流向（`flow_to`）、治理设施及排口编号，与正文工程分析表、治理设施参数表进行双向拓扑一致性比对（检出“图中有工序/治污节点但参数表漏项”或“排口连接关系前后矛盾”）。

4. 【升级 Studio 工作台（ecoaudit/studio/ 与 mcp_servers/approval_page.py）】
- 在本地 Web 工作台中增加“四态资产时间轴对比视图”和“反事实修复方案及级联波及清单面板”；在 `/approve` 审批台中同时支持对“通报归纳新规则”和“PhyReg-Onto 新挖掘本体节点”进行审核、批准与快照回滚。

完成后补充单元测试并运行全量 `pytest` 确保 100% 通过。

```

### Phase 3（第 8–10 天）：Nexent `1+4` 多智能体编排、原生知识库接入与双跨行业轻量化迁移包

直接复制以下 Prompt 给 Claude Code：

```
请执行【Phase 3：Nexent 1+4 主从多智能体编排重构与跨行业轻量化迁移验证】：

1. 【重构 MCP 工具分组与 Nexent 1+4 主从多智能体配置（mcp_servers/ & nexent_config/ & skills/）】
- 在 `ecoaudit_mcp.py` 中整理并暴露上述新增的本体查询/挖掘、多级标准裁决、流程图拓扑核对、全周期变动稽核与反事实合规修复工具（保持向后兼容，`audit_report` 仅标注为后台批量回扫工具，严禁作为前台对话默认单一入口）。
- 将 `skills/` 升级为 6 个职责正交、可跨行业复用的渐进式 `.SKILL.md`：`multimodal-asset-indexer`、`flow-topology-checker`、`multi-tier-standard-guard`、`conservation-ledger-auditor`、`counterfactual-remediator`、`case-driven-rule-evolver`。
- 在 `nexent_config/` 下生成适配 Nexent v2.8.5 的 `1 主控 Agent (EcoAudit-Chief) + 4 专项 Sub-agents (Multimodal-Indexer, Standard-Ontologist, Ledger-Diagnoser, Evolution-Governor)` JSON 配置模板与提示词（每个子代理仅绑定其职责域内的 5~7 个工具），并准备 `nexent_config/kb_documents/` 法规与重大变动清单标准 Markdown 文档包供导入 Nexent 原生知识库，实现“Nexent 知识库查法规 + MCP 图谱/算账/二次补证/反事实推演 + verify_finding 溯源门禁”双驱动闭环。彻底移除 README 与提示词中“默认 --no-llm 无需模型”的主叙事（离线模式仅作为无网环境测试兜底）。

2. 【落地 2 个跨行业轻量化迁移可运行领域包（冲刺总决赛 10 分附加分）】
- 在不修改 `ecoaudit/core/`、`ledger.py`、`counterfactual.py` 和 `tracer.py` 核心引擎代码的前提下，于 `domains/` 下构建两个跨行业迁移验证包：
  1) `domains/mfg_bom_audit/`（先进制造：高端装备《采购技术协议》↔《生产总装 BOM 表》↔《到货验收单》跨文档数量/重量守恒与规格负向偏离稽核），附带合成+公开脱敏测试样本；
  2) `domains/gov_budget_audit/`（政务财政：专项项目《立项预算批复书》↔《采购合同台账》↔《竣工决算汇总表》跨表科目勾稽与专款限额合规稽核），附带脱敏测试样本。
- 编写一键跨行业迁移验证脚本 `scripts/verify_cross_industry.py` 与测试 `tests/test_cross_industry_transfer.py`，输出每个迁移行业的代码复用率、配置文件行数、检出准确率与像素级溯源核验结果。

```

### Phase 4（第 11–14 天）：`EcoAudit-Bench` 全面跑分、重写旗舰 `README.md` 与生成国赛级双提交文档

直接复制以下 Prompt 给 Claude Code：

```
请执行【Phase 4：EcoAudit-Bench v1.0 定量消融实验跑分与国赛双文档（材料1 + 材料2）生成】：

1. 【整理 EcoAudit-Bench v1.0 并跑出真实定量评测表（scripts/run_benchmark_ablations.py）】
- 汇总仓库中 10 份公开环评报告、6 组真实环评-验收配对原件、采购标书样本及错例注入实验，自动运行并输出 JSON/Markdown 实测报表，涵盖：
  - Exp-1：跨文档冲突检出率与 `verify_finding` 溯源引文精确率（包含已验证的 156/159 设备对齐、31/31 活性炭覆盖及引文零截断实绩）；
  - Exp-2：守恒账图 + 单点法规阈值 + 流程图拓扑三引擎协同对孤立错数盲区的消除效果，以及反事实修复方案有效率；
  - Exp-3：`PhyReg-Onto` 半自动本体构建相比人工建图的耗时节省率与对齐准确率；
  - Exp-4：通报规则进化三重验证准入表现与存量报告 `backscan` 增量检出统计；
  - Exp-5：先进制造 BOM 稽核与政务决算勾稽两个跨行业迁移包的零内核修改实测指标。
  （所有指标必须 100% 来自脚本真实运行输出，严禁编造任何未实测数字！）

2. 【全面升级开源旗舰 README.md 与双参赛文档生成器（scripts/build_design.py）】
- 重写 `README.md`：以“神经符号工业全周期存量资产认知与反事实合规决策智能体（基于华为 ModelEngine Nexent）”为核心叙事，清晰展示四态穿透架构、PhyReg-Onto 本体引擎、反事实整改沙盘、Nexent 1+4 编排、真实样本评测榜单及跨行业迁移演示。
- 彻底升级 `scripts/build_design.py`，自动生成两份排版精良、图文并茂的正式参赛 Word 文档写入 `deliverables/`：
  1) `deliverables/材料1_环评智核EcoAudit-OS_开发设计文档.docx`（完整八章结构，嵌入高清系统架构图、四层本体图谱拓扑图、双螺旋编排时序图、数学公式、MCP/Skill 完整契约表、原始数据与数据处理专章、EcoAudit-Bench 实测实验表与跨行业迁移报告）；
  2) `deliverables/材料2_Nexent平台智能体整体设计思路及详细说明.docx`（完整包含 1+4 Agent 配置细节、模型/工具/Nexent原生知识库信息、调用关系图、从 0/159 到 156/159 的真实调试排障复盘表、多轮对话截图指引及同步提交 json/知识库/MCP 文件清单说明）。

```