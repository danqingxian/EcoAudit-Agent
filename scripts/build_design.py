"""Build the Chinese competition brief. Optional dependency: python -m pip install 'python-docx>=1.1,<2'.

Run python scripts/build_design.py. No project files, original reports, browser login or model API are needed.
Published counts describe fixed public and synthetic examples. They are not derived from users' uploads.
"""
from pathlib import Path
import json
import unicodedata
from zipfile import ZipFile

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Cm, Pt, RGBColor

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "EcoAudit-Design.docx"
INK, ACCENT, SUB, PALE = "172F3D", "006A61", "455D6B", "EEF5F4"
TITLE = "环评智核开发设计文档"
FONT = "微软雅黑"
WIDTH = 17.0
TOOLS = [
    ("建档与图表", ["list_reports", "parse_report", "search_assets", "get_table", "extract_asset_graph"]),
    ("整份与跨文档核查", ["audit_report", "reconcile_carbon_documents", "review_carbon_balance",
                         "compare_equipment_inventory"]),
    ("工程核算与诊断", ["audit_activated_carbon", "check_replacement_cycle", "check_mass_balance", "diagnose_root_cause"]),
    ("物料与行业知识", ["compute_component_mass", "query_standard", "screen_tvoc", "match_hazwaste_code"]),
    ("证据复核", ["verify_finding", "crop_evidence"]),
    ("规则维护", ["propose_rules_from_notice", "get_approval_status", "backscan"]),
]
# No live service call. Verify the inventory against the shipped template when available.
template = ROOT / "nexent_config" / "agent.json"
if template.exists():
    tools = json.loads(template.read_text(encoding="utf-8"))["agent_info"]["1"]["tools"]
    assert {x["name"] for x in tools} == {k for _, group in TOOLS for k in group}

doc = Document()
sec = doc.sections[0]
sec.page_width, sec.page_height = Cm(21), Cm(29.7)
sec.left_margin, sec.right_margin = Cm(2), Cm(2)
sec.top_margin, sec.bottom_margin = Cm(2.05), Cm(1.95)
sec.header_distance, sec.footer_distance = Cm(0.9), Cm(0.85)
for style in ("Normal", "Title", "Heading 1", "Heading 2"):
    s = doc.styles[style]
    s.font.name = "Arial"
    s.font.size = Pt(11)
    s.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)
    ppr = s.element.get_or_add_pPr()
    for border in ppr.findall(qn("w:pBdr")):
        ppr.remove(border)
doc.core_properties.title = TITLE
doc.core_properties.subject = "华为 ICT 大赛创新赛赛题三  工业涂装环评送审前复核"
doc.core_properties.author = "EcoAudit"
doc.core_properties.last_modified_by = "EcoAudit"


def tag(name, **attrs):
    el = OxmlElement("w:" + name)
    for k, v in attrs.items():
        el.set(qn("w:" + k), str(v))
    return el


def fmt(p, height, before=0, after=0):
    pf = p.paragraph_format
    pf.space_before, pf.space_after, pf.line_spacing = Pt(before), Pt(after), Pt(height)
    pf.widow_control = False
    p._p.get_or_add_pPr().append(tag("snapToGrid", val=0))
    return p


def run(p, text, size=11, color=INK, bold=False, mono=False):
    r = p.add_run(text)
    r.font.name = "Consolas" if mono else "Arial"
    r.font.size, r.font.bold = Pt(size), bold
    r.font.color.rgb = RGBColor.from_string(color)
    r._r.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), FONT)
    return r


def link(p, label, url):
    rel = p.part.relate_to(url, RT.HYPERLINK, is_external=True)
    h = OxmlElement("w:hyperlink")
    h.set(qn("r:id"), rel)
    r = run(p, label, 10, ACCENT)
    r.font.underline = True
    h.append(r._r)
    p._p.append(h)


