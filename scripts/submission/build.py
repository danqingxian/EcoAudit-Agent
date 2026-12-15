"""Build both contest manuscripts from prose, frozen measurements and real UI captures."""
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
import hashlib
import json
import sys
import re
import subprocess

from docx import Document
from docx.shared import Pt, RGBColor, Mm
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align, WD_TAB_ALIGNMENT as Tab
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.part import Part
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from PIL import Image

from figures import draw

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
OUT = ROOT / "deliverables"
TMP = ROOT / "out" / "stage5"
OUT.mkdir(exist_ok=True)
TMP.mkdir(parents=True, exist_ok=True)
TITLES = ("", "环评智核开发设计文档", "Nexent平台上智能体整体设计思路及详细说明")
CHAPTERS = ([],["项目概述","整体方案设计","知识图谱构建方案","智能体构建方案","原始数据说明","数据处理说明","真实业务场景验证与系统评测"],
    ["Nexent 平台智能体整体设计思路","智能体配置与职责边界","MCP 工具与渐进式技能","原生知识库配置与检索验证","调用关系与执行时序","平台调试与迭代经验","真机示例问答与原件核验","提交文件与复建步骤"])
B, INK, MUTED, SEA, NAVY, TINT = "000000","1E313E","405D6C","006D68","173C52","EAF5F2"
W=468
BODY="微软雅黑"
HEAD="微软雅黑"
LAT="Calibri"
# Visible bounds in original screenshots. Cropping is nondestructive within Word.
CROPS={
 "native_bai":(0,0,999,478,465), "native_learn":(0,0,999,380,465),
 "historyB":(108,12,1145,197,461), "scanB":(107,12,1146,435,461),
 "bulletinB":(14,78,1221,519,461),
 "intake":(0,5,2100,1340,432), "priorityB":(107,12,1145,538,461),
 "baiQ":(108,27,1145,551,461), "repair":(110,12,1144,528,459),
 "approval5":(42,337,1215,657,450), "nex":(524,414,1572,1280,230),
}
# Native questions and answer extracts are separate, unmodified screen captures.
# Page-specific line/row spacing and figure width, relative to the common preset.
SPACING={(1,k):(21.5,6,8,1,12) for k in range(3,30)}
SPACING.update({(1,k):(20,5,7,1,12) for k in (8,)})
SPACING.update({(2,k):(22,6,8,1,12) for k in (3,5,6,8,9,12,16,18,19,21,22,23,25)})
SPACING.update({(1,k):(22,7,8,1,12) for k in (3,5,6,7,10,11,12,13,14,16,20,21,22,23,26,29)})


SPACING.update({(2,k):(20,5,7,1,12) for k in range(18,24)})
SPACING[(2,21)] = (18,5,5,0.97,11.5)
SPACING[(2,23)] = (19,5,6,1,12)


def x(tag,**attrs):
    node=OxmlElement(tag)
    for k,v in attrs.items():
        node.set(qn("w:"+k),str(v))
    return node


def text(p,s,sz=12,b=False,c=INK,font=BODY,latin=LAT):
    r=p.add_run(str(s))
    r.bold=b
    r.font.name=latin
    r.font.size=Pt(sz)
    r.font.color.rgb=RGBColor.from_string(c)
    f=r._element.get_or_add_rPr().rFonts
    f.set(qn("w:eastAsia"),font)
    return r


def para(p,line,after=0,before=0,align=None):
    f=p.paragraph_format
    f.line_spacing=Pt(line)
    f.space_after=Pt(after)
    f.space_before=Pt(before)
    f.widow_control=True
    f.keep_together=True
    if align is not None:p.alignment=align
    prop=p._p.get_or_add_pPr()
    for k in ("snapToGrid","autoSpaceDE","autoSpaceDN"):
        prop.append(x("w:"+k,val=0))
    return p


def line(p,c,pos="bottom",size=7,space=6):
    pp=p._p.get_or_add_pPr()
    bd=x("w:pBdr")
    bd.append(x("w:"+pos,val="single",sz=size,space=space,color=c))
    pp.append(bd)


def bookmark(p,n):
    p._p.insert(1,x("w:bookmarkStart",id=n,name="page"+str(n)))
    p._p.append(x("w:bookmarkEnd",id=n))


