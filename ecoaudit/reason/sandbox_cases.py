"""Evidence-bound Studio cases. A snapshot owns the observations, rules and chapter map.

A case can bind only the approved fields of the requested project. Alternate
equipment envelopes and cost coefficients are modelling assumptions.
"""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import re

from ecoaudit.core.domain_registry import digest, load_domain
from ecoaudit.evidence_gate import _check_bound
from ecoaudit.ontology.graph_store import (build_graph, compile_ledger, workspace,
                                            _variable, _operator, add_anchor)
from ecoaudit.ontology.operations import ProjectSession
from ecoaudit.reason.builders import build_ledger
from ecoaudit.reason.counterfactual import solve_counterfactual, verify_plan, verify_states
from ecoaudit.studio.manual import _read

CASES = {"demo": {"eia":"DEMO","procurement":"SPEC"},
         "huainan": {"eia":"HN266"}, "dahua":{"eia":"GEIA","acceptance":"GSPEC"}}
_POLICY = {
    "demo": dict(id="capacity", label="同一排口年吸附能力覆盖目标，整套与单箱口径须先补证",
                 rule="m*n*s >= R", required=["fill_kg","removed_kg_y","times_per_year","ratio"]),
    "huainan": dict(id="F_mist", label="同一报告固份去除量与废过滤棉所含漆雾平衡，需核实其他去向",
                    rule="removed == captured", required=["removed","captured"]),
    "dahua": dict(id="capacity",label="逐排口年吸附容量覆盖量核对",rule="m*n*s >= R",
                   required=["fill_kg","removed_kg_y","times_per_year","ratio"]),
}


def _pin_inputs(graph, docs, case):
    """Extend only missing source fields. Preserve the original evidence of the old single-file ledger."""
    if case in ("demo","huainan"):
        idx = docs["eia"]
        source = build_ledger(idx)
        extra = ({"s":("ratio","动态吸附比例","比例")} if case=="demo" else {
            "pb_治理设施去除量_固份":("removed","平衡表治理设施去除量（固份）","t/a"),
            "fmist":("captured","废过滤棉含漆雾","t/a")})
        aliases = {}
        count = len(compile_ledger(graph).lifecycle["observations"])
        for k,(metric,label,unit) in extra.items():
            claim, = [v for v in source.claims.values() if v.var==k]
            ids = list(dict.fromkeys(c.asset_id.partition("#")[0] for c in claim.citations))
            address = dict(metric=metric,document=idx.project_code,sha256=idx.source_sha256,
                           stage="eia",nature="环评设计",project=graph.graph["project"],
                           scope="排口" if case=="demo" else "漆雾平衡",
                           outlet="DA001" if case=="demo" else "",unit=unit)
            aliases[metric] = "v_"+digest(address)[:24]
            record = dict(address=address,var=aliases[metric],label=label,ids=ids,value=claim.value,
                          field=metric,outlet_or_facility=address["outlet"], **address)
            _variable(graph,idx,record,count)
            count += 1
        if case=="huainan":
            rule = dict(id="F_mist",type="SUM_BALANCE",label="漆雾平衡复核",lhs="removed",
                        rhs="captured",op="eq",rtol=0,bindings={k:k for k in aliases})
            _operator(graph,len(graph),rule["id"],rule,aliases)
        else:
            # Repeated parameter-table assertions are distinct chapter anchors.
            for a in idx.assets:
                if a.kind == "ROW" and re.search("一次装填量|动态吸附量|更换频次",a.text):
                    add_anchor(graph,idx,a.asset_id)
    policy = deepcopy(_POLICY[case])
    if policy["id"]=="capacity":
        policy["definition"] = load_domain().rules["capacity"]
    graph.add_node("sandbox:"+case,kind="ScenarioPolicy",layer="L4",policy=policy,checksum=digest(policy))


