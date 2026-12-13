# 同一项目的设备数量能否对上

先看台州伟强的两张设备表。环评列了 20 台冲床，验收列了 12 台。水性漆喷漆房都是 1 个，但验收型号仍写 3 把喷枪，备注改成了 1 把。打开下表 A 的 HTML，切到「变更备注待核」展开原文位置。主设备数量和配套设备变更分开看。

本页保留首批六组真实项目的设备评测。后续新增的设备表格式、活性炭参数与错配对照见[新项目联合评测](paired.md)。

## 公开原件与可交互结果

每组使用两份完整、独立的 PDF。前一份为环评文件，后一份为同一项目的验收报告，设备清单在验收报告里。页码从 PDF 第一页起算。下载 HTML 后可离线筛选、查看证据和打印。打开原始 PDF 链接需要联网。

| 项目 | 第一份文件 | 第二份文件 | 可交互结果 |
| --- | --- | --- | --- |
| DEV · 单意电器 · 发夹迁建 | [环评 19 页](https://sthjt.zj.gov.cn/cms_files/jcms1/web1756/site/attach/0/8c40ed91e5744cf088d0a189d544cd41.pdf#page=19) | [验收 17 页](https://24979111.s21i.faiusr.com/61/ABUIABA9GAAg0cbWuAYozPC6lgI.pdf#page=17) | [下载逐行核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-DEV.html) |
| A · 台州伟强 · 休闲用品 | [环评 16 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2792/site/attach/0/69fa7d2b0add498da611e197e27da6eb.pdf#page=16) | [验收 14 页](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAgn464uwYoxa2PHQ.pdf#page=14) | [下载逐行核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-A.html) |
| B · 福安同康 · 轧钢线改造 | [环评 41 页](https://www.fjyjy.cn/uploadfile/20201012/1602496615.pdf#page=41) | [验收 12 页](https://www.fjyjy.cn/uploadfile/20210709/1625825445.pdf#page=12) | [下载逐行核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-B.html) |
| C · 临海宏日 · 塑料制品 | [环评 14 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2792/site/attach/0/2ecf161bc48941e58dee74e4f9108487.pdf#page=14) | [验收 17 页](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAg9NqVxQYotOTr9QY.pdf#page=17) | [下载逐行核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-C.html) |
| D · 台州德丰 · 风机技改 | [登记表 20–21 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web3114/site/attach/0/2539b9033c9f4650a7b70f250be208b3.pdf#page=20) | [验收 15 页](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAgj_OwvQYo24bj6AE.pdf#page=15) | [下载逐行核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-D.html) |
| E · 浙江民泰 · 丝网印刷工序 | [环评 35–36 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web3095/site/attach/0/752d3e7a5c054c389fc3fdcd02363cd3.pdf#page=35) | [验收 18 页](https://www.metaldrives.com/download/20230721qfjjry.pdf#page=18) | [下载逐行核对页](https://github.com/danqingxian/EcoAudit-Agent/raw/refs/heads/main/deliverables/Equipment-E.html) |

另有[东莞市虎门宁洲污水处理厂三期工程](procurement.md)。配套文件为八个工程的联合采购标书。先选定工程和子系统再复核，16 项数量中 6 项相符、10 项待补证，8 项规格中 4 项相符、2 项不同、2 项待补证。采购数量不能替代实际安装数量。[台州伟强的三项人工复核](coating.md)和采购专项均未并入本页设备评测。现可另查[台州伟强活性炭自动核对页](../deliverables/Carbon-A.html)。

## 按项目留出，先记首次表现

先在温州样本开发，按批次锁定代码，保存预测后再读相应标注。每组由一个智能体查阅原件单独标注，没有两名行业专家独立复核。部分标注者参与过其他项目测试。项目按能否取得公开配对文件选取，没有随机抽样。D 为登记表扩展测试。E 是在其他项目修复完成后新增的留出测试。标注与预测记录见[约定及原始标注指纹](equipment-protocol.md)、[精简标注与原件 SHA-256](equipment-samples.json)和[首次结果](equipment-first.json)。

严格命中要求名称、两侧数量、单位、PDF 物理页与关系都正确。可比行全部进入分母，整份拒判视作漏检。未匹配时不把缺行当作零，也不给整份拒判计入正确补证。差异提示若无法对应到正确的两侧证据，也会计入错误提示。

| 首次测试 | 固定版本 | 严格命中 / 可比 | 检出差异 / 标注差异 | 正确留待补证 / 标注缺证 | 首次失败原因 |
| --- | --- | ---: | ---: | ---: | --- |
| A | [c1043a3](https://github.com/danqingxian/EcoAudit-Agent/commit/c1043a391c351fa271c9abe917d88d3514c5d68d) | 17/17 | 5/5 | 1/1 | 主表通过，另查时发现变更备注需要单独呈现 |
| B | c1043a3 | 0/4 | 无差异样本 | 0/2 | 项目名跨行，整组未关联 |
| C | 314f1d5 | 0/9 | 0/2 | 无缺证样本 | 先行验收标题未对齐，合并表头和台/套也需处理 |
| D | 1a00f69 | 4/10 | 2/3 | 无缺证样本 | 下一页的 6 行被识别为独立表格 |
| E | 218e2ae | 0/10 | 无差异样本 | 无缺证样本 | 封面项目名省略建设单位，验收表未单列实建数量 |

同一初版在 A、B 计 17/21。后续各批使用的代码不同，不合并为一个版本的准确率。首次运行均未出现错误差异提示、未标注额外行或重名冲突。最后一个留出项目首次仍整组拒判，尚无修改完成后又一次独立留出通过的证据。主要风险是漏读新格式及无法确定范围。

## 修复后从完整 PDF 重跑

| 项目 | 数量相符 | 有差异 | 需补证 | 复核要点 |
| --- | ---: | ---: | ---: | --- |
| DEV | 15 | 3 | 0 | 喷砂机 1→0、抛光机 2→0、2 号喷漆房 1→0。先行验收范围仅覆盖部分产能 |
| A | 12 | 5 | 1 | 冲床 20→12、弯管机 18→4、缝纫机 32→0、两间晾干房各 1→0。工业粉尘湿式除尘装置未在环评表内唯一匹配 |
| B | 4 | 0 | 2 | 验收正文能佐证本次新增数量和原单位才按增量比。两个炉种在验收表缺行，保留待核 |
| C | 7 | 2 | 0 | 破碎机 1→0、注塑机 3→0。环评合列台/套，验收为台，应复查成套范围 |
| D | 7 | 3 | 0 | 车床 15→18、冲床 7→11、绕线机 7→8。跨页时查验编号顺序、列位置和单位 |
| E | 10 | 0 | 0 | 同一文件另有建设单位字段和全称，验收表下有实际试用期说明。只比对汇总清单记载，不能推断全部设备已验收 |
| 合计 | 55 | 13 | 3 | 71 项，含 68 项可比 |

[回归结果](equipment-regression.json)中 68 项可比行均严格命中，13 处差异都检出，3 项缺证都保留，未出现多余行、歧义行或错误差异提示。另将每份环评与其他五个项目的验收文件交叉组合，30 组均因项目名不匹配停止。这组负对照未覆盖同名不同批次或同一企业不同版本。**这些文件均已用于开发或修复，结果只反映回归覆盖情况。** 数量差异需要核实建设阶段、统计范围和变更依据，不能据此直接认定违规。

## 本地复现

按 README 安装依赖。只想比对自己的两份文件，可运行以下命令。无需标注、Nexent 或模型账号。

```sh
python scripts/compare_equipment.py eia.pdf acceptance.pdf --out out/my-case
```

上述命令在同一目录生成设备数量核对页 `comparison.html` 和活性炭参数核对页 `carbon.html`，各有一份同名 JSON 保留证据编号。

复现首批六组设备评测时，从上表下载原件，按下列文件名放入一个目录。评测脚本先核对文件指纹，按两份原件分别建档。设备名、页码、数量与标注不参与预测。原件被网站替换时停止计分。

```text
samples/pairs-dev/   WZ-EIA.pdf   WZ-ACC.pdf
samples/pairs-a/   A_EIA.pdf   A_SPEC.pdf
samples/pairs-b/   B1.pdf   B2.pdf
samples/pairs-c/   C_EIA.pdf   C_SPEC.pdf
samples/pairs-d/   D1.pdf   D2.pdf
samples/pairs-e/   E1.pdf   E2.pdf
```

```sh
python scripts/evaluate_equipment.py samples --out out/equipment
```

输出包括逐项 JSON、六份交互式 HTML 与 scores.json。标注数组依次是数量、原单位和 PDF 物理页。B 同时保留增量与总量，涉及拆除的两行标注中的负数是增减量，因缺少对侧行只计是否留待补证。其他文件中的零值须有原文，零值缺单位时允许沿用有单位的对侧行。用旧版回放首次结果时，在独立副本中仅将 ecoaudit/equipment.py 换为上表相应提交的版本，按项目查看输出。旧版有已知漏检，脚本以非零退出码提示未通过。

[在 Nexent 里核对真实材料](Nexent.md)可查看已建档文件的调试问题和核对证据。运行时仅处理获准使用的文档。公共仓库不分发真实 PDF、私有草稿导出包或账号信息。
