# 两份原件的自动核查能读到什么

2026 年 12 月 13 日，用六个新项目的十二份公开 PDF 评测。每组是一份环评和另一份含设备清单的验收报告。程序只读取整份原件，不指定项目名称、表号、页码、设施或参数。先保存首次预测，再查看独立标注、定位漏项、补测试和修复。

**新格式仍是主要风险。** 六个项目分四轮留出，每轮首次运行都没有严格命中可比设备行。前五组共有 31 条去重后的活性炭标注证据，首次命中 6 条。最后追加的 K 没有可用的项目活性炭数值，首次与复测都未提取出参数。每组都已用于修复，尚无一组未参与调整的成功样本能证明最终版本的泛化能力。

## 首次预测和修复后复测

设备严格命中要求名称、两侧数量、单位、原件物理页、判断同时正确，且有证据编号。「差异」列只统计标注中数量不同的行。「缺证」列要求点名对应设备并暂缓判断，整份拒绝不算命中。各列中的分母是独立标注数。

| 项目与首测版本 | 设备首测 | 设备复测 | 差异检出（复测） | 正确留待补证（复测） | 炭证据首测 | 炭证据复测 |
|---|---:|---:|---:|---:|---:|---:|
| F 锦兴 · b5d1c2d | 0/7 | 4/7 | 1/3 | 2/2 | 0/5 | 5/5 |
| G 大华 · b5d1c2d | 0/101 | 101/101 | — | 4/4 | 3/6 | 6/6 |
| H 奥瑞金 · b5d1c2d | 0/4 | 4/4 | — | — | 3/6 | 6/6 |
| I 伸顺 · 85f1d6c | 0/33 | 33/33 | 2/2 | — | 0/6 | 6/6 |
| J 马庄 · 5cdd901 | 0/5 | 5/5 | 2/2 | 1/1 | 0/8 | 8/8 |
| K 三骐 · eda7e76 | 0/9 | 9/9 | 7/7 | 1/1 | 无正例 | 无正例 |
| **合计** | **0/159** | **156/159** | **12/14** | **8/8** | **6/31** | **31/31** |

首次检出差异 0/14，正确留待补证 0/8。复测时额外输出 3 行，包括 F 的搅拌机、I 的废气和废水处理设施。按约定未报出错误的设备数量差异。G 一组就有 101 行，行数合计容易高估跨项目表现。把六组的环评和其他项目验收交叉配对，30 种错配均被两个工具拒绝。另有[既有六组回归](equipment.md)，未计入本表。

活性炭按文件侧、参数字段、归一化数值和物理页去重并核对证据编号。G 的两处排口有同页同值，另查排口与数值的绑定，4/4 命中。31 条包括日历折算、产废周期、设计下限和单次更换量。额外提取了 13 条不同出处或数值的候选证据，尚未逐条独立判定，因此这里只报告覆盖数。它不能衡量抽取精确率、设施配对准确率或真实运行状况。

## 从哪些原件复核

页码从 PDF 首页起算。右列下载 HTML 后用浏览器打开，展开一行可看原文位置、单位和证据编号。核对页可以离线阅读，访问原始 PDF 需要联网。