def innerlink(p,target):
    link=x("w:hyperlink",anchor="page"+str(target))
    for r in list(p._p.findall(qn("w:r"))):
        link.append(r)
    p._p.append(link)


def format_page(doc,num):
    s=doc.sections[0]
    s.page_width=Mm(210);s.page_height=Mm(297)
    s.left_margin=s.right_margin=Pt((595.28-W)/2)
    s.top_margin=Pt(61);s.bottom_margin=Pt(55)
    s.header_distance=Pt(23);s.footer_distance=Pt(23)
    s.different_first_page_header_footer=True
    st=doc.styles["Normal"]
    st.font.name=LAT;st.font.size=Pt(12)
    st._element.rPr.rFonts.set(qn("w:eastAsia"),BODY)
    st.paragraph_format.space_after=Pt(0)
    for name in ("Title","Heading 1","Heading 2"):
        style=doc.styles[name]
        style.font.color.rgb=RGBColor(0,0,0)
        style.font.name=LAT
        style.font.size=Pt({"Title":30,"Heading 1":22,"Heading 2":14}[name])
        style.font.bold=True
        fonts=style._element.rPr.rFonts
        for k in list(fonts.attrib):
            if "theme" in k.lower():del fonts.attrib[k]
        fonts.set(qn("w:eastAsia"),HEAD)
        pp=style._element.get_or_add_pPr()
        for z in list(pp):
            if z.tag==qn("w:pBdr"):pp.remove(z)
    s.header.paragraphs[0].style=doc.styles["Normal"]
    s.footer.paragraphs[0].style=doc.styles["Normal"]
    hp=para(s.header.paragraphs[0],15)
    hp.paragraph_format.tab_stops.add_tab_stop(Pt(W-1),Tab.RIGHT)
    text(hp,"环评智核     /     "+("开发设计" if num==1 else "Nexent 平台设计"),10.5,True,B)
    text(hp,"\t华为 ICT 大赛    ·    初赛材料  0"+str(num),10.5,False,B)
    line(hp,"96B8B6")
    fp=para(s.footer.paragraphs[0],15)
    fp.paragraph_format.tab_stops.add_tab_stop(Pt(W-1),Tab.RIGHT)
    text(fp,"ModelEngine Nexent    /    2.8.5       ·       V11",10.5,False,MUTED)
    text(fp,"\t",10.5)
    fp._p.append(x("w:fldSimple",instr="PAGE"))
    line(fp,"BFD1D5","top",6,6)
    prop=doc.core_properties
    prop.author="环评智核项目组";prop.last_modified_by=prop.author;prop.title=TITLES[num]
    prop.subject="工业园区环保管家可进化决策智能体";prop.comments=""
    prop.keywords="环评智核, ModelEngine Nexent, 工业园区, 环境管理"
    doc.settings.element.append(x("w:doNotCompressPictures"))


def figure(doc,key,alt,scale=1):
    p=doc.add_paragraph()
    p.alignment=Align.CENTER
    p.paragraph_format.space_before=Pt(3)
    p.paragraph_format.space_after=Pt(3)
    p.paragraph_format.line_spacing=1.0
    p.paragraph_format.keep_with_next=True
    p._p.get_or_add_pPr().append(x("w:snapToGrid",val=0))
    r=p.add_run()
    if key in CROPS or key.startswith("native_"):
        fn=next((HERE/"screens").glob(key+".*"))
        iw,ih=Image.open(fn).size
        l,t,right,bottom,w=CROPS.get(key,(0,0,iw,ih,465))
        w*=scale
        assert l>=0 and t>=0 and right<=iw and bottom<=ih and right>l and bottom>t
        pic=r.add_picture(str(fn),width=Pt(w),height=Pt(w*(bottom-t)/(right-l)))
        bf=pic._inline.xpath(".//pic:blipFill")[0]
        clip=x("a:srcRect")
        for att,v in zip("ltrb",(l/iw,t/ih,1-right/iw,1-bottom/ih)):
            clip.set(att,str(round(v*100000)))
        bf.insert(1,clip)
    else:
        f=draw(key,TMP)
        w=W*scale
        # python-docx creates a valid inline drawing structure before the EMF is attached.
        tmp=BytesIO()
        Image.new("RGB",(2,2),"white").save(tmp,"PNG")
        pic=r.add_picture(tmp,width=Pt(w),height=Pt(w*(465 if key.startswith("cover") else 440)/1080))
        part=Part(PackURI("/word/media/"+key+".emf"),"image/x-emf",f.read_bytes(),doc.part.package)
        pic._inline.xpath(".//a:blip")[0].set(qn("r:embed"),doc.part.relate_to(part,RT.IMAGE))
    pic._inline.docPr.set("descr",alt)
    pic._inline.docPr.set("name",key)
    return p


