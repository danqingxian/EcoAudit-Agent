# 复核记录与复现方法

七份 PDF 均按原始文件处理，关闭大模型和截图。第一次开发用南京和淮南的两份报告，随后加入泰兴、台州和五华的三份材料核对不同表述。最后两份报告用于观察自动识别的边界，之后也参与了人工补证流程的开发。它们现在都属于回归样本。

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

## 复现同一版本

从表格下载需要的 PDF，根据编号命名，放到仓库旁的 `validation-only` 目录。使用全新工作目录或为空的 `ECOAUDIT_STATE` 路径，避免已经批准的自定义规则改变基准。装好仓库的 Python 依赖后，在仓库根目录执行以下命令。可只提供其中一份。输出摘要可能含原件摘录，应留在本地。

```sh
python scripts/acceptance.py NJ=../validation-only/NJ.pdf HN=../validation-only/HN.pdf TX=../validation-only/TX.pdf TZ=../validation-only/TZ.pdf WH=../validation-only/WH.pdf A=../validation-only/A.pdf B=../validation-only/B.pdf --output ../validation-only/run.json
python scripts/verify_samples.py ../validation-only/run.json
```

[机器可读记录](samples.json)包含文件 SHA-256、原始链接、页数、覆盖状态、计数、疑点类别和证据页。核对程序会拒绝不同散列值的附件。核对成功仅表示所列输出可复现。政府网站若更新附件，请先保存新旧版本差异。

本次使用 Windows、Python 3.11.9、pdfplumber 0.11.10、pypdfium2 5.15.2、Pillow 12.3.0、reportlab 5.1.0、FastMCP 4.2.9、python-multipart 0.0.34 和 pytest 9.2.0。

| 验证范围 | 结果 | 复现条件 |
| --- | --- | --- |
| 公开仓库全新克隆 | 111 通过，26 跳过 | `python -m pytest -q -rs tests`，跳过项列出所缺原件 |
| 本地含原件和格式对照文件 | 137 通过 | 另提供原报告、通报、转换文本、Word 夹具及 A、B 原件 |
| 服务连接 | SSE 实测通过 | `python scripts/smoke_mcp.py` 启动临时服务，调用建档、核查、流程图和比对工具并检查工作台路径 |
| 规则生命周期 | 合成案例通过 | `python -m ecoaudit.evolve.demo` 验证正例、适用对照、模拟审批、回查与回滚 |
| 平台导入 | 离线检查完成 | [Nexent 2.8.5 配置与调试步骤](Nexent.md)。本轮未完成真实租户的对话验收 |

需要额外材料的测试读取 `NJ_PDF`、`HN_PDF`、`HN_TXT`、`ECOAUDIT_HOLDOUT_A`、`ECOAUDIT_HOLDOUT_B`、`ECOAUDIT_TEST_REPORTS` 和 `ECOAUDIT_TEST_FIXTURES` 等环境变量。最后两项为目录，部分用例需要与源码中命名一致的格式对照文件。仓库不打包真实项目原文。

## 为什么需要复核人

生态环境部[《建设项目环境影响报告书（表）编制监督管理办法》第十三条](https://www.mee.gov.cn/gzk/gz/202112/t20211211_963804.shtml)涉及编制质量控制和可追溯管理。[辽宁省公开复核意见](https://sthj.ln.gov.cn/sthj/hjgl/jsxmgl/jsxmhjjg/2024072211163358544/index.shtml)提供了核查治理设施参数的实际场景。地方技术文件有各自的适用范围，演示采用的 15% 是算例给定的取值。

[重庆市第二批抽查通报](https://sthjj.cq.gov.cn/zwgk_249/zfxxgkml/zcwj/qtwj/202509/t20250917_15017524_wap.html)用于检查规则提出过程。若系统仅取得多项目公示摘要，不能从另一项目提到的污染物推断本项目已经评价，也不能从摘要缺少某个词推断原报告遗漏。此时保留补证请求，等取得原报告和可用的对照后再评估。