| 编号 | 项目 | 两份原始文件及设备页 | 下载核对页 |
|---|---|---|---|
| F | 台州市锦兴工贸有限公司年产2000吨塑料餐具技改项目 | [环评 5 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2432/site/attach/0/df9236601b254566aa86a21bbec7a2bf.pdf#page=5) · [验收 8 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2432/site/attach/0/d47df6c2094f471a9dad7993845e66ef.pdf#page=8) | [设备](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-F.html) · [活性炭](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Carbon-F.html) |
| G | 宁波大华电器有限公司年产400万台吸尘器生产线技术改造项目 | [环评 27 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web3600/site/attach/0/8d2557d4ff59440095bd050d63c3b9a9.pdf#page=27) · [验收 12 页](https://www.nbdahua.com/upfile/2025/02/20250207153627_920.pdf#page=12) | [设备](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-G.html) · [活性炭](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Carbon-G.html) |
| H | 绍兴奥瑞金包装实业有限公司年产2亿罐铁罐产线技改项目 | [环评 32 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2247/site/attach/0/ffe00f5689cd4595a5d3a0aebcdb32c8.pdf#page=32) · [验收 13 页](https://www.orgtech.cn/uploadfile/2026/0113/20260113073520149.pdf#page=13) | [设备](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-H.html) · [活性炭](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Carbon-H.html) |
| I | 台州市伸顺电机制造有限公司年产磁电机50万套项目 | [环评 7 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2432/site/attach/0/de84bae9e5074287bf97a9c31c78f5e8.pdf#page=7) · [验收 9 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2432/site/attach/0/bc726dbf336842359bc03561834a6731.pdf#page=9) | [设备](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-I.html) · [活性炭](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Carbon-I.html) |
| J | 台州市椒江马庄五金塑料厂年产1200吨塑料泡沫的技术改造项目 | [环评 5 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2432/site/attach/0/ae27f61d26ec4fdfb8bcb8e94d37fbd3.pdf#page=5) · [验收 8 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2432/site/attach/0/e38ae69e23f3487bbe70acac65671458.pdf#page=8) | [设备](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-J.html) · [活性炭](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Carbon-J.html) |
| K | 浙江三骐科技有限公司年产40万台喷雾器、20万台柱塞泵技改项目 | [环评 16 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2792/site/attach/0/8baee6722b8f42648d9612311901c2da.pdf#page=16) · [验收 13 页](https://8829618.s21i.faiusr.com/61/ABUIABA9GAAg6MfzwgYoieihlQE.pdf#page=13) | [设备](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-K.html) · [活性炭](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Carbon-K.html) |

## 为什么漏检，修复后如何判断

- **F**　环评和验收的项目名称写法不同。只有建设单位字段能完整补出前缀时才配对。环评第 32 和 37 页分别给出 360 和 550 kg/年的废炭量，验收第 22 页给出预计 800 kg/年。保留环评内部冲突。设备表中的「拌料机」和「搅拌机」没有合并。塑料机 28→27、全自动包装机 8→9 有验收表内备注，但两侧型号不同，只提示核实。三行都算漏检。
- **G**　按页边界、序号、列位置和汇总表范围拼接清单，保留跨页断开的型号。环评第 76 页 DA003 和 DA004 各列 3,500 kg。验收第 27 页是单箱 1,000 kg，不能直接与排口总量相减。
- **H**　设备数写在工程内容与措施表中。两条生产线有审批数量和验收一致性文字，另外两项是处理装置。合计四项只核对文件记载。环评第 81 页的 3,000 和 500 kg 是装填下限。两份文件的年废炭量同为 7,300 kg，验收第 22 页为折算值。
- **I**　验收表的「实际情况」横跨设备名和数量两列。铜带机和匝间冲击耐压测试机在环评第 7 页各 1 台，验收第 9 页各 2 台。验收第 20 页说明调试期间未产生废炭，1,870 kg/年沿用环评，不能用来独立确认实测量。
- **J**　建设单位以「厂」结尾，验收表用一个名称覆盖两行锅炉。两侧设计数量一致且列边界完整，保留两个实际数量格及备用设备。验收第 16 页预计达产 857 kg/年，第 19 页转引环评 1,030 kg/年，第 43 页登记量按表注 0.000049 万吨/年换算为 490 kg/年。三者分列待核。每次更换 200 kg 不能代替整套装填量，环评产废周期也不能代替换炭间隔。
- **K**　环评第 15 页只印表头，第 16 页从序号 1 开始，按列坐标和连续序号接续。验收第 13 页之后出现原料表头，停止读取。先行验收有 7 处数量差异，不能推断最终建成数量。台钻 14 台只在验收清单出现，环评侧缺证。通用治理要求不提供本项目活性炭数值。

## 怎样复现

[评测约定](paired-protocol.md) · [原件指纹和结构化标注](paired-samples.json) · [各版首次分数与预测指纹](paired-first.json) · [复测分数与错配对照](paired-regression.json) · [Nexent 实测记录](Nexent.md)

各组由标注智能体直接阅读原件，未用待测程序生成标准答案。没有进行双人环评工程师复标和仲裁。六组集中在浙江，偏向能公开取得两份可检索 PDF 的项目。未测试纯扫描件。

安装仓库依赖，将原件按清单文件名放到评测目录，例如 `samples/pairs-f/F1.pdf`、`samples/pairs-f/F2.pdf`，依此准备至 `pairs-k`。执行以下命令。

```sh
python scripts/evaluate_paired.py samples --out out/paired --check
python scripts/compare_equipment.py samples/pairs-j/J1.pdf samples/pairs-j/J2.pdf --out out/one
```

首条命令检查十二份 PDF 的 SHA-256，从原件重新建档，生成分项目 JSON、核对页和 `scores.json`，并与仓库复测结果比对。第二条命令可用于任意一组文件。初次分数记录来自表列历史版本，当前代码重跑只验证回归。原始 PDF、账号导出包和调试对话留在本地。