def table(doc,cols,rows,pad=5,fs=10.5):
    assert all(len(r)==len(cols) for r in rows)
    tab=doc.add_table(rows=len(rows),cols=len(cols))
    tab.autofit=False
    tab.alignment=WD_TABLE_ALIGNMENT.CENTER
    widths=[W*v/sum(cols) for v in cols]
    prop=tab._tbl.tblPr
    m=x("w:tblCellMar")
    for tag,v in (("top",pad),("bottom",pad),("left",5),("right",5)):
        m.append(x("w:"+tag,w=round(20*v),type="dxa"))
    prop.append(m)
    b=x("w:tblBorders")
    for t in ("top","bottom","left","right","insideH","insideV"):
        b.append(x("w:"+t,val="single",sz=5,color="D9D9D9"))
    prop.append(b)
    for col,w in zip(tab.columns,widths):col.width=Pt(w)
    for i,(row,data) in enumerate(zip(tab.rows,rows)):
        pp=row._tr.get_or_add_trPr()
        pp.append(x("w:cantSplit"))
        if not i:pp.append(x("w:tblHeader"))
        for j,(cell,value) in enumerate(zip(row.cells,data)):
            cell.width=Pt(widths[j])
            cell.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER
            cell._tc.get_or_add_tcPr().append(x("w:shd",fill=NAVY if not i else ("FFFFFF" if i%2 else "F1F6F8")))
            value=str(value)
            ishash=bool(re.fullmatch(r"[0-9a-f]{32}\n[0-9a-f]{32}",value))
            p=para(cell.paragraphs[0],14 if ishash else 16)
            text(p,value,10 if ishash else fs,not i or (not j and not ishash and len(value)<=14),
                 "FFFFFF" if not i else (SEA if not j else INK),latin="Consolas" if ishash else LAT)
    para(doc.add_paragraph(),3,4)


def cover(doc,num):
    p=para(doc.add_paragraph(),24,0,4)
    text(p,"华为 ICT 大赛     /     ModelEngine Nexent 专项赛",13,True,B)
    p.paragraph_format.tab_stops.add_tab_stop(Pt(W-1),Tab.RIGHT)
    text(p,"\t初赛材料   0"+str(num),13,True,SEA)
    p=para(doc.add_paragraph(),25,10,54)
    text(p,"工业园区环保管家可进化决策智能体",15,True,SEA)
    p=para(doc.add_paragraph(style="Title"),44,10)
    text(p,("环评智核\n开发设计文档" if num==1 else "Nexent 平台上智能体\n整体设计思路及详细说明"),31 if num==1 else 28,True,B,HEAD)
    p=para(doc.add_paragraph(),25,24)
    text(p,"基于华为 ModelEngine Nexent" if num==1 else "环评智核    /    配置、调用与实测",15,False,MUTED)
    figure(doc,"cover"+str(num),"园区治理设施及档案协作示意图")
    p=para(doc.add_paragraph(),23,9,20)
    text(p,("从一份验收报告追到历年档案" if num==1 else "从一句日常提问追到原件依据"),15,True,B)
    text(para(doc.add_paragraph(),20,0),("以八家企业的十三份公开材料，说明园区如何查出影响排放判断的数据差异，选择下一步核实办法，并将审查经验用于后续项目。" if num==1 else "以一主控、四专家的正式团队为例，说明如何绑定原生法规库、逐项复核工程数据，并在新环境还原工具和技能。"),12,False,INK)
    p=para(doc.add_paragraph(),19,0,54)
    text(p,"V11    /    Nexent 2.8.5",12,True,SEA)
    p.paragraph_format.tab_stops.add_tab_stop(Pt(W-1),Tab.RIGHT)
    text(p,"\t2026 年 12 月",11.5,False,MUTED)