def _documents(out_dir,reports_dir,case):
    if case not in CASES:
        raise ValueError("未注册的推演场景")
    return {stage:_read(Path(out_dir)/(code+"_assets.json"),code,Path(reports_dir))[0]
            for stage,code in CASES[case].items()}


def prepare_case(out_dir, reports_dir, case):
    """Explicit local publish, never performed as a side effect of Studio GET."""
    from ecoaudit.reason.major_change import pin_major_change
    docs = _documents(out_dir,reports_dir,case)
    store = workspace(out_dir,docs)
    version = store.head()
    g = store.load(version) if version else build_graph(docs)
    session = ProjectSession(store,{d.project_code:d for d in docs.values()})
    if version:
        session.inspect(version)
    if case=="dahua":
        pin_major_change(g,docs)
    if "sandbox:"+case not in g:
        _pin_inputs(g,docs,case)
    return store.save(g,parent=version,actor="VeriGraph",reason="冻结沙盘依据及原件定位")


def load_case(out_dir, reports_dir, case="demo", mode="base", version=None):
    docs = _documents(out_dir,reports_dir,case)
    store = workspace(out_dir,docs)
    indexes = {i.project_code:i for i in docs.values()}
    files = {k:Path(reports_dir)/idx.source_pdf for k,idx in indexes.items()}
    return ProjectSession(store,indexes).sandbox(version or store.head(),case,files,mode)


def _anchors(g, indexes):
    def ref(aid, chapter):
        code = aid.partition("_P")[0]
        a = indexes[code].get(aid)
        node = g.nodes["anchor:"+code+":"+aid]
        if a is None or a.text!=node["text"] or node["page"]!=a.page:
            raise ValueError("快照原文不符")
        return dict(asset_id=aid,chapter=chapter,document=code,page=a.page,table=a.table,
                    quote=a.text,sha256=indexes[code].source_sha256)
    return ref


def _bind(r, label, ref, chapter, permission="LOCKED", *, extras=(), **options):
    anchors = [ref(a,chapter) for a in r["ids"]]
    return dict(var=r["var"],label=label,unit=r["unit"],permission=permission,
                anchors=anchors+list(extras),**options)


def _derived(label,unit,expr,**kwargs):
    return dict(label=label,unit=unit,expr=expr,permission="DERIVED",**kwargs)


