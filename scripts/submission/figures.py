"""Generate editable-source vector figures as Windows Enhanced Metafiles, with no external assets."""
from ctypes import WinDLL, c_void_p, c_int, c_wchar_p, byref
from ctypes.wintypes import RECT
from math import atan2, sin, cos, pi

g = WinDLL("gdi32")
for name in ("CreateEnhMetaFileW","CloseEnhMetaFile","CreateSolidBrush","CreatePen","SelectObject","CreateFontW"):
    getattr(g,name).restype = c_void_p
g.CreateFontW.argtypes = [c_int]*13+[c_wchar_p]
ink, sea, jade, pale, blue, snow, gray, gold = "16394F","00776F","2EA697","E5F4EF","E5EFF7","FFFFFF","456475","B56C1C"


def rgb(c):
    return int.from_bytes(bytes.fromhex(c), "little")


class Canvas:
    def __init__(self, path, h=440):
        self.h=h
        self.dc=c_void_p(g.CreateEnhMetaFileW(None,str(path),None,None))
        if not self.dc:
            raise OSError("cannot create drawing")
        g.SetBkMode(self.dc,1)
        self.rect(0,0,1080,h,snow)

    def obj(self,o,draw):
        before=c_void_p(g.SelectObject(self.dc,c_void_p(o)))
        draw()
        g.SelectObject(self.dc,before)
        g.DeleteObject(c_void_p(o))

    def rect(self,x,y,w,h,c):
        b=c_void_p(g.CreateSolidBrush(rgb(c)))
        WinDLL("user32").FillRect(self.dc,byref(RECT(x,y,x+w,y+h)),b)
        g.DeleteObject(b)

    def line(self,pts,c=sea,lw=3):
        def draw():
            g.MoveToEx(self.dc,*pts[0],None)
            for x,y in pts[1:]:
                g.LineTo(self.dc,x,y)
        self.obj(g.CreatePen(0,lw,rgb(c)),draw)

    def arrow(self,pts,c=sea,lw=3):
        x,y=pts[-1]
        a=atan2(y-pts[-2][1], x-pts[-2][0])
        side=lambda d:(round(x-12*cos(a+d)),round(y-12*sin(a+d)))
        self.line(pts,c,lw)
        self.line([side(-.55),(x,y),side(.55)],c,lw)

    def txt(self,x,y,s,size=26,c=ink,b=False,center=True):
        g.SetTextColor(self.dc,rgb(c))
        g.SetTextAlign(self.dc,6 if center else 0)
        self.obj(g.CreateFontW(-size,0,0,0,700 if b else 400,0,0,0,134,0,0,5,0,"微软雅黑"),
                 lambda:g.TextOutW(self.dc,x,y,s,len(s)))

    def card(self,x,y,w,h,title,sub="",fg=sea,bg=pale):
        self.rect(x,y,w,h,bg)
        self.rect(x,y,6,h,fg)
        self.txt(x+w//2,y+(h//2-36 if sub else h//2-18),title,28,fg,True)
        if sub:
            self.txt(x+w//2,y+h//2+3,sub,24,ink)

    def close(self):
        g.DeleteEnhMetaFile(c_void_p(g.CloseEnhMetaFile(self.dc)))


def cover(a,theme):
    # Elevation of an industrial estate. The second report foregrounds the delegated links.
    a.rect(0,0,1080,465,ink)
    for x in range(30,1080,50):
        a.line([(x,0),(x,465)],"234959",1)
    for y in range(10,465,50):
        a.line([(0,y),(1080,y)],"234959",1)
    for x,y in [(70,185),(123,248),(853,129),(910,189)]:
        a.rect(x,y,28,370-y,"397780")
        a.rect(x-4,y,36,8,"85C3BC")
        for i in (20,43):
            a.rect(x,y+i,28,4,ink)
    for x,y,w,h,fc in [(26,314,164,95,"246273"),(745,280,255,128,"2B6772"),(325,229,179,180,"326F7D"),
                      (546,282,139,127,"46968C"),(902,333,151,76,"429790")]:
        a.rect(x,y,w,h,fc)
        a.line([(x-3,y),(x+w+3,y)],"C3F0DD",4)
        for dx in range(x+15,x+w-20,32):
            for dy in range(y+23,y+h-13,30):
                a.rect(dx,dy,15,10,("ABDCD3" if dx%3 else "6FB1AB"))
    for x,y in [(132,325),(311,325),(490,325),(669,325)]:
        a.rect(x,y+6,179,78,"217B7B")
        a.line([(x,y+7),(x+170,y-47),(x+170,y+7)],"99E4D0",6)
        for i in range(6):
            a.rect(x+12+i*27,y+30,17,33,"93D2C1")
    a.rect(0,410,1080,55,"0D3141")
    a.line([(0,410),(1080,410)],"7BCEC0",4)
    for x in range(30,1070,78):a.rect(x,434,40,4,"559896")
    if theme==1:
        pts=[(74,134),(265,190),(390,93),(565,152),(746,70),(982,115)]
        a.line(pts,"EFC575",4)
        for x,y in pts:
            a.rect(x-9,y-9,19,19,"F1D08F")
            a.rect(x-4,y-4,9,9,ink)
    else:
        for x,y in [(178,102),(392,134),(643,127),(793,182)]:
            a.line([(508,56),(x,56),(x,y)],"EFC575",4)
            a.rect(x-12,y-12,24,24,"EFC575")
            a.rect(x-6,y-6,12,12,ink)
            a.line([(x,y+12),(x,y+53)],"EFC575",2)
        a.rect(489,37,38,38,"F1D08F")
        a.rect(498,46,20,20,ink)


def draw(key,folder):
    path=folder/(key+".emf")
    a=Canvas(path,465 if key.startswith('cover') else 440)
    if key.startswith("cover"):
        cover(a,int(key[-1]))
    elif key=="team_route":
        a.rect(215,5,650,85,ink)
        a.txt(540,13,"16   园区核查主控",30,snow,True)
        a.txt(540,51,"定位企业与批次  /  分派问题  /  收回证据",23,"C4EBDD")
        a.line([(540,90),(540,122)])
        a.line([(130,122),(949,122)])
        for j,(t,s) in enumerate([("12   原件","跨期对账与排序"),("15   标准","适用范围与限值"),("13   工程","账本复算与整改"),("14   补件","复判与正式回扫")]):
            x=6+j*273
            a.arrow([(x+124,122),(x+124,152)])
            a.card(x,157,248,100,t,s,ink if j==1 else sea,blue if j==1 else pale)
            a.arrow([(x+124,258),(x+124,295)])
        a.rect(6,300,1067,57,ink)
        a.txt(540,312,"授权档案   /   13 个只读 MCP 工具   /   原件版本和证据锚点",26,snow,True)
        a.txt(540,383,"标准专家另接 Nexent 原生知识库     ·     审批权限独立保留给管家",25,sea,True)
    elif key=="graph_four":
        for j,(title,sub) in enumerate([("L1    原件资产","文件与版本     页码、表格单元和原文锚点"),("L2    工程事实","项目与阶段     设备、工序、排口和观测值"),("L3    法规语义","标准与条款     适用范围、限值和排除条件"),("L4    约束与治理","核算算子         本体候选、审批与版本记录")]):
            y=j*111+5
            a.rect(8,y,274,90,[ink,sea,ink,sea][j])
            a.txt(145,y+26,title,28,snow,True)
            a.rect(285,y,545,90,[blue,pale][j%2])
            a.txt(554,y+28,sub,24,ink)
            a.line([(830,y+45),(850,y+45),(850,216)])
        a.arrow([(850,216),(886,216)])
        a.rect(891,85,181,263,ink)
        for j,s in enumerate(["按版本","编译账本","复算与","冲突诊断"]):a.txt(981,115+j*52,s,29,snow,True)
    elif key=="system_layers":
        a.card(7,4,508,85,"Studio 材料工作台","上传原件、回看出处和补件")
        a.card(563,4,508,85,"Nexent 主控及四位专家","自然语言提问、委托与复核",ink,blue)
        for x in [262,817]:a.arrow([(x,90),(x,118)])
        a.rect(7,122,1064,54,ink)
        a.txt(539,132,"同一批授权材料   /   只读工具按项目和版本取证",27,snow,True)
        for j,(s,t) in enumerate([("证据索引","原文、表格、流程图"),("四层图谱","账本复算与冲突诊断"),("原生知识库","法规条款与适用条件")]):
            x=8+j*360
            a.arrow([(x+170,176),(x+170,205)])
            a.card(x,209,340,91,s,t)
            a.arrow([(x+170,301),(x+170,330)])
        a.rect(8,335,1062,90,ink)
        a.txt(539,342,"原件、引文、口径、计算、标准按项核验",28,snow,True)
        a.txt(539,383,"主控说明依据与行动建议      管家决定补件、复查或启动审批",24,"B7E6D9")
    elif key=="park_journey":
        for j,(t,s,r) in enumerate([("收齐材料","新交材料与旧档","认准企业和项目"),("对账查标","算差额、查条文","区分预测与实测"),("核实依据","回到原件和算式","逐项找出待核点"),("推动处理","明确找谁调记录","补件后再次判断")]):
            x=7+j*273
            a.rect(x,15,244,235,blue if j%2==0 else pale)
            a.txt(x+122,33,"0"+str(j+1),38,sea,True)
            a.txt(x+122,94,t,32,ink,True)
            a.txt(x+122,154,s,24,gray)
            a.txt(x+122,190,r,24,gray)
            if j<3:a.arrow([(x+244,132),(x+270,132)])
        a.arrow([(949,250),(949,294),(130,294),(130,255)])
        a.rect(7,330,1063,90,ink)
        a.txt(539,338,"企业补件回到原档     ·     通用经验另行审批",28,snow,True)
        a.txt(539,378,"确认表头关系后用于下一家企业，批准通报规则后回查授权档案",24,"B7E6D9")
    elif key=="learning_loop":
        a.card(7,9,440,87,"贵州轮胎  ·  第 107 页","提取表头与读数的相对位置")
        a.arrow([(454,53),(599,53)])
        a.card(610,9,461,87,"文水振刚  ·  接收端关闭模型","仅复用结构，数字重读本企业原件",ink,blue)
        for j,(s,n,v) in enumerate([("待审批","0","b198df0f29e5"),("批准发布","66","971e07256b5b"),("回滚","0","b198df0f29e5"),("恢复发布","66","75f14b70da46")]):
            x=9+273*j
            a.rect(x,143,240,218,pale if j%2 else blue)
            a.txt(x+120,157,s,28,ink,True)
            a.txt(x+120,212,n+" 组",44,sea if j%2 else gray,True)
            a.txt(x+120,302,v,25,gray)
            if j<3:a.arrow([(x+244,245),(x+267,245)])
        a.txt(539,388,"同一份接收方原件     /     生效时 66 组读数关系支持 72 项复核",26,sea,True)
    elif key=="sequence":
        for j,s in enumerate(["主控 16","标准 15","原件 12","证据与规范"]):
            x=132+j*270
            a.rect(x-122,4,244,58,ink if j in [0,3] else sea)
            a.txt(x,14,s,27,snow,True)
            a.line([(x,62),(x,429)],"98B5BA",2)
        for j,(u,v,s) in enumerate([(0,1,"查排放依据"),(1,3,"查项目标准，再检索原生库"),(1,0,"交回发现编号"),(0,2,"核对历史与优先事项"),(2,3,"回读档案"),(2,0,"交回跨期证据与清单"),(0,3,"按发现逐项复核三次，返回工作台")]):
            y=113+j*52
            a.arrow([(132+u*270,y),(132+v*270,y)],sea if v>u else gold)
            a.txt(132+(u+v)*135,y-35,s,24,ink)
    else:raise KeyError(key)
    a.close()
    return path