def toc(doc,num,pages):
    p=para(doc.add_paragraph(),18,6)
    p.paragraph_format.page_break_before=True
    text(p,"阅 读 导 引    /    0"+str(num),11,True,SEA)
    text(para(doc.add_paragraph(style="Heading 1"),34,8),"目录",23,True,B)
    intro=("若从园区管理岗位出发，可先看第一章的收件问题，再看第七章如何给企业回电话。图谱、数据处理与算法章节解释结论为什么能回到原件。" if num==1 else "可先读第七章四个场景的六段原生对话，再沿第五章调用顺序查第二至四章的配置。复建团队时，第八章给出文件路径、校验办法和操作次序。")
    text(para(doc.add_paragraph(),20,10),intro,12)
    for i,heading in enumerate(CHAPTERS[num],1):
        part=[(j,t) for j,(n,t,_) in enumerate(pages,3) if n==i]
        start=part[0][0];end=part[-1][0]
        p=para(doc.add_paragraph(),24,2,16 if num==1 else 11)
        p.paragraph_format.tab_stops.add_tab_stop(Pt(W-1),Tab.RIGHT)
        text(p,f"{i:02d}   ",14,True,SEA)
        text(p,heading,14,True,B)
        text(p,"\t"+(f"{start:02d} – {end:02d}" if start!=end else f"{start:02d}"),12,True,SEA)
        innerlink(p,start)
        desc=part[0][1]+("   /   "+part[-1][1] if len(part)>1 and len(part[0][1]+part[-1][1])<36 else "")
        p=para(doc.add_paragraph(),18,7)
        text(p,desc,11,False,MUTED)
        line(p,"D2DFE1",size=4,space=4)
    p=para(doc.add_paragraph(),19,0,20)
    text(p,"版本依据    9acf8e8     ·     2026 年 12 月 15 日冻结",11,True,SEA)


def build(num,pages):
    doc=Document()
    format_page(doc,num)
    cover(doc,num)
    toc(doc,num,pages)
    fidx=0
    for n,(ch,title,blocks) in enumerate(pages,3):
        leading,pad,gap,scale,sz=SPACING.get((num,n),(20,5,7,1,12))
        p=para(doc.add_paragraph(),17,5)
        p.paragraph_format.page_break_before=True
        text(p,f"{ch:02d}     /     "+CHAPTERS[num][ch-1],11,True,SEA)
        bookmark(p,n)
        p=para(doc.add_paragraph(style="Heading 1"),35,13)
        text(p,title,22 if len(title)<=19 else 19,True,B,HEAD)
        for item in blocks:
            if isinstance(item,str):
                p=para(doc.add_paragraph(),leading,gap,align=Align.JUSTIFY)
                text(p,item,sz)
            elif item[0]=="h":
                p=para(doc.add_paragraph(style="Heading 2"),22,4,4)
                text(p,item[1],14,True,B,HEAD)
            elif item[0]=="note":
                p=para(doc.add_paragraph(),leading,3,7)
                p.paragraph_format.left_indent=Pt(10)
                p.paragraph_format.right_indent=Pt(10)
                p._p.get_or_add_pPr().append(x("w:shd",fill=TINT))
                text(p,item[1]+"    ",11.5,True,SEA)
                text(p,item[2],11.5)
            elif item[0]=="table":
                table(doc,item[1],item[2],pad=pad,fs=10 if num==1 and n in (15,19,21,24,28) else 10.5)
            elif item[0]=="fig":
                if item[1].startswith("native_") and item[1].endswith("_q"):
                    figure(doc,item[1],"Nexent 原生对话提问",scale)
                    continue
                fidx+=1
                figure(doc,item[1],item[2],scale)
                p=para(doc.add_paragraph(),16,8,align=Align.CENTER)
                text(p,f"图 {num}-{fidx}    "+item[2],10.5,False,MUTED)
            else:raise ValueError(item[0])
    doc.save(OUT/(TITLES[num]+".docx"))


def main():
    import argparse
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--only",type=int,choices=(1,2))
    cli.add_argument("--docx-only",action="store_true")
    args=cli.parse_args()
    if args.only!=2:
        import design
        build(1,design.pages)
    if args.only!=1:
        import platform_content, cases
        build(2,platform_content.pages+cases.pages)
    if not args.docx_only:
        cmd=["powershell.exe","-NoProfile","-NonInteractive","-File",str(HERE/"export.ps1"),str(OUT)]
        if args.only:cmd.append(TITLES[args.only])
        subprocess.run(cmd,check=True)


if __name__=="__main__":
    main()
