/* 环评智核 · 核查工作台。数据由页面内嵌的 window.EA 提供（服务端和静态导出相同）。 */
{
const EA = window.EA || {};
const $ = (s, r = document) => r.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const SEV = ["HIGH", "MEDIUM", "LOW", "INFO"];
const SEVCN = {HIGH: "较高", MEDIUM: "中等", LOW: "一般", INFO: "提示"};
const SEVCOL = {HIGH: "var(--red)", MEDIUM: "var(--amber)", LOW: "var(--blue)", INFO: "var(--grey)"};
const L = EA.links || {};
const reportUrl = code => (L.report || "/report/{code}").replace("{code}", encodeURIComponent(code));
const fmt = v => { const n = Number(v); if (!isFinite(n) || v === "" || v === null || typeof v === "boolean") return esc(v); return esc(Math.abs(n) >= 1000 ? n.toLocaleString("zh-CN", {maximumFractionDigits: 3}) : String(+n.toFixed(4))); };
const UNIT = "(?:kg\\/a|t\\/a|kg|t|mg\\/m³|m³\\/h|天|d|h|%|次\\/a|个月)";
const emph = s => esc(s).replace(new RegExp("(\\d+(?:\\.\\d+)?\\s?" + UNIT + ")", "g"), "<b>$1</b>");
const statusPill = ok => ok === true ? '<span class="pill ok">成立</span>' : ok === false ? '<span class="pill bad">不成立</span>' : '<span class="pill na">参考</span>';

function tallyBar(t, total) {
  return '<div class="bar">' + SEV.map(s => t[s] ? `<i style="width:${100 * t[s] / total}%;background:${SEVCOL[s]}" title="${SEVCN[s]} ${t[s]}"></i>` : "").join("") + "</div>";
}
function legend(t) {
  return '<div class="legend">' + SEV.filter(s => t[s]).map(s => `<span><i style="background:${SEVCOL[s]}"></i>${SEVCN[s]} ${t[s]}</span>`).join("") + "</div>";
}

/* ---------- 大图查看 ---------- */
const lb = document.createElement("div");
lb.className = "lb";
lb.innerHTML = "<img alt=''><p></p>";
document.body.appendChild(lb);
lb.addEventListener("click", () => lb.classList.remove("on"));
document.addEventListener("keydown", e => { if (e.key === "Escape") lb.classList.remove("on"); });
function openImg(src, cap) { $("img", lb).src = src; $("p", lb).textContent = cap + "　·　点击任意处关闭"; lb.classList.add("on"); }

/* ---------- 复制 ---------- */
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-copy]");
  if (!b) return;
  const t=b.textContent;
  try { await navigator.clipboard.writeText(b.dataset.copy); b.textContent="已复制"; }
  catch { b.textContent="请手动复制"; }
  setTimeout(()=> b.textContent=t,1400);
});

/* =================== 报告页 =================== */
function showScope(R) {
  const c=R.meta.coverage || {};
  const unread = c.unreadable_pages || [];
  const hasWarnings = unread.length || c.warnings?.length || ["insufficient","no_text"].includes(c.status);
  return `<div class="scope ${hasWarnings ? "attention" : ""}">
    <strong>核查范围</strong><div>${esc(c.message || "仅列出当前版本已执行的检查，未识别的内容需人工核对。")}
    ${c.warnings?.length ? `<ul>${c.warnings.map(w=>`<li>${esc(w)}</li>`).join("")}</ul>` : ""}
    ${unread.length ? `<details><summary>${unread.length} 页没有可读文字，请对照扫描原件</summary><div>${esc(unread.join("、"))}</div></details>` : ""}
    ${R.routing?.source?.pages_note ? `<p>${esc(R.routing.source.pages_note)}</p>` : ""}</div></div>`;
}