def _demo(rows, indexes, ref, mode):
    def pick(code, metric, scope=None):
        row, = [r for r in rows if r["field"]==metric and r["document"]==code
                and (not scope or r["scope"]==scope)]
        if row["address"]["outlet"]!="DA001":
            raise ValueError("设备身份不完整")
        return row
    def table(pattern):
        a, = [a for a in indexes["DEMO"].assets if a.kind=="ROW" and pattern in a.text]
        return ref(a.asset_id,"设备参数")
    baseline = pick("DEMO","fill_kg","排口")
    total = pick("DEMO","fill_kg","合计")
    spec = pick("SPEC","fill_kg")
    if total["value"]!=spec["value"] or baseline["value"]==total["value"]:
        raise ValueError("该版本不满足装填量冲突基准")
    lots = pick("DEMO","times_per_year")
    target = pick("DEMO","removed_kg_y")
    ratio = pick("DEMO","ratio")
    m = baseline["value"]
    masses = [m] if mode=="base" else [m,2*m,3*m,total["value"]]
    v = dict(
        stated=_bind(total,"环评整套装填量",ref,"核算依据"),
        specified=_bind(spec,"设备清单整套装填量",ref,"采购清单"),
        m=_bind(baseline,"推演装填量",ref,"设备参数","TUNABLE",extras=[table("一次装填量")],
                domain=masses,min=m,max=max(masses),fixed_cost=600),
        n=_bind(lots,"年更换批次",ref,"运行频次","TUNABLE",integer=True,min=1,max=12,fixed_cost=30),
        R=_bind(target,"年削减目标",ref,"污染物核算"),
        s=_bind(ratio,"动态吸附比例",ref,"核算依据",extras=[table("动态吸附量")]),
        months=dict(label="每年月份",unit="月/年",permission="LOCKED",value=12),
        cycle=_bind(pick("DEMO","cycle_months"),"更换间隔",ref,"运行频次","DERIVED",
                    extras=[table("更换频次")],expr="months/n"),
        capacity=_derived("吸附容量上限","kg/年","m*n*s"),
        absorbed=_derived("可实现削减量","kg/年","min(capacity,R)"),
        W=_bind(pick("DEMO","waste_kg_y"),"废活性炭年产生量",ref,"固废核算","DERIVED",expr="m*n+absorbed"),
        storage=_derived("一批最大暂存估算","kg","W/n",chapter="风险与贮存"),
        price=dict(label="试算炭采购价",unit="元/kg",permission="LOCKED",value=4),
        fee=dict(label="试算废炭处置单价",unit="元/kg",permission="LOCKED",value=3),
        op=_derived("年用炭费用","元/年","m*n*price",chapter="运行费用"),
        disp=_derived("年危废处置费用","元/年","W*fee",chapter="危废处置"))
    scenario = dict(variables=v,constraints=[dict(id="capacity",label="覆盖年削减目标",
                    lhs="capacity",op="ge",rhs="R",phase="compliance")],
                    costs=dict(operation="op",disposal="disp"),
                    diagnosis=dict(conflict="排口参数与整套装填量记载不一致",values=[m,total["value"]],
                                   evidence=baseline["ids"]+total["ids"]+spec["ids"]))
    correction = deepcopy(scenario)
    cv = correction["variables"]
    cv["m"] = _bind(baseline,"待核填报装填量",ref,"设备参数","CORRIGIBLE",extras=[table("一次装填量")],
                    alternatives=[dict(value=total["value"],asset_ids=spec["ids"]+total["ids"],
                                       reason="仅在确认两处均为同一整套口径后，按环评正文和清单提出副本勘误")])
    cv["n"] = _bind(lots,"原年更换批次",ref,"运行频次")
    correction["evidence"] = [dict(asset_id=r["ids"][0],value=r["value"],unit=r["unit"],variable="m")
                              for r in (total,spec)]
    assumptions = ["教学材料。设备参数页按单套试算，整套与单箱口径仍需确认。",
                   "原报告废炭量按整套装填量列示。若按参数页装填量并假定达标，年废炭量试算为 %.1f kg，不能作为原文。" % (m*lots["value"]+target["value"]),
                   "最多每年 12 批，按一次更换暂存。用炭 4 元/kg、处置 3 元/kg，设备及调度变更分别计 600、30 元，均仅为示例。",
                   "未取得风速、停留时间及其他设备边界实测资料，结果限于已列参数。"]
    if mode=="upgrade":
        assumptions.append("允许另购升级设备，装填量离散上限借用清单整套值，待厂家确认。")
    else:
        assumptions.append("本情景固定参数页装填量，只调整更换批次。")
    return scenario,correction,assumptions

def _case_inputs(case, ledger, indexes, ref, mode):
    rows = ledger.lifecycle["observations"]
    if case=="demo":
        return _demo(rows,indexes,ref,mode)
    if case=="huainan":
        variables = {}
        for metric,chapter in (("removed","涂装物料平衡"),("captured","废过滤棉核算")):
            r, = [r for r in rows if r["field"]==metric]
            variables[metric] = _bind(r,r["label"],ref,chapter)
        return dict(variables=variables),None,["两处原文均锁定。去除去向及统计口径缺少独立补证，不能替换任一填报值。"]
    variables = {}
    for outlet in ("DA003","DA004"):
        for name,metric in (("m","fill_kg"),("n","times_per_year"),("s","ratio"),("R","removed_kg_y")):
            r, = [r for r in rows if r["field"]==metric and r["document"]=="GEIA"
                  and r["address"]["outlet"]==outlet]
            variables[name+outlet] = _bind(r,outlet+" "+metric,ref,"吸附设施参数")
        variables["cap"+outlet] = _derived(outlet+" 年容量","kg/年",f"m{outlet}*n{outlet}*s{outlet}")
    return dict(variables=variables),None,["两个排口独立复核环评设计值。验收页单箱数据无法归属，未假设箱数或调大设备。",
                                             "原设计满足已列容量条件，零改动方案不代表实际运行状态。"]