header = fmt(sec.header.paragraphs[0], 15)
run(header, "ECOAUDIT   /   环评智核", 9, ACCENT, True)
run(header, "       华为 ICT 大赛创新赛     赛题三", 9, SUB)
footer = fmt(sec.footer.paragraphs[0], 15)
footer.alignment = WD_ALIGN_PARAGRAPH.RIGHT
run(footer, "工业涂装项目环评送审前复核      /      ", 9, SUB)
footer._p.append(tag("fldSimple", instr="PAGE"))
run(footer, "   /   ", 9, SUB)
footer._p.append(tag("fldSimple", instr="NUMPAGES"))

# Conservative vertical budget for environments without a Word renderer.
heights = []


def lines(s, width, size):
    limit = width * 28.346 / size
    n, w = 1, 0
    for c in s:
        u = (1 if unicodedata.east_asian_width(c) in "WFA" else 0.56)
        if c == "\n" or w + u > limit:
            n, w = n + 1, 0
        if c != "\n":
            w += u
    return n


def page(text):
    n = len(heights) + 1
    heights.append(0)
    if n > 1:
        p = fmt(doc.add_paragraph(style="Heading 1"), 35, after=10)
        p.paragraph_format.page_break_before = True
        run(p, f"{n:02d}    ", 15, ACCENT, True)
        run(p, text, 21, INK, True)
        heights[-1] += 45
    else:
        p = fmt(doc.add_paragraph(style="Title"), 42, after=6)
        run(p, text, 25, "000000", True)
        heights[-1] += 48


def h(text):
    p = fmt(doc.add_paragraph(style="Heading 2"), 24, 8, 3)
    run(p, text, 14, ACCENT, True)
    heights[-1] += 35


def para(text, lead=False):
    size, ht = (12, 21) if lead else (11, 19)
    p = fmt(doc.add_paragraph(), ht, after=7)
    run(p, text, size, INK, lead)
    heights[-1] += lines(text, WIDTH, size) * ht + 7


