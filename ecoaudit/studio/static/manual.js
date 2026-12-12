window.EA.createManual = function({esc,links,sourceHash}) {
  const panel=document.createElement("section");
  panel.className="manual";
  const $=id=>panel.querySelector("#manual-"+id);
  const names={fill:"一次装填量",cycles:"年整批报废次数",removed:"年吸附量",waste:"年废炭量",set_evidence:"设备套数"};
  const hints={
    fill:"按所选口径核对完整装置的用量。单级、单箱和单个吸附室的值不能直接代入。",
    cycles:"确认全年的更换次数就是整批报废次数。不要把理论寿命或单次周期当成年批次。",
    removed:"使用该设施范围全年实际吸附的污染物总量，核对原文中的时间与质量单位。",
    waste:"选择报告采用的年度废炭合计值。注意区分理论值、设计值和最终采用值。",
    set_evidence:"核对同类完整装置的套数，不要把吸附级数、箱数乘入。"
  };
  const chosen={};
  let rows=[], field="fill", revision="", result=null, loading=false, ready=false, saving=false;
  const required=()=>Object.keys(names).filter(k=>k!=="set_evidence" || $("basis").value==="per_set");
  const mass=n=>Number(n).toLocaleString("zh-CN",{maximumFractionDigits:9})+" kg";
  panel.innerHTML=`
    <h2>复算年废活性炭量</h2>
    <p class="intro">先选取同一年度、同一设施范围的原文，再确认计量口径。核查仅使用此报告的原文索引，计算结果会随顶部的复核记录一起导出。</p>
    <code id="manual-hash" hidden></code>
    <form autocomplete="off">
      <fieldset id="manual-fields">
        <legend>设施与计量口径</legend>
        <div class="conditions">
          <label>涉及设施或工序<input id="manual-facility" required maxlength="120" placeholder="填写同组设备的名称或编号"></label>
          <label>装填量口径<select id="manual-basis" required>
            <option value="">请选择</option><option value="total">全组一次装填总量</option><option value="per_set">单套完整设备的装填量</option>
          </select></label>
          <label id="manual-setLabel" hidden>完整设备套数<input type="number" id="manual-sets" min="1" max="1000000" step="1" placeholder="按原文填写"></label>
        </div>
        <p class="small" id="manual-basisHint">若原文仅给出单箱、单级的量，请先补齐整套装置的依据。</p>
        <div class="manual-grid">
          <aside><h3>选择待核对的字段</h3><div id="manual-picks"></div></aside>
          <div class="evidence">
            <div class="lookup"><h3 id="manual-name"></h3>
              <label>页码 <input type="number" id="manual-page" min="1" step="1" placeholder="全部"></label>
              <button type="button" class="btn" id="manual-find">查找</button>
              <button type="button" class="btn" id="manual-all">全部页</button></div>
            <p class="small" id="manual-fieldHint"></p>
            <div role="status" id="manual-info"></div>
            <div id="manual-choices"></div>
          </div>
        </div>
        <div class="attest"><label>复核说明<textarea required maxlength="800" id="manual-note" rows="3" placeholder="说明设备范围、测算年度、批次依据及所用假设。"></textarea></label>
        <label class="agreement"><input id="manual-check" type="checkbox" required>
          <span>我已核对各条证据属于同一项目、设施范围和年度，确认按整批报废计算，吸附物全部进入废炭，且无再生回用、跨年库存变化或其他显著质量增减。</span></label>
        <p class="small">无法确认时，请保留待核实状态。切换原文或修改口径后须重新确认。</p>
        <div class="manual-submit"><button type="submit" id="manual-go" class="btn pri" disabled>按所选证据复算</button>
          <span class="small" id="manual-tip"></span></div>
        <div role="alert" id="manual-error"></div></div>
      </fieldset>
    </form>
    <div id="manual-output" aria-live="polite"></div>`;
  const form=panel.querySelector("form");

  function sync(){
    const missing=required().filter(k=>!chosen[k]);
    const tip=loading?"正在读取原文…":saving?"正在校验引文…":!ready?"请先获取可用证据。":
      !$("facility").value.trim()||!$("basis").value?"请填写设施和装填量口径。":
      missing.length?`还需选择${missing.map(k=>names[k]).join("、")}。`:
      $("basis").value==="per_set"&&(!$("sets").value||!$("sets").checkValidity())?"请核对并填写完整设备套数。":
      !$("note").value.trim()?"请补充复核说明。":!$("check").checked?"请确认核算前提。":"";
    $("tip").textContent=tip;
    $("go").disabled=!!tip;
    $("find").disabled=$("all").disabled=loading;
  }
  function resetResult(){
    result=null;
    $("check").checked=false;
    $("output").replaceChildren();
    $("error").textContent="";
    sync();
  }
  function picks(){
    $("picks").innerHTML=required().map(k=>{
      const r=chosen[k];
      return `<button type="button" class="pick" data-key="${k}" aria-pressed="${k===field}">
        <span>${names[k]}</span><b>${r?esc(r.value)+" "+esc(r.unit):"待选"}</b>
        ${r?`<small>第 ${esc(r.pages?.join("、") || r.page)} 页 · ${esc(r.quote)}</small>`:""}</button>`;
    }).join("");
    $("picks").querySelectorAll("button").forEach(b=>b.onclick=()=>{field=b.dataset.key;draw();});
  }
  function draw(){
    picks();
    $("name").textContent=names[field];
    $("fieldHint").textContent=hints[field];
    const visible=rows.filter(r=>r.field===field);
    $("choices").innerHTML=visible.map((r,i)=>{
      const current=chosen[field]===r;
      return `<div class="option ${current?"selected":""}">
        <div><strong>第 ${esc(r.pages?.join("、") || r.page)} 页　${esc(r.value)} ${esc(r.unit)}</strong>
          <button type="button" data-index="${i}" class="btn${current?"":" pri"}" ${r.selectable?"":"disabled"}>${current?"取消选择":r.selectable?"选择该条":"暂不可用"}</button></div>
        <p><mark>${esc(r.quote)}</mark></p>
        <details${current?" open":""}><summary>查看原始行与工程范围</summary><blockquote>${esc(r.text)}</blockquote></details>
        <code>${r.asset_ids.map(esc).join(" · ")}</code>${r.reason?`<p class="warning">${esc(r.reason)}</p>`:""}
      </div>`;
    }).join("") || (loading||!ready?"":`<p class="small">当前范围未识别出这一字段。可尝试查看全部页，缺少可用原文时请暂缓复算。</p>`);
    $("choices").querySelectorAll("button").forEach(b=>b.onclick=()=>{
      const item=visible[Number(b.dataset.index)];
      if(!item?.selectable)return;
      if(chosen[field]===item)delete chosen[field];
      else chosen[field]=item;
      resetResult();
      draw();
    });
    $("choices").scrollTop=0;
    sync();
  }
  async function send(url,options){
    const response=await fetch(url,{...options,cache:"no-store"});
    const data=await response.json();
    if(!response.ok||data.error)throw Error(data.error||"未完成操作，请重新加载报告。");
    return data;
  }
  const failure=e=>e instanceof TypeError||e instanceof SyntaxError?"无法读取服务响应，请确认本地服务正在运行。":e.message;
  async function find(){
    if(loading||saving)return;
    if(!$("page").reportValidity())return;
    const p=$("page").value;
    loading=true;rows=[];
    $("info").textContent="正在检索原文…";draw();
    try{
      const d=await send(links.manualApi+"/candidates"+(p?"?page="+encodeURIComponent(p):""));
      if((revision && revision!==d.revision) || (sourceHash && d.source_sha256 && sourceHash!==d.source_sha256)){
        ready=false;
        for(const k of Object.keys(chosen))delete chosen[k];
        resetResult();
        throw Error("报告与原文索引的版本不一致，请刷新或重新建档后再选证。");
      }
      revision=d.revision;ready=true;
      $("hash").hidden=!d.source_sha256;
      $("hash").textContent="建档时的原件 SHA-256　"+(d.source_sha256||"");
      rows=d.candidates;
      for(const row of rows){
        const prev=chosen[row.field];
        if(prev && prev.quote===row.quote && prev.asset_ids.join()===row.asset_ids.join())chosen[row.field]=row;
      }
      $("page").max=d.pages;
      $("info").textContent=(p?`第 ${p} 页`:`全部 ${d.pages} 页`)+" · 切换字段可查看对应候选，所选原文跨页保留。";
    }catch(e){
      ready=false;
      $("info").textContent=failure(e);
    }finally{loading=false;draw();}
  }
  function renderResult(r){
    const values=Object.fromEntries(r.evidence.map(e=>[e.field,e.normalized]));
    const pass=r.status==="consistent";
    $("output").innerHTML=`<div class="receipt"><div class="section-title"><h3>${esc(r.facility)} · 人工复算</h3>
      <span class="pill ${pass?"ok":"wait"}">${pass?"在筛查容差内":"差异待复核"}</span></div>
      <p>${esc(r.formula)}</p>
      <div class="equation">${mass(values.fill)} × ${r.sets} × ${values.cycles} + ${mass(values.removed)} = <b>${mass(r.expected_kg)}</b></div>
      <p>报告填报 <b>${mass(r.reported_kg)}</b>，报告值减复算值为 <b>${mass(r.delta_kg)}</b>。本次容差为 ${mass(r.tolerance_kg)}。</p>
      <p class="small">${esc(r.tolerance)}。${esc(r.note)}</p>
      <p>复核说明　${esc(r.confirmation)}</p>
      <div class="scroll"><table class="rt"><thead><tr><th>字段</th><th>来源</th><th>原文</th><th>核算值</th></tr></thead><tbody>
      ${r.evidence.map(e=>`<tr><td>${names[e.field]}</td><td>第 ${esc(e.pages?.join("、") || e.page)} 页<code>${e.asset_ids.map(esc).join(" · ")}</code></td><td>${esc(e.quote)}
        ${e.source_parts?.length?`<details><summary>原文与工程范围</summary>${e.source_parts.map(p=>`<blockquote><code>${esc(p.asset_id)}</code>${esc(p.quote)}</blockquote>`).join("")}</details>`:""}</td><td>${esc(e.normalized)} ${esc(e.normalized_unit)}</td></tr>`).join("")}
      </tbody></table></div><p class="small">结果保留在此页，修改输入后将清空。可点击顶部“导出复核记录”保存。</p></div>`;
    if(panel.isConnected)$("output").scrollIntoView({block:"nearest"});
  }

  $("find").onclick=find;
  $("all").onclick=()=>{$("page").value="";find();};
  $("page").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();find();}};
  $("basis").onchange=()=>{
    const per=$("basis").value==="per_set";
    $("setLabel").hidden=!per;
    $("sets").disabled=!per;
    $("sets").required=per;
    $("sets").value="";
    delete chosen.set_evidence;
    if(field==="set_evidence")field="fill";
    $("basisHint").textContent=per?"单套用量须另外选择设备套数的原文，套数不可按吸附级数填写。":
      $("basis").value==="total"?"全组总量已覆盖所有设备，计算乘数固定为 1。":"请勿将单箱或单级用量代入。";
    resetResult();draw();
  };
  for(const id of ["facility","sets","note"])$(id).oninput=resetResult;
  $("check").onchange=()=>{$("check").checked?sync():resetResult();};
  form.onsubmit=async e=>{
    e.preventDefault();
    if($("go").disabled || !$("check").checked)return;
    const selection={basis:$("basis").value,sets:$("basis").value==="total"?1:Number($("sets").value),
      facility:$("facility").value.trim(),confirmed:$("check").checked,confirmation:$("note").value.trim()};
    for(const key of required()){
      const {asset_ids,quote,value,unit}=chosen[key];
      selection[key]={asset_ids,quote,value,unit};
    }
    result=null;saving=true;
    $("error").textContent="";$("output").replaceChildren();
    $("fields").disabled=true;sync();
    try{
      result=await send(links.manualApi+"/supplement",{method:"POST",headers:{"Content-Type":"application/json",
        "X-EcoAudit-Token":links.manualToken},body:JSON.stringify({revision,selection})});
      renderResult(result);
    }catch(e){
      result=null;
      $("check").checked=false;
      $("error").textContent=failure(e);
    }finally{
      saving=false;$("fields").disabled=false;sync();
    }
  };
  let started=false;
  return {
    show(body){body.replaceChildren(panel);if(!started){started=true;find();}},
    exportNotes(lines,clean){
      const r=result;
      if(!r)return;
      lines.push("## 年废活性炭量 · 人工选证复算","",clean(r.facility)+"　"+(r.basis==="total"?"全组总量":"单套用量")+"　乘数 "+r.sets,
        r.source_sha256?"建档时的原件 SHA-256　"+clean(r.source_sha256):"",
        "确认的核算条件　"+clean(panel.querySelector(".agreement span").textContent),
        clean(r.confirmation),"",clean(r.formula),`复算 ${mass(r.expected_kg)}，报告 ${mass(r.reported_kg)}，差值 ${mass(r.delta_kg)}，容差 ${mass(r.tolerance_kg)}。`,
        r.status==="consistent"?"在筛查容差内。":"差异待复核。",clean(r.note),"");
      for(const e of r.evidence){
        lines.push(`- ${names[e.field]} · 第 ${e.pages?.join("、") || e.page} 页 · ${clean(e.asset_ids.join(" / "))}　${clean(e.quote)}　按 ${e.normalized} ${clean(e.normalized_unit)} 计`);
        for(const p of e.source_parts||[])lines.push(`  - 第 ${p.page} 页 · ${clean(p.asset_id)}　${clean(p.quote)}`);
      }
      lines.push("");
    }
  };
};
