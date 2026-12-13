# 涂装方案与验收报告的三项复核

台州伟强智能家居有限公司年产 10 万套休闲用品技改项目，两份设备表的水性漆喷漆房数量都为 1 个。逐行看备注，房内喷枪少了 2 把。再查固废表的脚注，验收报告引用的废气设计方案还给出了另一组装填量和换炭间隔。

**下表是解盲后人工选证的回归案例。** 页码、表格、脚注和字段已由复核者指定。三项数值单独报告，不计入设备清单的独立评测。

现可直接把两份全本 PDF 交给程序自动查找装填量、换炭间隔和年废炭量，见[自动核对页](../deliverables/Carbon-A.html)。该项目已用于开发，陌生格式的首次表现见[新项目联合评测](paired.md)。

## 两份材料分别给出了什么

页码按 PDF 物理页计。差值取验收材料所列值减去环评取值。

| 比较项 | [2023 年 8 月环评报告表](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2792/site/attach/0/69fa7d2b0add498da611e197e27da6eb.pdf#page=1) | [2024 年 11 月验收监测报告表](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAgn464uwYoxa2PHQ.pdf#page=1) | 差值 |
| --- | --- | --- | ---: |
| 活性炭总装填量 | 第 34 页共 2,700 kg | 第 59 页脚注引用的设计值 4,332 kg | +1,632 kg |
| 换炭间隔 | 第 34、46 页整体更换间隔 24 个月 | 第 59 页脚注估计约 6 个月，随工况变化 | 约 −18 个月 |
| 水性漆喷漆房内喷枪 | 第 16 页表 2-10 第 16 项备注为 3 把 | 第 14 页表 2-4 第 16 项备注为 1 把 | −2 把 |

**总量与单箱量。** [环评第 34 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2792/site/attach/0/69fa7d2b0add498da611e197e27da6eb.pdf#page=34)的单箱初装量约为 0.9 吨。3 箱合计约 2.7 吨，与该段给出的总量相符。[验收第 58 页](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAgn464uwYoxa2PHQ.pdf#page=58)表 7-11 第 4 项的折算年量带井号，沿标记追到[第 59 页的续表备注](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAgn464uwYoxa2PHQ.pdf#page=59)才读到设计方案的总装填量。脚注没有逐箱或逐排口的实测值，也不能确认两份方案涵盖完全相同的设备。

**更换与脱附。** 环评整体更换要求与[第 46 页 S8 段](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2792/site/attach/0/69fa7d2b0add498da611e197e27da6eb.pdf#page=46)的换炭周期相符。脚注只给出估计更换间隔，是否每次整体更换仍需核实。复核不采用脱附频次、理论使用寿命或短期固废记录替代换炭间隔。

**数量与备注。** [验收第 14 页](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAgn464uwYoxa2PHQ.pdf#page=14)型号栏仍沿用[环评第 16 页](https://zjjcmspublic.oss-cn-hangzhou-zwynet-d01-a.internet.cloud.zj.gov.cn/jcms_files/jcms1/web2792/site/attach/0/69fa7d2b0add498da611e197e27da6eb.pdf#page=16)的 3 把。该行备注写明减至 1 把，[次页变动说明](https://21572384.s21i.faiusr.com/61/ABUIABA9GAAgn464uwYoxa2PHQ.pdf#page=15)另记减少 2 把。程序同时核对两处变更记录。房间数量不变不能证明房内设备没有变化。

## 用原件复现

下载上表两份 PDF，在已安装依赖的仓库根目录运行。第一条命令自动生成设备核对页 `comparison.html` 和活性炭核对页 `carbon.html`，第二条复查上表预先选定的三项证据。路径可替换。

```sh
python scripts/compare_equipment.py ../validation-only/pairs-a/A_EIA.pdf ../validation-only/pairs-a/A_SPEC.pdf --out out/auto-A
python scripts/verify_coating.py ../validation-only/pairs-a/A_EIA.pdf ../validation-only/pairs-a/A_SPEC.pdf
```

[脚本](../scripts/verify_coating.py)校验 SHA-256 和页内项目名，读取选定段落与表格单元格，核对单箱与总量、两个更换周期出处、验收备注与变动说明。输出 JSON 中的 `spec_minus_eia` 为换算后的差值。若版本、证据位置或交叉核对不符，程序中止。这些差异用于追查方案版本和设备范围，无法据此断言现场实际装填量、运行周期或违规。
