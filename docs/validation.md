# 复核记录与复现方法

首批七份 PDF 均按原始文件处理，关闭大模型和截图。第一次开发用南京和淮南的两份报告，随后加入泰兴、台州和五华的三份材料核对不同表述。最后两份报告用于观察自动识别的边界，之后也参与了人工补证流程的开发。它们现在都属于回归样本。

## 分别核对了什么

下表的编号可打开公开原件。页码从 PDF 第一页起算，可能与正文印刷页码不同。「相符项」只统计清单中执行且结果为真的自洽检查。一个疑点可能牵涉多个页面和多条等式。

| 编号与来源 | 页数 | 疑点 | 相符项 | 回到原件要检查的地方 |
| --- | ---: | ---: | ---: | --- |
| [NJ · 南京](https://sthjj.nanjing.gov.cn/ztzl/xzxkhxzzfxxgs/pcjxxgk/jn/xmhpslqk_68860/202512/P020251215554070840787.pdf) | 85 | 8 | 4 | 第 34 页年削减量 527.4 kg，第 48 页公式取 1,080 kg，第 49 页表 4-10 取 300 kg。核实计量范围和炭型 |
| [HN · 淮南](https://sthjj.huainan.gov.cn/group4/M00/0E/EF/rB40qWdIGmSACP7tALTgfqhVLuY353.pdf) | 266 | 6 | 1 | 第 135 页正文和第 137 页表 3.5.4-1 中废润滑油分别为 1、2 t/a。核实年度及工序范围 |
| [TX · 泰兴](https://www.taixing.gov.cn/cms_files/filemanager/2093841808/attach/20248/70525a0b4a854bf795234e896aba3d0e.pdf) | 59 | 2 | 0 | 第 37、44 页分别出现 600 和 1,200 kg。仅凭倍数无法判断是单级还是整套 |
| [TZ · 台州](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2760/site/attach/0/9ae553b261c9451faa4697710bbd63be.pdf) | 82 | 0 | 2 | 第 49、64 页。按每批 2.8 t、全年 4 批和 1.292 t 吸附量复算，得到 12.492 t |
| [WH · 五华](https://www.wuhua.gov.cn/attachment/0/159/159642/2502635.pdf) | 80 | 1 | 0 | 第 45 页同时写每季度和每年 3 次。按 4 批或 3 批折算，年废炭量分别为 1.235 t 和 0.985 t |
| [A · 浙江公开附件](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web1829/site/attach/0/81b30149bba940d4b0def1fa05718688.pdf) | 116 | 0 | 0 | 自动取证不足。第 57 页区分饱和吸附的理论估算和建议方案 |
| [B · 浙江公开附件](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web3249/site/attach/0/6d240c3f980f419eabfa494b11314366.pdf) | 78 | 0 | 0 | 自动取证不足。第 63 页需要区分单室、单套与 13 套总量 |

**同样是零疑点，结果有三种读法。** TZ 只说明两个可核算的关系相符。A 和 B 未取得足够的自动核算证据。若整份文件无法读取有效文本，程序会另报 `no_text`，提示先处理扫描件。任何一种情况都不能代替整份报告的人工审核。

[A、B 的人工选证记录](supplement.md)给出了原文、证据编号和计算条件。复算得到 4,389 和 69,949 kg，这两次人工辅助结果不计入自动核查成绩。[TX、TZ、WH 核对清单](external-samples.md)列出了原始参数和干扰数字。七份报告缺少逐项独立专家标注，无法据此给出准确率、漏检率或节约工时。

## 新增三份报告的复核记录

先根据原始 PDF 确定核算范围、页码和应有算术结果，再运行程序。这次检查发现两处固废误报。修复后的数据已经用于回归，不能继续当作独立盲测成绩。

| 原件 | 首次运行 | 修复后自动结果 | 人工复核依据 |
| --- | --- | --- | --- |
| [V1 · 239 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web1827/site/attach/0/fd0895757df84067a1ca0476a90c217f.pdf) | 错把原有项目数据同迁建后固废表比较 | 0 疑点，0 相符，证据不足 | 第 119、121 页，四套设施包括注塑和涂装，按 (1.5 + 4 + 3 + 4) × 5 + 5 = 67.5 t/a 复算 |
| [V2 · 96 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web1827/site/attach/0/daaef70bf58a483e8eb7e0e5fafc2235.pdf) | 把旧项目另一物料的值算成新项目漆渣量，另有活性炭口径提示 | 跨期误报消除，保留 1 条待核的口径提示 | 第 75–76 页按整套 4 t、4 批及年吸附 2.27 t，复算 18.27 t/a |
| [SCAN · 153 页](https://www.shcm.gov.cn/shcm/040f2489-8055-4dfe-b6ab-87262b22318b/114edda2-65ac-4412-a4de-148c52eda291/2%E3%80%81%E8%88%B9%E8%88%B6%E7%89%B9%E7%A7%8D%E6%9D%90%E6%96%99%E5%BA%94%E7%94%A8%E4%B8%8E%E6%95%B0%E5%AD%97%E5%8C%96%E6%A3%80%E6%B5%8B%E5%9F%BA%E5%9C%B0%E4%B8%80%E6%9C%9F%E5%B7%A5%E7%A8%8B%E5%BB%BA%E8%AE%BE%E9%A1%B9%E7%9B%AE%28%E6%8A%A5%E6%89%B9%E7%A8%BF%E5%85%AC%E7%A4%BA%E7%A8%BF%29.pdf) | 未获取文字层 | `no_text`，提示先做 OCR | 人眼查第 104 页，两个分项相加得到 34.201 t/a，系统未自动读出这个值 |

V1、V2 的年度量来自原文建议方案。人工确认总量和批次后工作台分别复算出 67,500 和 18,270 kg。V2 的年度废炭量字段在一页末尾，数值在下一页开头，提取时保留两页的原文编号。严格的版面判断会漏掉其他排版，禁止跨任意页搜索相邻数字。

首批七份主报告均未提取到能按明确设施编号自动跨文档关联的参数。即使单报告里有可复核的数值，也不能推断其他文件里的同名设备就是同一套。按指定排口核对附件使用合成材料测试。

跨文档评测另列[首批设备清单](equipment.md)和[新项目的设备与活性炭联合评测](paired.md)。后者从两份全本 PDF 自动提取参数，按文件侧、字段、换算值、物理页和证据编号查验。设备数量命中和活性炭证据覆盖都不能代替设施配对准确率。

## 复现同一版本

从表格下载需要的 PDF，根据编号命名，放到仓库旁的 `validation-only` 目录。使用全新工作目录或为空的 `ECOAUDIT_STATE` 路径，避免已经批准的自定义规则改变基准。装好仓库的 Python 依赖后，在仓库根目录执行以下命令。可只提供其中一份。输出摘要可能含原件摘录，应留在本地。

```sh
python scripts/acceptance.py NJ=../validation-only/NJ.pdf HN=../validation-only/HN.pdf TX=../validation-only/TX.pdf TZ=../validation-only/TZ.pdf WH=../validation-only/WH.pdf A=../validation-only/A.pdf B=../validation-only/B.pdf --output ../validation-only/run.json
python scripts/verify_samples.py ../validation-only/run.json
python scripts/acceptance.py V1=../validation-only/V1.pdf V2=../validation-only/V2.pdf SCAN=../validation-only/SCAN.pdf --output ../validation-only/extra.json
python scripts/verify_samples.py ../validation-only/extra.json
```

[机器可读记录](samples.json)包含文件 SHA-256、原始链接、页数、覆盖状态、计数、疑点类别和证据页。核对程序会拒绝不同散列值的附件。核对成功仅表示所列输出可复现。政府网站若更新附件，请先保存新旧版本差异。

本次使用 Windows、Python 3.11.9、pdfplumber 0.11.10、pypdfium2 5.15.2、Pillow 12.3.0、reportlab 5.1.0、FastMCP 4.2.9、python-multipart 0.0.34 和 pytest 9.2.0。

| 验证范围 | 结果 | 复现条件 |
| --- | --- | --- |
| 仅用 Git 跟踪的文件 | 415 通过，30 跳过 | `python -m pytest -q -rs tests`，跳过项列出所缺原件 |
| 本地含原件和格式对照文件 | 445 通过 | 另提供原报告、通报、转换文本、Word 夹具及 A、B 原件 |
| 服务连接 | SSE 实测通过 | `python scripts/smoke_mcp.py` 启动临时服务，用 Docker Desktop 的 Host 请求头调用建档、核查、流程图和比对工具。未列出的主机名返回 421。此项在本机执行，不验证容器路由 |
| 规则生命周期 | 合成案例通过 | `python -m ecoaudit.evolve.demo` 验证正例、适用对照、模拟审批、回查与回滚 |
| 客户端适配 | 24 个可见工具、23 个绑定工具的参数结构、13 种实调 | `scripts/check_nexent_client.py` 使用单独的 FastMCP 2.x 客户端和 SmolAgentsAdapter |
| 容器与草稿 | 3 个容器握手成功 | 本机 Nexent 2.8.5 管理服务回读私有草稿的 23 个业务工具和 4 份技能，核对平台导出内容。在已登录的网页实测了合成和真实材料，未测试网页导入或发布 |
| 模型自主调用 | 4 轮，33 个工具事件 | [调试问题与口径说明](Nexent.md)和[脱敏轨迹](nexent-trace.json)。在运行容器的评测入口传递上下文，包含读图、比对、复算和拒绝代为确认。输入为合成材料 |

首次联调发现空检索会触发适配器错误，模型也曾把未校准的权重写成出错概率，混淆倍数表述并漏查吸附比例的原文。修正后重新核对了空列表、原文编号、两组试算和拒绝代为确认的行为。最终一组对话未记录工具警告或错误。不同模型和重复运行仍可能选择不同工具，复核人需要查看原件和计算条件。

需要额外材料的测试读取 `NJ_PDF`、`HN_PDF`、`HN_TXT`、`ECOAUDIT_HOLDOUT_A`、`ECOAUDIT_HOLDOUT_B`、`ECOAUDIT_TEST_REPORTS` 和 `ECOAUDIT_TEST_FIXTURES` 等环境变量。最后两项为目录，部分用例需要与源码中命名一致的格式对照文件。仓库不打包真实项目原文。

## 为什么需要复核人

生态环境部[《建设项目环境影响报告书（表）编制监督管理办法》第十三条](https://www.mee.gov.cn/gzk/gz/202112/t20211211_963804.shtml)涉及编制质量控制和可追溯管理。[辽宁省公开复核意见](https://sthj.ln.gov.cn/sthj/hjgl/jsxmgl/jsxmhjjg/2024072211163358544/index.shtml)提供了核查治理设施参数的实际场景。地方技术文件有各自的适用范围，演示采用的 15% 是算例给定的取值。

[重庆市第二批抽查通报](https://sthjj.cq.gov.cn/zwgk_249/zfxxgkml/zcwj/qtwj/202509/t20250917_15017524_wap.html)用于检查规则提出过程。若系统仅取得多项目公示摘要，不能从另一项目提到的污染物推断本项目已经评价，也不能从摘要缺少某个词推断原报告遗漏。此时保留补证请求，等取得原报告和可用的对照后再评估。