// Keep reviewer notes in this page only. Download requires an explicit user action.
function reviewNotes(R) {
  const notes = new Map();
  const states = ["待复核", "需修改", "待补资料", "已核实无误"];
  const clean = s => String(s ?? "").replace(/\s+/g," ").replace(/[\\`*_[\]()<>#|~!]/g,"\\$&");
  function label(id){return notes.get(id)?.state || states[0];}
  function update(){
    const done=R.findings.filter(f=>label(f.id)!==states[0]).length;
    $("#recordCount").textContent=`已记录 ${done} / ${R.findings.length} 条`;
    document.querySelectorAll(".review-status").forEach(b=>b.textContent=label(b.dataset.rid));
  }
  function form(f){
    const n=notes.get(f.id);
    return `<div class="review">
      <label>人工复核<select id="decision">${states.map(s=>`<option${s===label(f.id)?" selected":""}>${s}</option>`).join("")}</select></label>
      <label>备注<input id="memo" maxlength="1000" placeholder="记录待查参数、页码或处理意见" value="${esc(n?.memo)}"></label></div>`;
  }
  function bind(f){
    const put=()=>{notes.set(f.id,{state:$("#decision").value,memo:$("#memo").value});update();};
    $("#decision").onchange=put;
    $("#memo").oninput=put;
  }
  function save(){
    const c=R.meta.coverage||{};
    const lines=[`# ${clean(R.title)} · 送审前复核记录`,"",`项目编号 ${clean(R.code)} · 导出时间 ${new Date().toLocaleString("zh-CN")}`,"",
      clean(c.message || "仅列出本次执行的核查，未覆盖项需人工复核。"),
      ...(c.warnings||[]).map(w=>`- ${clean(w)}`),c.unreadable_pages?.length ? `- 无可读文字的页码 ${clean(c.unreadable_pages.join("、"))}`:"",
      "",`共 ${R.findings.length} 条系统疑点，以下处理意见由复核人员填写。`,""];
    for(const f of R.findings){
      lines.push(`## ${clean(f.id)}　${clean(f.category)}`,"",`**${label(f.id)}**　${clean(notes.get(f.id)?.memo || "未填写备注")}`,"",clean(f.conclusion),"");
      for(const p of f.evidence) for(const it of p.items) lines.push(`- 第 ${p.page} 页 ${clean(it.asset_id)}　${clean(it.quote)}`);
      if(f.calc?.formula) lines.push("",`核算公式　${clean(f.calc.formula)}`);
      if(f.standards.length) lines.push("",`依据　${f.standards.map(clean).join("；")}`);
      lines.push("");
    }
    if(R.comparison){
      const x=R.comparison.cross;
      lines.push("## 跨文件核对","",clean(x.project)+"　"+clean(x.facility)+"　"+clean(comparisonStatus[x.status]),"",clean(x.reason||x.note),"");
      for(const c of x.comparisons || []){
        const docs=Object.entries(c.values).map(([k,v])=>clean(k)+"　"+(v.join(" / ")||"—"));
        lines.push("- "+clean(fieldNames[c.field])+"　"+docs.join("　")+"　"+clean(comparisonStatus[c.status]));
      }
      for(const e of x.evidence || []){
        lines.push("- "+clean(e.document)+"　"+clean(fieldNames[e.field]||e.field));
        for(const part of e.source_parts || [e])lines.push("  - "+clean(part.asset_id)+"　第 "+clean(part.page)+" 页　"+clean(part.quote));
      }
      const basis=R.comparison.scenarios?.[0]?.basis_note;
      if(basis)lines.push("",clean(basis),"");
      for(const s of R.comparison.scenarios || [])lines.push("- 按 "+clean(s.evidence?.[0]?.value)+" kg 装填量和填报吸附量试算，年废炭量为 "+clean(s.expected_kg)+" kg，填报 "+clean(s.reported_kg)+" kg。");
      lines.push("");
    }
    EA.manual?.exportNotes(lines,clean);
    lines.push("供编制单位内部复核。零疑点不代表整份报告通过审查。");
    const url=URL.createObjectURL(new Blob(["\ufeff",lines.join("\n")],{type:"text/markdown;charset=utf-8"}));
    const a=document.createElement("a");
    a.href=url;a.download=`${R.code}_复核记录.md`;a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  return {label,update,form,bind,save};
}

const fieldNames = {fill_kg:"单次装填量（kg）",cycles:"年更换次数",removed_kg:"年吸附量（kg）",waste_kg:"年废炭量（kg）"};
const comparisonStatus = {review:"数值有差异",consistent:"数值一致",insufficient:"资料不足",partial:"部分可比"};
function renderComparison(body,R) {
  const {cross:x,scenarios:checks=[],documents={}}=R.comparison;
  const mark=s=>`<span class="pill ${s==="review"?"bad":s==="consistent"?"ok":"wait"}">${esc(comparisonStatus[s]||"待核实")}</span>`;
  const columns=Object.keys(x.comparisons?.[0]?.values || {});
  const documentLabel=code=>`${esc(code===R.code?"报告":"附件")} · ${esc(code)}`;
  const table=rows=>`<div class="scroll"><table class="rt"><thead><tr>${rows[0].map(c=>`<th>${c}</th>`).join("")}</tr></thead><tbody>
    ${rows.slice(1).map(row=>`<tr>${row.map(c=>`<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
  const fmtKg=v=>v==null?"—":`${fmt(v)} kg`;
  const title=`<div class="section-title"><h2>跨文件核对${x.facility?" · "+esc(x.facility):""}</h2>${mark(x.status)}</div>`;
  if(!columns.length){
    body.innerHTML=`<div class="blank">${title}<p>${esc(x.reason||"未识别到同一项目、同一设施的可比数据。")}</p></div>`;
    return;
  }
  const compare=table([["核对字段",...columns.map(documentLabel),"状态"],...x.comparisons.map(c=>[
    esc(fieldNames[c.field]||c.field),...columns.map(k=>c.values[k]?.map(fmt).join(" / ")||"—"),mark(c.status)])]);
  const balance=checks.length?table([["装填量", "年批次", "年吸附量", "推算废炭量", "填报废炭量", "填报减推算", "结果"],
    ...checks.map(c=>{
      const v=Object.fromEntries(c.evidence.map(e=>[e.field,e.value]));
      return [fmtKg(v.fill_kg),fmt(v.cycles),fmtKg(v.removed_kg),fmtKg(c.expected_kg),fmtKg(c.reported_kg),fmtKg(c.delta_kg),mark(c.status)];
    })]):"";
  body.innerHTML=`<div class="route compare">${title}
    <p class="concl">${esc(x.project)}　${esc(x.note)}</p>
    <p class="hint">一行有多个值时请逐条核实。空白项以“—”表示，不能当作零。</p>
    ${compare}
    <section class="sec"><h3>年废活性炭量复算</h3>
    ${checks.length?`<div class="calc"><div class="f">${esc(checks[0].formula)}</div><p>${esc(checks[0].basis_note || "按主报告填写的年吸附量试算。")}</p>${balance}<div class="notes">${esc(checks[0].tolerance)}</div></div>`:
      `<p>缺少完整、可唯一定位的年度数据，未自动复算。请复核装填总量、年更换次数、年吸附量与年废炭量。</p>`}</section>
    <section class="sec"><h3>关联原文</h3><div class="ev">${columns.map(k=>`<div class="page">
      <div class="pl"><b>${documentLabel(k)}</b></div>
      ${documents[k]?`<div class="refname">${esc(documents[k])}</div>`:""}
      <div class="q">${x.evidence.filter(e=>e.document===k).map(e=>`<div><strong>${esc(fieldNames[e.field]||e.field)}</strong>
      ${(e.source_parts || [e]).map(part=>`<p>第 ${esc(part.page)} 页 · ${esc(part.quote)}</p><code>${esc(part.asset_id)}</code>`).join("")}</div>`).join("")||"暂无带设施编号的证据"}</div></div>`).join("")}</div></section></div>`;
}

function renderReport(R) {
  const notes = reviewNotes(R);
  const root = $("#app");
  const F = R.findings;
  const tally = {}; SEV.forEach(s => tally[s] = 0); F.forEach(f => tally[f.severity]++);
  const m = R.meta;
  const rc = R.rootcause && R.rootcause.diagnosis;
  const tabs = [["findings", "疑点清单", F.length]];
  if (R.comparison) tabs.push(["comparison", "跨文件核对", comparisonStatus[R.comparison.cross.status] || "待复核"]);
  if (!EA.static && L.manualApi && EA.createManual) {
    EA.manual = EA.createManual({esc,links:L,sourceHash:m.sha256});
    tabs.push(["supplement", "人工选证复算", ""]);
  }
  if (rc?.n_constraints > 0 && R.rootcause.graph) tabs.push(["rootcause", "核算关系图", rc.n_constraints]);
  tabs.push(["passed", "核对明细", R.passed.length]);
  if (R.routing?.pages_total) tabs.push(["routing", "章节范围", R.routing.pages_parsed + "/" + R.routing.pages_total + " 页"]);
  const llm = m.llm?.calls ? `<span>大模型 <b>${esc(m.llm.model)}</b> 参与抽取</span>` : "";
  root.innerHTML = `
  <section class="head"><div class="wrap">
    <div><div class="crumb"><a href="${esc(L.home)}">总览</a> / ${esc(R.kind)} 报告 · ${esc(R.code)}</div>
      <h1>${esc(R.title)}</h1>
      <div class="sub num"><span><b>${esc(m.pages)}</b> 页</span><span><b>${fmt(m.lines)}</b> 行${m.cells ? ` · <b>${fmt(m.cells)}</b> 个表格单元格` : ""}已索引</span><span>核查用时 <b>${esc(m.seconds)}</b> 秒</span>${llm}</div></div>
    <div class="tally"><div class="big"><strong class="num">${F.length}</strong><span>条待复核疑点${R.blocked ? `，拦截 ${R.blocked} 条` : ""}</span></div>${tallyBar(tally, F.length || 1)}${legend(tally)}</div>
    ${showScope(R)}
    <div class="records"><span><b id="recordCount"></b> · 复核意见仅保留在当前页面，请在离开前导出。</span><button class="btn" id="saveNotes">导出复核记录 ↓</button></div>
    <nav class="tabs" role="tablist">${tabs.map(t => `<button data-tab="${t[0]}" role="tab">${t[1]}${t[2] !== "" ? `<em>${esc(t[2])}</em>` : ""}</button>`).join("")}</nav>
  </div></section>
  <div class="wrap" id="tabbody"></div>`;
  const body = $("#tabbody");
  $("#saveNotes").onclick=notes.save;
  notes.update();
  let filter = "ALL", cur = null;

  function showTab(name, keepHash) {
    root.querySelectorAll(".tabs button").forEach(b => { b.classList.toggle("on", b.dataset.tab === name); b.setAttribute("aria-selected", String(b.dataset.tab===name)); });
    if (name === "findings") findingsView();
    else if (name === "rootcause") rootView();
    else if (name === "comparison") renderComparison(body,R);
    else if (name === "supplement") EA.manual.show(body);
    else if (name === "passed") passedView();
    else routingView();
    if (!keepHash) history.replaceState(null, "", name === "findings" ? (cur ? "#" + cur : "#") : "#" + name);
  }
  root.querySelectorAll(".tabs button").forEach(b => b.onclick = () => showTab(b.dataset.tab));

  function findingsView() {
    if (!F.length) {
      const empty = ["insufficient","no_text"].includes(m.coverage?.status) || !R.passed.length;
      body.innerHTML = `<div class="blank"><h2>${empty?"资料不足，暂时无法判断":"已查范围内未检出疑点"}</h2>
        <p>${empty?"请核对原件是否含可检索文字、可识别的表头、工艺说明和装置参数，补充后再提交。":"请查看核对明细，继续人工复核未覆盖的环节。"}</p>
        <p>零疑点不代表整份报告通过审查。</p>${L.upload ? `<a class="btn" href="${esc(L.upload)}">重新上传</a>`:""}</div>`;
      return;
    }
    const sevs = SEV.filter(s => tally[s]);
    body.innerHTML = `<div class="split"><aside class="list">
      <div class="filters"><button data-f="ALL">全部 ${F.length}</button>${sevs.map(s => `<button data-f="${s}">${SEVCN[s]} ${tally[s]}</button>`).join("")}</div>
      <div class="flist"></div>
      <div class="kbd"><kbd>↑</kbd> <kbd>↓</kbd> 切换疑点　<kbd>Esc</kbd> 关闭大图</div></aside>
      <article class="detail" id="detail" aria-live="polite"></article></div>`;
    body.querySelectorAll(".filters button").forEach(b => b.onclick = () => { filter = b.dataset.f; drawList(); if (!visible().some(f=>f.id===cur)) select(visible()[0]?.id); });
    drawList();
    select(cur && F.find(f => f.id === cur) ? cur : F[0]?.id);
  }
  function visible() { return F.filter(f => filter === "ALL" || f.severity === filter); }
  function drawList() {
    body.querySelectorAll(".filters button").forEach(b => b.classList.toggle("on", b.dataset.f === filter));
    $(".flist", body).innerHTML = visible().map(f => `<button class="fi s-${esc(f.severity)}${f.id === cur ? " on" : ""}" data-id="${esc(f.id)}">
      <span class="rail"></span><span><span class="t">${esc(f.category)}</span>
      <span class="m"><span class="pill">${esc(SEVCN[f.severity])}</span><span>${esc(f.capability)}</span><span class="num">${f.pages.length?"第 "+esc(f.pages.join("、"))+" 页":"页码待核"}</span><span class="review-status" data-rid="${esc(f.id)}">${notes.label(f.id)}</span></span></span></button>`).join("");
    body.querySelectorAll(".fi").forEach(b => b.onclick = () => select(b.dataset.id, true));
  }
  function select(id, user) {
    const f = F.find(x => x.id === id);
    if (!f) { $("#detail").innerHTML = '<div class="empty">请选择一条疑点。</div>'; return; }
    cur = id;
    body.querySelectorAll(".fi").forEach(b => b.classList.toggle("on", b.dataset.id === id));
    history.replaceState(null, "", "#" + id);
    $("#detail").innerHTML = detailHtml(f);
    notes.bind(f);
    $("#detail").querySelectorAll("figure[data-src]").forEach(fig => {fig.onclick = () => openImg(fig.dataset.src, fig.dataset.cap); fig.onkeydown=e=>{if(["Enter"," "].includes(e.key)){e.preventDefault();fig.click();}};});
    if (user && window.innerWidth <= 900) $("#detail").scrollIntoView({behavior: "smooth", block: "start"});
  }
  document.addEventListener("keydown", e => {
    if (!$("#detail") || e.target.closest("input,textarea,select") || lb.classList.contains("on")) return;
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const v = visible(); const i = v.findIndex(f => f.id === cur);
    const n = v[Math.max(0, Math.min(v.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)))];
    if (n) { e.preventDefault(); select(n.id); body.querySelector(`.fi[data-id="${CSS.escape(n.id)}"]`)?.scrollIntoView({block: "nearest"}); }
  });

  function markQuote(q, summary) {
    let h = esc(q);
    const nums = (String(summary).match(/\d+(?:\.\d+)?/g) || []).filter(x => x.length > 0).sort((a, b) => b.length - a.length);
    const done = new Set();
    for (const n of nums) {
      if (done.has(n)) continue; done.add(n);
      h = h.replace(new RegExp("(?<![\\d.])" + n.replace(".", "\\.") + "(?![\\d])"), "<mark>" + n + "</mark>");
    }
    return h;
  }
  function detailHtml(f) {
    const ev = f.evidence.map(p => `<div class="page">
      ${p.image ? `<figure role="button" tabindex="0" data-src="${esc(p.image)}" data-cap="${esc(R.title)} 第 ${p.page} 页"><img loading="lazy" src="${esc(p.image)}" alt="第 ${p.page} 页原文高亮截图"></figure>` : ""}
      <div class="pl"><b>第 ${esc(p.page)} 页</b><span>${p.items.length} 处原文${p.image ? " · 点图放大" : ""}</span></div>
      <div class="q">${p.items.map(it => `<div><div class="s">${esc(it.summary)}</div><div class="o">“${markQuote(it.quote, it.summary)}”</div><code>${esc(it.asset_id)}</code></div>`).join("")}</div></div>`).join("");
    const c = f.calc;
    let calc = "";
    if (c && c.text) calc = `<div class="calc"><div class="f">${esc(c.text)}</div></div>`;
    else if (c) {
      calc = `<div class="calc">${c.formula ? `<div class="f"><small>公式 · 由确定性工具 ${esc(c.tool)} 计算</small>${esc(c.formula)}</div>` : `<div class="f"><small>由确定性工具计算</small>${esc(c.tool)}</div>`}
        ${c.inputs.length ? `<div class="inp">${c.inputs.map(x => `<span>${esc(x.label)}<b class="num">${esc(x.value)}</b></span>`).join("")}</div>` : ""}
        ${c.scenarios.length ? `<div class="scen">${c.scenarios.map(s => `<div class="sc"><div class="h"><span>${esc(s.label || "核算")}</span>${statusPill(s.ok)}</div><dl>${s.fields.map(x => `<dt>${esc(x.label)}</dt><dd>${esc(x.value)}</dd>`).join("")}</dl></div>`).join("")}</div>` : ""}
        ${c.notes && c.notes.length ? `<div class="notes">${c.notes.map(esc).join("<br>")}</div>` : ""}</div>`;
    }
    return `<div class="dh s-${esc(f.severity)}"><span class="pill">${esc(SEVCN[f.severity])}</span><code>${esc(f.id)}</code><span>${esc(f.capability)}</span></div>
      <h2>${esc(f.category)}</h2>
      <p class="concl">${emph(f.conclusion)}</p>
      ${f.gate && f.evidence.length ? `<div class="gate">已校验引用位置，请对照原文确认参数口径和判断依据。</div>` : `<div class="gate unsure">引用信息不全，请人工核对原件。</div>`}
      ${notes.form(f)}
      <div class="sec"><h3>原文证据 · ${f.evidence.length} 页</h3><div class="ev">${ev}</div></div>
      ${calc ? `<div class="sec"><h3>计算过程</h3>${calc}</div>` : ""}
      ${f.standards.length ? `<div class="sec"><h3>法规与标准依据</h3><ul class="refs">${f.standards.map(s => `<li>${esc(s)}</li>`).join("")}</ul></div>` : ""}
      ${f.params.length ? `<div class="sec"><h3>参数出处</h3><ul class="refs p">${f.params.map(s => `<li>${esc(s)}</li>`).join("")}</ul></div>` : ""}
      <p class="disc">${esc(f.note || "系统输出为供专业人员复核的疑点，不是对报告的定性结论。")}</p>`;
  }

  function passedView() {
    if (!R.passed.length) { body.innerHTML = '<div class="empty">没有可展示的核对记录，请检查报告和参数是否完整。</div>'; return; }
    const lab = {values: "数值", efficiency: "去除效率", implied_days: "反推天数", reported_days: "报告天数", meaning: "含义", computed: "计算值", reported: "报告值", asset_id: "Asset_ID", deviation: "偏差", capture_efficiency: "捕集效率"};
    body.innerHTML = `<div class="passed">${R.passed.map(p => `<div class="pc">${statusPill(p.pass ?? p.passed)} <span class="pill na">${esc(p.module || "核对")}</span>
      <h4>${esc(p.check || p.name || "")}</h4><dl>${Object.entries(p).filter(([k]) => !["check", "pass", "module", "name"].includes(k)).map(([k, v]) => `<dt>${esc(lab[k] || k)}</dt><dd class="num">${esc(Array.isArray(v) ? v.join(" / ") : typeof v === "number" ? +v.toFixed(4) : v)}</dd>`).join("")}</dl></div>`).join("")}</div>`;
  }

  function routingView() {
    const r = R.routing; const core = r.core || [];
    const inCore = p => core.some(c => p >= c.page_start && p <= c.page_end);
    let cells = ""; for (let p = 1; p <= r.pages_total; p++) cells += `<i class="${inCore(p) ? "c" : ""}" title="第 ${p} 页"></i>`;
    body.innerHTML = `<div class="route"><h2>提取到文字的页面 ${esc(r.pages_parsed)} / ${esc(r.pages_total)} 页（${Math.round(100 * r.pages_parsed / r.pages_total)}%）</h2>
      <p class="concl">${core.length ? "蓝色标出已识别的重点章节所在页。" : "未识别到重点章节的明确页码范围。"}表格、图片和附录仍需人工核验。</p>
      <div class="pages">${cells}</div>
      <div class="scroll"><table class="rt"><thead><tr><th>章节</th><th>标题</th><th>页码</th></tr></thead><tbody>${core.map(c => `<tr><td class="num">${esc(c.num)}</td><td>${esc(c.title)}</td><td class="num">${esc(c.page_start)}–${esc(c.page_end)}</td></tr>`).join("")}</tbody></table></div></div>`;
  }

  function rootView() { renderRoot(body, R); }

  const h = location.hash.slice(1);
  if (h && F.some(f => f.id === h)) { cur = h; showTab("findings", true); }
  else if (tabs.some(([name])=>name===h)) showTab(h, true);
  else showTab("findings", true);
}

/* =================== 根因账图 =================== */
function renderRoot(body, R) {
  const D = R.rootcause.diagnosis, G = R.rootcause.graph;
  const causes = D.root_causes || [];
  const top = causes[0];
  const fixOf = {};
  causes.forEach(c => { if (c.fix) fixOf[c.component] = c.fix; });
  D.clusters.forEach(cl => (cl.diagnoses || []).forEach(d => (d.fixes || []).forEach(x => { if (x.component && !fixOf[x.component]) fixOf[x.component] = x; })));
  const pOf = {};
  D.clusters.forEach(cl => (cl.fault_probability || []).forEach(x => pOf[x.component] = x.p));
  const unit = u => u ? " " + esc(u) : "";
  const fixText = fx => {
    if (!fx) return "";
    if (fx.type === "整表") return `${esc(fx.desc)}：` + (fx.members || []).filter(x => x.changed).map(x => `${esc(x.label)} <s>${fmt(x.value)}</s> → <span class="to">${fmt(x.suggested_value)}</span>`).join("；");
    return `${esc(fx.label)}（第 ${esc((fx.pages || []).join("、"))} 页）<s>${fmt(fx.value)}${unit(fx.unit)}</s> → <span class="to">${fmt(fx.suggested_value)}${unit(fx.unit)}</span>`;
  };
  const leadFx = top && top.fix;
  const lead = leadFx && leadFx.type !== "整表"
    ? `候选首项为第 ${esc(leadFx.pages.join("、"))} 页的${esc(leadFx.label)} <em>${fmt(leadFx.value)}${unit(leadFx.unit)}</em>，候选值为 ${fmt(leadFx.suggested_value)}${unit(leadFx.unit)}`
    : top ? `候选首项为 ${esc(top.desc)}` : "未找到可排序的候选项";
  const bad = D.clusters.filter(c => !c.consistent);
  body.innerHTML = `<div class="rc-lead"><div><div class="crumb">按预设权重和核算关系排列候选项</div><h2>${lead}</h2></div>
    <div class="rc-stats num"><div><b>${esc(D.n_claims)}</b>处数值填报</div><div><b>${esc(D.n_constraints)}</b>条守恒关系</div><div><b>${bad.length}/${esc(D.n_clusters)}</b>组核算关系存在冲突</div><div><b>${esc(D.elapsed_ms)}</b>毫秒</div></div></div>
    <div class="rc"><div class="rk">${bad.map((cl, ci) => {
      const rows = (cl.fault_probability || []).filter(x => x.p >= 0.05).slice(0, 7);
      return `<div class="cl"><h4><span>${esc(cl.name)}</span><span class="pill bad">${(cl.symptoms || []).length} 处矛盾</span></h4>
        <div class="sy">${(cl.symptoms || []).map(s => esc(s.label)).join("；")}</div>
        ${rows.map(x => `<div class="row" data-comp="${esc(x.component)}"><div class="l">${fixOf[x.component] ? fixText(fixOf[x.component]) : esc(x.desc)}</div><div class="pp">#${rows.findIndex(y => y.p === x.p) + 1}</div><div class="pb"><i style="width:${x.p * 100}%"></i></div></div>`).join("")}
        ${cl.next_check ? `<div class="next" style="margin-top:10px">为区分候选解释，建议核实 <b>${esc(cl.next_check.label)}</b>（第 ${esc((cl.next_check.pages || []).join("、"))} 页，报告值 ${fmt(cl.next_check.value)}${unit(cl.next_check.unit)}）。模型预计可减少 ${(+cl.next_check.gain_bits).toFixed(2)} bit 的不确定性。</div>` : ""}</div>`;
    }).join("") || '<div class="cl">本次建图范围内未识别到冲突。</div>'}
    <p class="disc" style="margin-top:0">各组内的序号表示候选排名，条形长度反映相对权重。权重尚未经真实错例校准。箭头后为候选值，请先查原件。</p></div>
    <div class="gwrap" id="gwrap"><div class="gbar"><div class="gleg"><span><i style="background:var(--redbg);border-color:var(--red)"></i>可能出错的数</span><span><i style="border-style:dashed;border-color:var(--red)"></i>不成立的关系</span><span><i style="background:var(--greenbg);border-color:var(--green)"></i>成立的关系</span><span><i></i>报告中的数</span></div>
    <div class="gtools"><button data-z="1.25" title="放大">+</button><button data-z="0.8" title="缩小">−</button><button data-z="fit" title="看全部子账">⤢</button></div></div>
    <svg id="gsvg" role="img" aria-label="污染物账图"></svg><div class="ginfo" id="ginfo"></div></div></div>`;
  drawGraph($("#gwrap", body), G, D, pOf, fixOf);
  body.querySelectorAll(".row").forEach(r => r.onclick = () => {
    body.querySelectorAll(".row").forEach(x => x.classList.toggle("on", x === r));
    $("#gwrap", body).focusComp?.(r.dataset.comp);
  });
}

function textW(s, px) { let w = 0; for (const ch of String(s)) w += /[⺀-￿]/.test(ch) ? px : px * 0.56; return w; }

function drawGraph(box, G, D, pOf, fixOf) {
  const svg = $("svg", box), info = $("#ginfo", box);
  const NS = "http://www.w3.org/2000/svg";
  const symptom = new Set(), dupVar = new Set();
  D.clusters.forEach(cl => (cl.symptoms || []).forEach(s => { if (s.id.startsWith("dup:")) dupVar.add(s.id.slice(4)); else symptom.add(s.id); }));
  const claimsOf = {}; G.claims.forEach(c => (claimsOf[c.var] = claimsOf[c.var] || []).push(c));
  const nodes = [], idx = {};
  G.vars.forEach(v => {
    const cs = claimsOf[v.id] || [];
    let p = 0, sug = null;
    cs.forEach(c => { if ((pOf[c.id] || 0) > p) { p = pOf[c.id]; sug = fixOf[c.id] ? fixOf[c.id].suggested_value : null; } });
    const val = cs.map(c => typeof c.value === "number" ? +c.value.toFixed(4) : c.value).join(" / ") + (v.unit ? " " + v.unit : "");
    const l2 = val + (p >= 0.1 && sug !== null && sug !== undefined ? `  →${typeof sug === "number" ? +sug.toFixed(3) : sug}` : "");
    const w = Math.max(textW(v.label, 13), textW(l2, 12.5)) + 22;
    idx["v:" + v.id] = nodes.length;
    nodes.push({id: "v:" + v.id, kind: "v", v, cs, p, l1: v.label, l2, w, h: 44});
  });
  G.constraints.forEach(c => {
    const f = c.formula.length > 26 ? c.formula.slice(0, 25) + "…" : c.formula;
    idx["c:" + c.id] = nodes.length;
    nodes.push({id: "c:" + c.id, kind: "c", c, bad: symptom.has(c.id), l1: f, w: textW(f, 12) + 18, h: 22});
  });
  const edges = [];
  G.constraints.forEach(c => c.vars.forEach(v => { if (idx["v:" + v] !== undefined) edges.push([idx["c:" + c.id], idx["v:" + v]]); }));
  /* 连通分量 = 子账 */
  const par = nodes.map((_, i) => i), find = i => par[i] === i ? i : (par[i] = find(par[i]));
  edges.forEach(([a, b]) => par[find(a)] = find(b));
  const comps = {}; nodes.forEach((n, i) => (comps[find(i)] = comps[find(i)] || []).push(i));
  let groups = Object.values(comps).filter(g => g.length > 1);
  const nameOf = g => {
    const ids = new Set(g.map(i => nodes[i].id));
    const cl = D.clusters.find(c => (c.symptoms || []).some(s => ids.has("c:" + s.id) || ids.has("v:" + s.id.slice(4))));
    return cl ? {name: cl.name, bad: (cl.symptoms || []).length} : {name: "自洽的子账", bad: 0};
  };
  groups = groups.map(g => ({g, ...nameOf(g)})).sort((a, b) => b.bad - a.bad || b.g.length - a.g.length);
  /* 每个分量单独做力导向布局，然后消除重叠 */
  let seed = 7; const rnd = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  groups.forEach(gr => {
    const g = gr.g, set = new Set(g);
    const ed = edges.filter(([a, b]) => set.has(a) && set.has(b));
    const R0 = 60 + g.length * 14;
    g.forEach((i, k) => { const a = 2 * Math.PI * k / g.length; nodes[i].x = R0 * Math.cos(a) + rnd() * 10; nodes[i].y = R0 * Math.sin(a) * 0.7 + rnd() * 10; });
    for (let it = 0; it < 420; it++) {
      const t = 1 - it / 420, fx = {}, fy = {};
      g.forEach(i => { fx[i] = 0; fy[i] = 0; });
      for (let a = 0; a < g.length; a++) for (let b = a + 1; b < g.length; b++) {
        const i = g[a], j = g[b]; let dx = nodes[i].x - nodes[j].x, dy = nodes[i].y - nodes[j].y; const d2 = dx * dx + dy * dy + 0.01;
        const f = 17000 / d2; const d = Math.sqrt(d2); fx[i] += f * dx / d; fy[i] += f * dy / d; fx[j] -= f * dx / d; fy[j] -= f * dy / d;
      }
      ed.forEach(([i, j]) => { const dx = nodes[j].x - nodes[i].x, dy = nodes[j].y - nodes[i].y, d = Math.hypot(dx, dy) + 0.01; const f = (d - 150) * 0.05; fx[i] += f * dx / d; fy[i] += f * dy / d; fx[j] -= f * dx / d; fy[j] -= f * dy / d; });
      g.forEach(i => { fx[i] -= nodes[i].x * 0.012; fy[i] -= nodes[i].y * 0.02; const s = Math.min(18 * t + 1, Math.hypot(fx[i], fy[i])) / (Math.hypot(fx[i], fy[i]) + 1e-6); nodes[i].x += fx[i] * s; nodes[i].y += fy[i] * s; });
    }
    for (let it = 0; it < 200; it++) {
      let moved = false;
      for (let a = 0; a < g.length; a++) for (let b = a + 1; b < g.length; b++) {
        const n1 = nodes[g[a]], n2 = nodes[g[b]];
        const ox = (n1.w + n2.w) / 2 + 14 - Math.abs(n1.x - n2.x), oy = (n1.h + n2.h) / 2 + 12 - Math.abs(n1.y - n2.y);
        if (ox > 0 && oy > 0) { moved = true; if (ox < oy) { const s = (n1.x < n2.x ? -1 : 1) * ox / 2; n1.x += s; n2.x -= s; } else { const s = (n1.y < n2.y ? -1 : 1) * oy / 2; n1.y += s; n2.y -= s; } }
      }
      if (!moved) break;
    }
    let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
    g.forEach(i => { const n = nodes[i]; x0 = Math.min(x0, n.x - n.w / 2); x1 = Math.max(x1, n.x + n.w / 2); y0 = Math.min(y0, n.y - n.h / 2); y1 = Math.max(y1, n.y + n.h / 2); });
    gr.bb = {x0, y0, w: x1 - x0, h: y1 - y0};
  });
  /* 分量排成行 */
  const maxW = Math.max(1400, ...groups.map(g => g.bb.w));
  let cx = 0, cy = 0, rowH = 0;
  groups.forEach(gr => {
    if (cx > 0 && cx + gr.bb.w > maxW) { cx = 0; cy += rowH + 90; rowH = 0; }
    gr.ox = cx - gr.bb.x0; gr.oy = cy + 40 - gr.bb.y0; gr.tx = cx; gr.ty = cy;
    gr.g.forEach(i => { nodes[i].x += gr.ox; nodes[i].y += gr.oy; });
    cx += gr.bb.w + 90; rowH = Math.max(rowH, gr.bb.h + 40);
  });
  const W = maxW, H = cy + rowH;
  const clip = (n, tx, ty) => { const dx = tx - n.x, dy = ty - n.y; if (!dx && !dy) return [n.x, n.y]; const s = Math.min((n.w / 2 + 2) / Math.abs(dx || 1e-9), (n.h / 2 + 2) / Math.abs(dy || 1e-9)); return [n.x + dx * Math.min(1, s), n.y + dy * Math.min(1, s)]; };
  let out = `<g id="vp">`;
  groups.forEach(gr => { out += `<text x="${gr.tx}" y="${gr.ty + 14}" font-size="15" font-weight="700" fill="var(--ink)">${esc(gr.name)}</text><text x="${gr.tx}" y="${gr.ty + 32}" font-size="12" fill="${gr.bad ? "var(--red)" : "var(--ink3)"}">${gr.bad ? gr.bad + " 处矛盾" : "全部成立"}</text>`; });
  edges.forEach(([a, b]) => { const c = nodes[a], v = nodes[b]; const [x1, y1] = clip(c, v.x, v.y), [x2, y2] = clip(v, c.x, c.y); out += `<line data-e="${a},${b}" x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="${c.bad ? "var(--red)" : "var(--line2)"}" stroke-width="${c.bad ? 1.6 : 1.2}" ${c.bad ? 'stroke-dasharray="5 3"' : ""}/>`; });
  nodes.forEach((n, i) => {
    if (n.x === undefined) return;
    const x = n.x - n.w / 2, y = n.y - n.h / 2;
    if (n.kind === "c") {
      out += `<g class="nd" data-i="${i}" style="cursor:pointer"><rect x="${x}" y="${y}" width="${n.w}" height="${n.h}" rx="11" fill="${n.bad ? "var(--redbg)" : "var(--greenbg)"}" stroke="${n.bad ? "var(--red)" : "var(--green)"}" stroke-width="1.2" ${n.bad ? 'stroke-dasharray="4 2"' : ""}/><text x="${n.x}" y="${n.y + 4}" text-anchor="middle" font-size="12" fill="${n.bad ? "var(--red)" : "var(--green)"}">${esc(n.l1)}</text></g>`;
    } else {
      const hot = n.p >= 0.3, warm = n.p >= 0.1 && !hot, dup = dupVar.has(n.v.id);
      const stroke = hot ? "var(--red)" : warm ? "var(--amber)" : dup ? "var(--red)" : "var(--line2)";
      const fill = hot ? "var(--redbg)" : warm ? "var(--amberbg)" : "var(--bg)";
      out += `<g class="nd" data-i="${i}" style="cursor:pointer"><rect x="${x}" y="${y}" width="${n.w}" height="${n.h}" rx="7" fill="${fill}" stroke="${stroke}" stroke-width="${hot ? 2 : 1.2}" ${dup && !hot ? 'stroke-dasharray="4 2"' : ""}/>
        <text x="${n.x}" y="${n.y - 4}" text-anchor="middle" font-size="13" font-weight="600" fill="var(--ink)">${esc(n.l1)}</text>
        <text x="${n.x}" y="${n.y + 13}" text-anchor="middle" font-size="12.5" fill="${hot ? "var(--red)" : "var(--ink2)"}">${esc(n.l2)}</text></g>`;
    }
  });
  svg.innerHTML = out + "</g>";
  const vp = $("#vp", svg);
  let T = {k: 1, x: 0, y: 0};
  const apply = () => vp.setAttribute("transform", `translate(${T.x},${T.y}) scale(${T.k})`);
  const fitTo = (x0, y0, w, h, kmin) => { const bw = box.clientWidth, bh = box.clientHeight; if (!bw || !bh) return; const k = Math.max(kmin, Math.min((bw - 40) / w, (bh - 80) / h, 1.3)); T = {k, x: (bw - w * k) / 2 - x0 * k, y: 52 + Math.max(0, (bh - 60 - h * k) / 2) - y0 * k}; apply(); };
  const fit = () => fitTo(0, 0, W, H, 0.2);
  const g0 = groups[0];
  const fitFirst = () => g0 ? fitTo(g0.tx, g0.ty, Math.max(g0.bb.w, 200), g0.bb.h + 40, Math.min(0.75, (box.clientWidth - 40) / g0.bb.w)) : fit();
  const topComp = (D.root_causes || [])[0]?.component;
  const centerOn = (i, k) => { const n = nodes[i]; T.k = k; T.x = box.clientWidth / 2 - n.x * k; T.y = (box.clientHeight + 40) / 2 - n.y * k; apply(); };
  const initView = () => { const cid = topComp && Object.keys(idx).find(k => k.startsWith("v:") && nodes[idx[k]].cs.some(c => c.id === topComp)); if (cid && box.clientWidth > 520) centerOn(idx[cid], 0.95); else fitFirst(); };
  initView();
  let lastW = box.clientWidth;
  new ResizeObserver(() => { if (Math.abs(box.clientWidth - lastW) > 4) { lastW = box.clientWidth; initView(); } }).observe(box);
  const zoomAt = (f, px, py) => { const k = Math.max(0.2, Math.min(4, T.k * f)); T.x = px - (px - T.x) * k / T.k; T.y = py - (py - T.y) * k / T.k; T.k = k; apply(); };
  box.querySelectorAll(".gtools button").forEach(b => b.onclick = () => b.dataset.z === "fit" ? fit() : zoomAt(+b.dataset.z, box.clientWidth / 2, box.clientHeight / 2));
  svg.addEventListener("wheel", e => { e.preventDefault(); const r = svg.getBoundingClientRect(); zoomAt(e.deltaY < 0 ? 1.12 : 0.89, e.clientX - r.left, e.clientY - r.top); }, {passive: false});
  let drag = null;
  svg.addEventListener("pointerdown", e => { drag = {x: e.clientX, y: e.clientY, tx: T.x, ty: T.y, moved: false}; svg.setPointerCapture(e.pointerId); svg.classList.add("drag"); });
  svg.addEventListener("pointermove", e => { if (!drag) return; const dx = e.clientX - drag.x, dy = e.clientY - drag.y; if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true; T.x = drag.tx + dx; T.y = drag.ty + dy; apply(); });
  svg.addEventListener("pointerup", e => {
    svg.classList.remove("drag");
    const d = drag; drag = null;
    if (d && !d.moved) { const g = document.elementsFromPoint(e.clientX, e.clientY).map(el => el.closest?.(".nd")).find(Boolean); if (g) show(+g.dataset.i); else info.classList.remove("on"); }
  });
  function highlight(i) {
    const nb = new Set([i]); edges.forEach(([a, b]) => { if (a === i) nb.add(b); if (b === i) nb.add(a); });
    svg.querySelectorAll(".nd").forEach(g => g.style.opacity = i === null || nb.has(+g.dataset.i) ? 1 : 0.25);
    svg.querySelectorAll("line").forEach(l => { const [a, b] = l.dataset.e.split(",").map(Number); l.style.opacity = i === null || a === i || b === i ? 1 : 0.15; });
  }
  function show(i) {
    const n = nodes[i]; highlight(i);
    if (n.kind === "c") info.innerHTML = `<h5>${esc(n.c.label)}</h5><div class="v"><span>公式</span><span>${esc(n.c.formula)}</span></div><div class="v"><span>状态</span><span>${n.bad ? "不成立" : "成立"}${n.c.soft ? "（经验关系，软约束）" : ""}</span></div><div class="v"><span>出处</span><span>${esc(n.c.source)}</span></div>`;
    else info.innerHTML = `<h5>${esc(n.v.label)}</h5>${n.cs.map(c => `<div class="v"><span>${fmt(c.value)} ${esc(n.v.unit)}　第 ${esc(c.pages.join("、"))} 页</span><span>${pOf[c.id] ? "候选权重 " + fmt(pOf[c.id]) : ""}</span></div><div style="font:11px var(--mono);color:var(--ink3);overflow-wrap:anywhere">${esc(c.asset_ids.slice(0, 4).join("  "))}</div>`).join("")}`;
    info.classList.add("on");
  }
  box.focusComp = comp => {
    const cid = Object.keys(idx).find(k => k.startsWith("v:") && nodes[idx[k]].cs.some(c => c.id === comp));
    if (!cid) { highlight(null); info.classList.remove("on"); return; }
    const i = idx[cid]; centerOn(i, Math.max(T.k, 0.95)); show(i);
  };
}

/* =================== 总览 =================== */
function renderHome(H){
  const P=H.projects;
  const total=P.reduce((a,p)=>a+p.n_findings,0);
  const unfinished=p=>["no_text","insufficient"].includes(p.coverage?.status);
  const cmd="python -m examples.demo";
  const copy=v=>`<div class="copy"><code>${esc(v)}</code><button type="button" data-copy="${esc(v)}">复制</button></div>`;
  const card=p=>`<a class="pj" href="${esc(reportUrl(p.code))}">
    <div class="k"><span>${esc(p.kind)} · ${esc(p.code)}</span><span>${esc(p.pages)} 页 · ${esc(p.seconds)} 秒</span></div>
    <h4>${esc(p.title)}</h4>
    ${p.n_findings?`<div class="n"><strong class="num">${p.n_findings}</strong> 条疑点</div>${tallyBar(p.tally,p.n_findings)}${legend(p.tally)}`
      :`<div class="n"><span class="pill wait">${unfinished(p)?"资料不足":"未检出疑点"}</span> 需人工确认范围</div>`}
    ${p.cross_status?`<div class="cross-tag">跨文件核对 · ${esc(comparisonStatus[p.cross_status]||"待复核")}</div>`:""}
    <div class="rh">${p.top?`优先核对　<b>${esc(p.top.category)}</b>`:esc(p.coverage?.message || "请打开报告，确认核查范围和资料完整性。")}</div>
    </a>`;
  $("#app").innerHTML=`<section class="hero"><div class="wrap"><div>
    <div class="kicker">工业涂装 · 编制质量控制</div><h1>环评报告送审前复核</h1>
    <p class="lede">对照原文、参数表和核算过程，检查污染物削减量、活性炭用量及固废数据是否一致。</p></div>
    ${P.length?`<div class="kpis num"><div><b>${P.length}</b>份报告</div><div><b>${total}</b>条疑点</div><div><b>${P.filter(unfinished).length}</b>份资料不足</div></div>`
      :`<div class="start"><h3>${L.upload?"从一份报告开始":"没有可浏览的结果"}</h3>
      ${L.upload?`<p>优先选择含文字层的 PDF，便于逐页对照核查。</p><a class="btn pri" href="${esc(L.upload)}">选择待核查报告 →</a>`:
      `<p>请先在本地执行核查，再重新导出快照。</p>`}</div>`}</div></section>
    <section class="lane"><div class="wrap">${P.length?`<div class="section-title"><h3>核查记录</h3>
    <input type="search" class="search" aria-label="按报告名或项目编码检索" placeholder="搜索报告名或项目编码"></div>
    <p class="hint">按生成时间从新到旧排列。选择报告后可填写处理意见，导出复核记录。</p>
    <div class="projs"></div>`:`<div class="box trial"><div><h4>试用合成样例</h4><p>在仓库根目录运行命令，生成带有已知疑点的测试报告。运行后刷新本地工作台即可查看。</p></div>${copy(cmd)}</div>`}</div></section>
    <section class="lane compact"><div class="wrap two"><div class="box"><h4>Nexent 智能体接入</h4>
      ${H.sse?`<p>将以下地址添加到 Nexent 的 MCP 管理。容器内访问宿主机时，请按部署环境调整地址。</p>${copy(H.sse)}`:
      `<p>启动本地服务后，在 Nexent 注册 MCP 服务并导入对应技能。配置方法见项目说明。</p>`}</div>
    <div class="box"><h4>从复核通报中提炼检查规则</h4><p>先查看候选规则的适用条件、正反例和一致性记录。证据不足时，补充材料后再验证。</p>
      <a href="${esc(L.evolve)}">查看规则验证 →</a></div></div></section>`;
  if(P.length){
    const render=q=>{
      const rows=P.filter(p=>[p.code,p.file,p.title].join(" ").toLowerCase().includes(q.trim().toLowerCase()));
      $(".projs").innerHTML=rows.map(card).join("")||`<div class="empty">没有匹配的报告，请尝试其他关键词。</div>`;
    };
    $(".search").oninput=e=>render(e.target.value);
    render("");
  }
}

function renderEvolve(E){
  const list=E.evolutions;
  const intro=`<section class="head rule-head"><div class="wrap"><div>
    <div class="crumb"><a href="${esc(L.home)}">报告</a> / 规则验证</div><h1>通报与候选规则</h1>
    <div class="sub">对照原始通报，检查规则能否在适用项目上复现疑点，并核实反例是否充分。</div></div>
    ${L.approve?`<a class="btn" href="${esc(L.approve)}">审批与回扫记录 →</a>`:""}</div></section>`;
  const st=s=>{
    const v={VIOLATION:["bad","触发疑点"],NOT_APPLICABLE:["na","不适用"],PASS:["ok","未触发"],UNKNOWN:["wait","信息不足"]}[s]||["na","无记录"];
    return `<span class="pill ${v[0]}">${v[1]}</span>`;
  };
  if(!list.length){
    $("#app").innerHTML=intro+`<div class="wrap"><div class="blank"><h2>暂无规则验证记录</h2>
    <p>在 Nexent 提供复核通报、对应的完整报告和适用反例，调用 <code>propose_rules_from_notice</code> 生成候选规则。仅有公示摘要时，先补齐原报告。</p></div></div>`;
    return;
  }
  $("#app").innerHTML=intro+list.map(ev=>{
    const p=E.proposals[ev.id], scan=p?.last_scan;
    const consistency=ev.consistency.map(c=>`<p>${esc(c.report)}　<span class="pill ${c.consistent===true?"ok":c.consistent===false?"bad":"na"}">${c.consistent===true?"一致":c.consistent===false?"不一致":"缺少可对比的判断"}</span></p>`).join("");
    return `<section class="wrap ev-wrap"><div>
      <div class="notice"><div class="src">${esc(ev.id)} · ${esc(ev.notice.title)} ${esc(ev.notice.date)} ${ev.notice.item?`第 ${esc(ev.notice.item)} 条`:""} · ${esc(ev.notice.project)}</div>
      <blockquote>${esc(ev.notice.quote || "未记录通报原文")}</blockquote></div>
      ${ev.rules.map(r=>`<div class="rule"><div class="rh"><div>
        <code>${esc(r.id)} · ${esc(({template:"模板",llm:"大模型"})[r.generator]||r.generator||"未记录来源")}</code>
        <h4>${esc(r.statement)}</h4><p>${esc(r.chain)}</p></div>
        <span class="pill ${r.verdict==="可提交审批"?"ok":"wait"}">${esc(r.verdict||"待验证")}</span></div>
        <div class="checks"><div><h5>被通报项目</h5>${esc(r.positive.report)} ${st(r.positive.status)}
          <p>${esc(r.positive.reason)}</p>${r.positive.hits.map(h=>`<p>第 ${esc(h.page)} 页　${esc(h.context||h.keyword)}</p>`).join("")}</div>
          <div><h5>对照样本</h5>${r.negatives.map(n=>`<p>${esc(n.report)} ${st(n.status)}</p>`).join("")||"未提供反例"}
          <p>${r.trigger_rate==null?"暂无可计算的触发率":`可判定 ${esc(r.n_decidable??r.negatives.filter(n=>["PASS","VIOLATION"].includes(n.status)).length)} 份，触发率 ${Math.round(r.trigger_rate*100)}%`}</p></div>
          <div><h5>判定依据</h5><p>${esc(r.verdict_why||"待补充")}</p></div></div></div>`).join("")||`<p>未生成候选规则。</p>`}
      ${ev.extra.map(x=>`<p>${esc(x.category)}　${esc(x.conclusion)}（第 ${esc(x.page)} 页）</p>`).join("")}
      </div><aside class="side"><div class="box"><h4>处理状态</h4><p>${esc(p?.status_cn||"未附审批记录")}</p>
      ${scan?`<p>最近回扫 ${esc(scan.at)}，命中 ${scan.count} 处。</p>`:`<p>暂无关联的回扫记录。</p>`}
      ${L.approve && p?`<a href="${esc(L.approve)}">查看提案及审批记录 →</a>`:""}</div>
      <div class="box"><h4>判断一致性</h4>${consistency||`<p>没有可对比的判断。</p>`}
      <p>不适用和资料不足均不计入可判定反例。对照样本的触发率仅描述本次验证，不能推算实际误报率。</p></div></aside>
      </section>`;
  }).join("");
}

function renderUpload(U) {
  $("#app").innerHTML=`<div class="wrap up"><div class="crumb"><a href="${esc(L.home)}">报告</a> / 上传</div><h1>上传待核查报告</h1>
    ${EA.static ? "" : `<p><a class="btn" href="/intake">多份报告一起核查 · 环评与验收对照 →</a></p>`}
    <p class="lede">每次提交一份完整环评报告，可另附同项目的设备清单。优先使用含文字层的 PDF，扫描件请先识别文字。</p>
    <form id="upf"><label class="drop" id="drop">
      <input type="file" id="file" name="file" aria-label="选择报告文件" accept="${esc(U.allowed.join(","))}" required>
      <b id="fname">拖入文件，或点击选择</b><span id="size">PDF、Word、RTF、TXT 或 HTML · 最大 60 MB</span></label>
      <div class="fld"><label for="code">项目编码</label><input type="text" id="code" name="code" maxlength="32" placeholder="选择报告后自动生成，可自行修改" required pattern="[A-Za-z0-9_\\-]{1,32}">
        <small>1 至 32 位英文字母、数字、下划线或短横线。不同修订稿请使用不同编码。</small></div>
      <div class="attachment"><h3>关联设备清单 <small>可选</small></h3>
      <p>两份资料须有相同的项目名称和设备或排口编号，例如 DA001。请核对资料版本与设施范围。文件合计不超过 60 MB。</p>
      <div><input type="file" name="attachment" id="attachment" aria-label="选择设备清单" accept="${esc(U.allowed.join(","))}">
      <button class="btn" type="button" id="removeAttachment" hidden>移除附件</button></div>
      <label id="facilityLabel" hidden>排口或设施编号<input id="facility" name="facility" maxlength="9" placeholder="如 DA001"></label></div>
      <div class="policy"><strong>资料处理说明</strong><p>报告原件和核查结果保留在运行服务的电脑上。请在受信任的环境中使用，仅提交获准处理的资料。默认使用本地规则。</p>
      ${U.llm?`<label><input type="checkbox" name="use_llm" value="yes"> 同意将相关报告片段发给已配置的大模型服务，辅助提取参数</label>`:""}</div>
      <div class="submit"><button class="btn pri" type="submit" id="go" disabled>开始核查 →</button>
      <span role="alert" id="err"></span></div></form>
    <div class="prog" id="prog"><b id="pst" role="status">正在核查…</b>
      <div class="sub"><span>报告较长时需要一些时间，请保持页面打开。</span><span class="num" id="pt"></span></div></div></div>`;
  const file=$("#file"), code=$("#code"), go=$("#go"), drop=$("#drop"), form=$("#upf"),err=$("#err");
  const extra=$("#attachment"), facility=$("#facility");
  const lock=on=>{for(const el of form.elements)el.disabled=on;};
  const pick=()=>{
    const f=file.files[0],attachment=extra.files[0];
    $("#removeAttachment").hidden=$("#facilityLabel").hidden=!attachment;
    facility.required=!!attachment;
    go.disabled=true;
    if(!f)return;
    $("#fname").textContent=f.name;
    $("#size").textContent=`${(f.size/1048576).toFixed(2)} MB`;
    if(file.files.length!==1)err.textContent="请只选择一份报告。";
    else if(!U.allowed.includes(f.name.slice(f.name.lastIndexOf(".")).toLowerCase()))err.textContent="不支持该格式，请重新选择。";
    else if(attachment && (!attachment.size || !U.allowed.includes(attachment.name.slice(attachment.name.lastIndexOf(".")).toLowerCase())))err.textContent="设备清单为空或格式不支持。";
    else if(attachment && f.size+attachment.size>U.maxBytes)err.textContent="报告和附件合计不得超过 60 MB。";
    else if(attachment && !/^(?:DA|TA|AC|FA)[_-]?\d{1,6}$/i.test(facility.value.trim()))err.textContent="请输入两份资料中共同出现的排口或设施编号。";
    else if(!f.size||f.size>U.maxBytes)err.textContent=f.size?"单份报告不能超过 60 MB。":"文件为空，请重新选择。";
    else {
      if(!code.value && document.activeElement !== code)code.value="R"+Date.now().toString(36).toUpperCase();
      err.textContent=code.checkValidity()?"":"请检查项目编码。";
      go.disabled=!!err.textContent;
    }
  };
  file.onchange=extra.onchange=facility.oninput=code.oninput=pick;
  $("#removeAttachment").onclick=()=>{extra.value=facility.value="";pick();};
  for(const e of ["dragenter","dragover","dragleave","drop"])drop.addEventListener(e,ev=>{
    ev.preventDefault();
    drop.classList.toggle("over",e==="dragenter"||e==="dragover");
    if(!file.disabled&&e==="drop"&&ev.dataTransfer.files.length){file.files=ev.dataTransfer.files;pick();}
  });
  form.onsubmit=async e=>{
    e.preventDefault();
    if(go.disabled)return;
    const fd=new FormData(form);
    fd.append("token",U.token);
    if(!extra.files.length){fd.delete("attachment");fd.delete("facility");}
    lock(true);err.textContent="";$("#prog").classList.add("on");
    $("#pst").textContent="正在提交报告…";$("#pt").textContent="";
    try{
      const r=await (await fetch(L.uploadApi,{method:"POST",body:fd})).json();
      if(r.error)throw Error(r.error);
      $("#pst").textContent="正在核查 "+r.file;
      for(;;){
        await new Promise(resolve=>setTimeout(resolve,900));
        const j=await (await fetch(L.jobApi.replace("{id}",r.job),{cache:"no-store"})).json();
        if(j.state==="done"){location.href=reportUrl(j.code);return;}
        if(j.state!=="running")throw Error(j.error||"任务状态未知，请返回报告列表查看。");
        $("#pt").textContent=`已用 ${Math.round(j.elapsed)} 秒`;
      }
    }catch(x){
      $("#prog").classList.remove("on");
      err.textContent=x instanceof TypeError||x instanceof SyntaxError?"连接中断，请先返回报告列表确认本次核查是否完成。":x.message;
      lock(false);
    }
  };
}

const pages = {report: renderReport, home: renderHome, evolve: renderEvolve, upload: renderUpload};
try { pages[EA.page]?.(EA.data); }
catch (e) { $("#app").innerHTML = `<div class="wrap empty">页面渲染出错：${esc(e.message)}</div>`; console.error(e); }
}