def grid(rows, widths, code_col=-1):
    assert abs(sum(widths)-WIDTH) < .001
    t = doc.add_table(rows=0, cols=len(widths))
    t.autofit = False
    for c, width in zip(t.columns, widths):
        c.width = Cm(width)
    pad = tag("tblCellMar")
    for k, v in (("top", 84), ("bottom", 84), ("left", 100), ("right", 100)):
        pad.append(tag(k, w=v, type="dxa"))
    t._tbl.tblPr.append(pad)
    for i, data in enumerate(rows):
        row = t.add_row()
        row._tr.get_or_add_trPr().append(tag("cantSplit"))
        if i == 0:
            row._tr.get_or_add_trPr().append(tag("tblHeader"))
        max_lines = 1
        for j, (cell, text, width) in enumerate(zip(row.cells, data, widths, strict=True)):
            cell.width = Cm(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            cell._tc.get_or_add_tcPr().append(tag("shd", fill=(INK if i == 0 else PALE if i % 2 else "F7F9FA")))
            p = fmt(cell.paragraphs[0], 15)
            mono = i > 0 and j == code_col
            size = 9.4 if mono else 10
            run(p, text, size, "FFFFFF" if not i else ACCENT if not j else INK, not i or not j, mono)
            max_lines = max(max_lines, lines(text, width-0.40, size))
        heights[-1] += 8.4 + 15 * max_lines
    after = fmt(doc.add_paragraph(), 3)
    run(after, "", 1)
    heights[-1] += 3


page(TITLE)
para("基于华为 ModelEngine Nexent 的工业涂装环评复核智能体", True)
para("项目服务于环评编制单位的工程师。送审前，工程师需要确认报告正文、工艺流程图、设备清单和固废表描述的是同一套治理设施，并据此复算污染物去向。环评智核把这些分散的记录放在一起，让复核人直接查明差异出现在哪一页、影响哪项计算。")
h("一份报告中的两个装填量")
para("一份 85 页的公开报告在 PDF 第 48 页用 1080 kg 计算活性炭更换周期，第 49 页表 4-10 的一次装填量却写为 300 kg。第 34 页总量表列出的非甲烷总烃年削减量为 527.4 kg。工程师需要判断两种装填口径能否支持这一削减量。")
grid([("复核项目","按公式取值","按参数表取值"),
      ("每批整套装填量","1080 kg","300 kg"),
      ("年换炭批数及吸附比例","4 批，15%","4 批，15%"),
      ("理论年吸附上限","648 kg","180 kg"),
      ("与 527.4 kg 的关系","高出 120.6 kg","低于目标 347.4 kg")], [6.4, 5.3, 5.3])
para("试算假设每次更换整套活性炭。两种取值会改变判断。请对照设备清单和更换计划，核实 300 kg 指单箱、单级还是整套装置。程序保留两个原值。")
h("工程师收到的复核结果")
para("每条疑点附上原文片段、来源页和复算依据。工程师可以追问原文来自哪里、改用另一组参数会怎样，以及还缺哪一份材料。资料不足时，工作台会说明未覆盖的范围。复核人负责确认实际工况、修订报告并决定是否送审。")
para("核对设备数量时，还要考虑建设阶段。温州某迁建项目的环评列出了 2 号喷漆房，先行验收时这间喷漆房尚未建设。第 6 页展示复核人怎样查证差异及其原因。")


page("Nexent 如何组织核查")
para("Nexent 根据问题选择技能。本地 MCP 服务管理原件、索引、计算与规则记录。工作台供工程师查看证据和提交审核决定。", True)
h("四个技能及交接条件")
grid([("技能","何时调用","交给下一步的内容"),
      ("建档与检索","收到报告、清单或工艺图","分开建档，返回文件编码、页码、表行和设施标识"),
      ("工程核算","需要比对参数或计算差值","列出候选值、单位、公式和假设，标明缺项"),
      ("溯源复核","需要解释某条疑点","核对证据编号与引文，提供原页截图和待核实事项"),
      ("通报学习","新增通报或查询规则状态","生成候选和验证记录，由人工审核后再复查旧报告")], [3.1, 5.2, 8.7])
h(f"智能体模板绑定的 {sum(len(group) for _, group in TOOLS)} 个业务工具")
grid([("功能","MCP 工具名")]+[(name, "   ".join(group)) for name, group in TOOLS], [4.2, 12.8], 1)
h("一次请求的执行路径")
para("智能体用 audit_report 为主报告建档和初筛，再用 parse_report 为附件单独建档。对比设备数量时，它用两份文件的编码调用设备清单工具。复算废炭量时，它改用同一设施的原文证据。模型负责选用工具和解释结果，程序负责计算。")
para("默认离线核算不调用外部模型。连接 Nexent 对话模型前，需要确认允许哪些材料离开本地环境。审批口令仅在审批台使用，智能体没有批准和回滚工具。")


page("从图表到可复算的证据")
para("先确定数字属于哪份文件和哪套设施，再比较数值。每次复算保留选证过程，便于另一位工程师按原口径复核。", True)
h("将正文和跨页表还原为同一组事实")
para("PDF 解析同时保留物理页、坐标、版面行和单元格。页首续表只有在前表接近页底、列数相同且左右边界接近时才接续。程序再把同一框线行内的换行内容合并为逻辑行，避免把代码、数值和相邻行错配。Word 依据文档分页信息标注来源，无法定位时说明估算方式。")
para("程序沿矢量图中的直线识别箭头和文字。南京样本第 49 页图 4-1 有 7 条连线被识别。两条喷漆支路经不同预处理后汇合。图表间的候选关联留给复核人确认。")
h("活性炭参数比对与守恒核算")
grid([("步骤","判断条件和处理方法"),
      ("确认可比性","同批比较 2 至 8 份材料。项目名必须唯一且一致，记录须包含目标设备或排口编号。一个排口可能对应多台设备。"),
      ("统一计量口径","保留原文数字与单位，质量统一为千克。单套用量乘以套数，整组总量只计一次。缺失量不得当成零。"),
      ("核对吸附能力","每批整组装填量 × 年使用批数 × 吸附比例，得到理论年吸附上限。再与同一统计范围内的年削减量比较。"),
      ("核对废炭量","年废炭量 = 每批整组装填量 × 年整批报废次数 + 年吸附量。若有再生回用或跨年库存变化，先核实去向。")], [3.8, 13.2])
h("冲突定位与证据核验")
para("当多条等式同时出现差异，程序寻找能解释冲突的最小填报项组合，按预设权重排列候选。为区分这些解释，程序另行建议核实最能减少不确定性的填报项。每条疑点还需核验至少两个证据编号、引文及相关依据。")


page("通报如何改变下一次复核")
para("复核通报说明某个项目曾经出过什么问题。要用于其他报告，还需要把触发条件、所需证据和例外情况逐一写清。", True)
h("在少量样本下维护领域知识")
para("本地知识文件保存活性炭参考参数、标准条目、危废代码和别名。规则对象记录适用工序、物料、应核查字段和通报出处。系统只执行已有证据条件的模板。模型提出的自由文本或关键词可供工程师检查，不能直接生效。")
grid([("候选类型","需要的证据","证据不足时的处理"),
      ("活性炭核算依据","确认单套设施、废活性炭量、装填量和更换周期","遇到多套装置、再生运行或难以归属的参数，请求补充设备资料"),
      ("废水特征因子","确认原料成分、使用工序及该工序的废水评价行","仅有公示摘要、全文关键词或其他项目的记录时，暂缓判断")], [3.9, 6.1, 7.0])
h("规则提交与人工审核")
para("候选必须保留完整出处，在已知正例上复现疑点，并有两处可查证的原文。另需至少一份独立、适用且可以判定的对照报告。当前对照触发率上限为 20%，属于项目筛查设置。材料不全和不适用的样本不计入分母。可比较候选发生冲突时，退回核实。")
para("通过上述检查后，复核人在工作台审阅原文、适用范围和验证记录。批准才会生成新版本，并对适用的存量报告重新核查。回滚保留审查记录。少量对照可用于发现明显错误，仍需扩大样本检验误报率。")
h("两种验证情形")
para("重庆市 2025 年第二批抽查通报指出，某项目未结合含三聚磷酸钠的表调剂分析废水总磷。现有公示摘要没有原报告第 91 页的评价表，不能据此验证遗漏。程序应返回材料不足，等待补充全本。")
para("另用合成通报、正例和适用对照检验版本管理。模拟批准后，事先留出的报告新增更换周期缺失提示。回滚后该提示撤回。演示使用临时目录，记录与正式审核分开。")


page("十份公开报告的核查结果")
para("首批七份用于开发和回归。新增两份迁建报告和一份扫描件，先读原件记录判断，再运行核查。下表为修复后的单份 PDF 结果。", True)
grid([("编号","页数","范围","疑点","自洽通过","复核观察"),
      ("NJ","85","部分覆盖","8","4","公式和参数表分别出现 1080 kg 与 300 kg"),
      ("HN","266","部分覆盖","6","1","第 135、137 页废润滑油年量分别为 1 吨和 2 吨"),
      ("TX","59","部分覆盖","2","0","同一报告有 600 kg 和 1200 kg，需确认计量对象"),
      ("TZ","82","部分覆盖","0","2","活性炭吸附能力和废炭量两项复算均相符"),
      ("WH","80","部分覆盖","1","0","每季度与每年 3 次两种表述相差一批"),
      ("A","116","证据不足","0","0","自动证据不足，需区分理论值和建议方案"),
      ("B","78","证据不足","0","0","需核实单室、单套和整组的范围"),
      ("V1","239","证据不足","0","0","第 119、121 页涉及四套装置，需合并选证"),
      ("V2","96","部分覆盖","1","0","第 75–76 页跨页列出年废炭量，需确认计量范围"),
      ("SCAN","153","无文字层","0","0","扫描件未能自动读取第 104 页的数据")],
     [1.6, 1.4, 2.3, 1.5, 2.3, 7.9])
para("V1 和 V2 首次核查时各有一处误报，原因是把迁建前后的固废数据放在一起比较。修复后保留 V2 的活性炭口径提示。自洽通过只统计实际执行且相符的检查，零疑点不代表整份报告合格。")
h("复核人如何确认跨页证据")
para("V2 第 75 页提到每批 4 吨、每年 4 批，另有年吸附量 2.27 吨。年废炭量的字段名和数字分在两页。复核人查看两页原文并确认整批报废、无再生和库存变化后，工作台按 4 × 4 + 2.27 复算，得到 18.27 吨，与填报量相符。")
h("目前能验证到哪一步")
para("上表只统计单份报告核查。样本已用于修复，缺少独立专家标注，尚不能估计行业准确率或节省工时。下一页另用同一项目的两份公开文件核对设备数量。")


page("环评与先行验收的设备数量核对")
para("温州市单意电器股份有限公司年产 100 万套发夹迁建项目在先行验收时的年产能为 65 万套。程序逐行核对两份公开文件中的 18 项设备，发现 15 项数量相符，3 项存在差异。复核人需要先查清这次验收涵盖哪些工序。", True)
h("如何选取两张表中的可比数据")
para("2023 年 10 月的环评报告表在 PDF 第 19 页表 2-6 区分迁建前、迁建后和变化量。2024 年 10 月的先行验收报告在 PDF 第 17 页表 2-3 同时列出环评设计数量和实际数量。下表对比环评的“迁建后”列和验收的“实际数量”列，另列烘道作为对照。")
grid([("设备","迁建后规划","验收实际","实际减规划","验收报告中的线索"),
      ("喷砂机","1 台","0 台","−1 台","外购铝片无需喷砂"),
      ("抛光机","2 台","0 台","−2 台","外购铝片无需抛光"),
      ("2 号喷漆房","1 个","0 个","−1 个","先行验收时尚未建设"),
      ("烘道","3 条","3 条","0 条","数量相符，用于喷涂后烘干")],
     [3.0, 2.7, 2.5, 2.7, 6.1])
h("为何喷砂机少了 1 台")
para("环评记录迁建前有 4 台喷砂机，迁建后计划保留 1 台，原表变化量为减少 3 台。本次比较的是计划的 1 台与实建的 0 台。验收表下注明，外购铝片无需喷砂和抛光。复核时应对照原料采购要求和工艺路线，确认相关产尘工序是否取消。")
h("还需要向项目方核实什么")
para("对照验收范围和后续建设计划，确认 2 号喷漆房何时建设、对应的废气收集设施是否同步配置。仅凭先行验收数量少于规划，不能认定违规。设备数量相符时，仍需另查型号、处理能力和运行时间。")
para("本项目的两份公开文件用于开发和回归测试，验证范围限于设备数量。第 7 页另用合成材料验证跨文件装填量比对与废炭量复算。")
p = fmt(doc.add_paragraph(), 17, before=2)
link(p, "环评原表第 19 页", "https://sthjt.zj.gov.cn/cms_files/jcms1/web1756/site/attach/0/8c40ed91e5744cf088d0a189d544cd41.pdf#page=19")
run(p, "      ")
link(p, "验收清单第 17 页", "https://24979111.s21i.faiusr.com/61/ABUIABA9GAAg0cbWuAYozPC6lgI.pdf#page=17")
run(p, "      ")
link(p, "设备数量比对与复现步骤", "https://github.com/danqingxian/EcoAudit-Agent/blob/main/docs/equipment.md")
heights[-1] += 19


page("本地复现与查证")
para("建议先以合成材料检验工具调用、原文引用和补证流程，再在授权环境中处理真实项目。以下命令从仓库根目录执行。", True)
h("准备 Python 3.11 环境并验证服务")
grid([("操作","命令"),
      ("安装依赖","python -m pip install -r requirements.txt"),
      ("生成合成报告与清单","python -m examples.demo"),
      ("检验规则与回滚","python -m ecoaudit.evolve.demo"),
      ("测试本机 SSE 调用","python scripts/smoke_mcp.py"),
      ("生成导入包","python scripts/build_skills.py"),
      ("启动本机服务","python mcp_servers/ecoaudit_mcp.py --port 8900")],
     [5.3, 11.7], 1)
para("在 Nexent 2.8.5 中注册名为 ecoaudit 的服务，同机地址为 http://127.0.0.1:8900/sse。导入 dist/EcoAudit-Agent.zip，选择模型，检查 22 个工具和 4 个技能的绑定。容器部署请按接入说明配置宿主机地址。")
h("验收对话与当前边界")
para("将合成主报告和设备清单分别建档为 DEMO 和 SPEC，要求智能体核对 DA001。清单中的 1.08 t 应与正文的 1080 kg 匹配，同时保留表内 300 kg。按两个候选装填量分别复算，合成报告的年废炭量差额应为 0 kg 和 3120 kg。检查工具执行记录及引用页。")
para("此前绑定 21 个工具的私有草稿完成了四轮评测，涵盖读图、比对附件、复算和拒绝代为定稿。合成样例也通过了 Nexent 网页调试。复现新增的设备数量核对时，向 compare_equipment_inventory 传入环评与验收报告的建档编码。")
h("参考资料与复现入口")
for name, target, note in [
    ("项目源码与操作说明", "https://github.com/danqingxian/EcoAudit-Agent", "含示例、测试和人工选证参数"),
    ("Nexent 2.8.5 导入与导出实现", "https://github.com/ModelEngine-Group/nexent/blob/v2.8.5/backend/management/services/agent/transfer.py", "用于核对平台模板"),
    ("生态环境部环评编制监督管理办法", "https://www.mee.gov.cn/gzk/gz/202112/t20211211_963804.shtml", "第十三条涉及编制质量控制"),
    ("重庆市 2025 年第二批环评文件质量抽查通报", "https://sthjj.cq.gov.cn/zwgk_249/zfxxgkml/zcwj/qtwj/202509/t20250917_15017524_wap.html", "附件第一项涉及总磷"),
    ("辽宁省 2024 年第一批环评文件复核意见", "https://sthj.ln.gov.cn/sthj/hjgl/jsxmgl/jsxmhjjg/2024072211163358544/index.shtml", "关注装填量与更换周期"),
]:
    p = fmt(doc.add_paragraph(), 17, after=2)
    link(p, name, target)
    run(p, "     " + note, 9.5, SUB)
    heights[-1] += 19

OUT.parent.mkdir(parents=True, exist_ok=True)
doc.save(OUT)
with ZipFile(OUT) as archive:
    assert archive.testzip() is None
    xml = archive.read("word/document.xml")
    assert xml.count(b"<w:pageBreakBefore") == 6
    assert xml.count(b"<w:hyperlink ") == 8
    assert xml.count(b"<w:tbl>") == 8
assert max(heights) < (sec.page_height-sec.top_margin-sec.bottom_margin) / 12700
review = Document(OUT)
assert len(review.sections) == 1 and len(review.tables) == 8
assert all(len(row.cells) == len(t.columns) for t in review.tables for row in t.rows)
print(OUT.name, "Estimated points per page:", [round(h) for h in heights],
      "Available:", round((sec.page_height-sec.top_margin-sec.bottom_margin) / 12700))