def _dec(x):
    return Decimal(str(x))


def _same(x,y):
    return x is not None and abs(_dec(x)-_dec(y)) < Decimal("0.000001")


class _Review:
    """Adapter for the common five gates. A verified conflict is not a compliance certificate."""
    fields = {"evidence","comparison_scope","standard_reference"}
    claims = {"project_code","asset_id","sha256","page","table","chapter","quote","document"}

    def __init__(self, graph, ledger, case, scenario, correction, result, references):
        self.g,self.ledger,self.case = graph,ledger,case
        self.scenario,self.correction,self.result = scenario,correction,result
        self.refs = {r["asset_id"]:r for r in references}

    def stage(self, idx):
        return self.g.nodes["doc:"+idx.project_code]["stage"]

    def rebind(self, indexes):
        # A matching quotation does not prove the number in a graph observation.
        # Re-extract independently, including the unit, address and supporting ids.
        from ecoaudit.reason.lifecycle import parse_lifecycle
        docs = {stage:indexes[code] for stage,code in CASES[self.case].items()}
        if self.case=="dahua":
            rows = parse_lifecycle(docs)["observations"]
        else:
            fresh = build_graph(docs)
            _pin_inputs(fresh,docs,self.case)
            rows = compile_ledger(fresh).lifecycle["observations"]
        def signature(r):
            return digest([r["var"],r["address"],r["document"],r["field"],r["ids"],r["value"],r["unit"]])
        expected = {signature(r) for r in rows}
        self.bad = {aid for r in self.ledger.lifecycle["observations"] if signature(r) not in expected
                    for aid in r["ids"]}

    def record(self, idx, stage, row, cache):
        a = idx.get(row["asset_id"])
        src = self.refs.get(row["asset_id"])
        if not a or not src or not a.text or a.asset_id in self.bad or any(row[k]!=v for k,v in src.items()):
            return None
        if (row["quote"],row["page"],row["table"],row["document"])!=(a.text,a.page,a.table,idx.project_code):
            return None
        return dict(row,stage=stage)

    def scope_problems(self, scope, rows, records, documents):
        if scope!=self.case or set(self.refs)!={r["asset_id"] for r in records}:
            return ["引证集合与所选场景不一致"]
        versions = {(n["document"],n["sha256"]) for _,n in self.g.nodes(data=True) if n["kind"]=="Document"}
        if any((r["document"],r["sha256"]) not in versions for r in records):
            return ["原件与图谱项目不符"]
        for k,c in self.result["variables"].items():
            if c["var"] is None:
                continue
            a = self.ledger.vars[c["var"]].address
            if a["project"]!=self.g.graph["project"]:
                return ["引用了其他项目"]
            if self.case=="dahua" and (not k.endswith(a["outlet"]) or a["facility"]!="TA"+k[-3:]):
                return ["排口或设施错配"]
            if self.case=="demo" and a["outlet"]!="DA001":
                return ["设备排口不一致"]
        return []

    def verify_math(self, finding, records):
        errors = verify_states(self.ledger,self.scenario,self.result)["errors"]
        original = self.result["original"]["values"]
        physical = self.result["physical"]["values"]
        plans = self.result["pareto"]+self.result["corrections"]
        for p in plans:
            policy = self.correction if p["kind"]=="report_only" else self.scenario
            if not policy or not verify_plan(self.ledger,policy,p)["passed"]:
                errors.append("独立方案复核失败")
        if self.result["repair"] and self.result["repair"] not in self.result["pareto"]:
            errors.append("推荐项不属于已核验方案")
        if self.case=="demo":
            for v in [physical]+[p["values"] for p in plans]:
                m,n,r,s = (_dec(v[k]) for k in ("m","n","R","s"))
                cap = m*n*s
                waste = m*n+min(cap,r)
                if not all(_same(v[k],val) for k,val in dict(capacity=cap,absorbed=min(cap,r),W=waste,
                        storage=waste/n,cycle=12/n,op=m*n*_dec(v["price"]),disp=waste*_dec(v["fee"])).items()):
                    errors.append("废炭、周期、暂存或费用重算不符")
            if not _same(original["W"],_dec(original["stated"])*_dec(original["n"])+_dec(original["R"])):
                errors.append("原废炭量与整套口径不匹配")
        elif self.case=="huainan":
            diff = _dec(original["removed"])-_dec(original["captured"])
            if diff and (self.result["status"]!="infeasible" or plans):
                errors.append("锁定的冲突数值不能直接算平")
        else:
            for tag in ("DA003","DA004"):
                cap = _dec(original["m"+tag])*_dec(original["n"+tag])*_dec(original["s"+tag])
                if not _same(physical["cap"+tag],cap) or cap < _dec(original["R"+tag]):
                    errors.append("排口容量或可行性重算不符")
        return dict(replayed=len(plans),status=self.result["status"]),errors

    def review(self, finding, documents, records):
        policy = self.g.nodes["sandbox:"+self.case]
        rule = policy["policy"]
        metrics = {self.ledger.vars[c["var"]].address["metric"] for c in self.result["variables"].values()
                   if c["var"] is not None}
        ok = (digest(rule)==policy["checksum"] and rule["id"]==finding["standard_reference"]
              and set(rule["required"])<=metrics and rule["rule"]==_POLICY[self.case]["rule"])
        if rule["id"]=="capacity":
            ok = ok and rule["definition"]==load_domain().rules["capacity"]
        else:
            ok = ok and rule["id"] in self.ledger.constraints
        return dict(rule=rule["id"],label=rule["label"],policy_hash=policy["checksum"],
                    legal_determination=None), ([] if ok else ["工程规则不存在或缺少适用字段"])

    def limits(self, scope, records):
        return ["核验工程条件及原件引证，不出具法规符合性结论。"]


def simulate(graph,indexes,originals,case,mode="base"):
    if (case not in CASES or set(indexes)!=set(CASES[case].values()) or mode not in ("base","upgrade")
            or (case!="demo" and mode!="base") or "sandbox:"+case not in graph):
        raise ValueError("该快照尚无此场景或工程模式")
    ledger = compile_ledger(graph)
    ref = _anchors(graph,indexes)
    scenario,correction,assumptions = _case_inputs(case,ledger,indexes,ref,mode)
    result = solve_counterfactual(ledger,scenario)
    if correction:
        report = solve_counterfactual(ledger,correction)
        result["corrections"] = report["corrections"]
        result["search"]["corrections"] = len(report["corrections"])
    refs = {a["asset_id"]:a for c in result["variables"].values() for a in c["anchors"]}
    refs = list(refs.values())
    gate = _Review(graph,ledger,case,scenario,correction,result,refs)
    gate.rebind(indexes)
    finding = dict(evidence=[dict(a,project_code=a["document"]) for a in refs],comparison_scope=case,
                   standard_reference=_POLICY[case]["id"])
    check = _check_bound(finding,indexes,originals,load_domain(),gate,
                         minimum_sources=2 if case=="demo" else 1)
    if not check["passed"]:
        raise ValueError("沙盘终审核验失败 "+str(check["errors"]))
    result.update(case=case,project=graph.graph["project"],mode=mode,assumptions=assumptions,
                  references=refs,gate={k:v for k,v in check.items() if k!="verified_evidence"})
    return result
