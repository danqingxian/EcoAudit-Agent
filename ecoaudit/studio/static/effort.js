(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const stage = $("stage");
  const store = "ecoaudit.effort.1";
  const esc = v => String(v).replace(/[&<>"']/g, x => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[x]));
  const arm = key => key === "manual" ? "手工建图" : "辅助建图";
  const topic = key => key === "ASPEC" ? "伟强 · 原辅料组分" : "大华 · 废气治理";
  const row = n => "行 " + String(n).padStart(2,"0");
  let token = sessionStorage.getItem(store);
  let state = null, edges = [], clicks = 0, since = 0, busy = false;
  let queue = Promise.resolve(), broken = false;

  function error(message = "") {
    $("error").hidden = !message;
    $("error").textContent = message;
    if (message) $("error").scrollIntoView({block:"center"});
  }
  async function api(op, args = {}) {
    const res = await fetch("/api/benchmark/effort", {
      method:"POST", cache:"no-store", headers:{"Content-Type":"application/json","X-EcoAudit-Request":"effort"},
      body:JSON.stringify({op, ...(op === "join" ? {} : {token}), ...args})
    });
    const data = await res.json();
    if (!res.ok) {
      const err = new Error(data.error || "服务不可用，请核对本地工作台。");
      err.status = res.status;
      throw err;
    }
    return data;
  }
  async function run(handler) {
    if (busy) return;
    busy = true;
    error();
    stage.inert = true;
    try { await handler(); }
    catch (e) { error(e.message); }
    finally { stage.inert = false; busy = false; }
  }
  function welcome() {
    state = null;
    $("meter").hidden = true;
    $("progress").replaceChildren();
    stage.innerHTML = `
      <div class="introgrid">
        <section class="panel inkbox">
          <div class="spaced">
            <h2>同一份证据，两种建图方式</h2>
            <p>用两段真实报告，比较手工录入和候选审核的耗时与点击次数。</p>
            <p>预计 5–10 分钟　·　共 4 轮</p>
          </div>
          <div class="spaced">
            <label class="agree"><input type="checkbox" id="consent">我同意在本机匿名记录本次建图结果、计时和点击。四轮都由我本人完成。</label>
            <button class="btn pri" id="join" disabled>准备实验 →</button>
          </div>
        </section>
        <section class="panel"><ol class="outline">
          <li><b>01</b><div><h3>核对原表</h3><p>从伟强验收和大华环评中各选一张表。两组都要确认关系的起点、终点和证据行。</p></div></li>
          <li><b>02</b><div><h3>按分配顺序操作</h3><p>手工组逐条录入。辅助组审核 PhyReg-Onto 的真实候选，可取消或补录。请勿提前查答案。</p></div></li>
          <li><b>03</b><div><h3>按相同质量比较</h3><p>从打开材料到复核提交，包含候选生成和纠错。两组都与标准答案一致的任务才参与统计。</p></div></li>
        </ol></section>
      </div>`;
    $("consent").onchange = () => $("join").disabled = !$("consent").checked;
    $("join").onclick = () => run(async () => {
      $("join").textContent = "核对原件中…";
      try {
        const data = await api("join", {consent:$("consent").checked});
        token = data.token;
        sessionStorage.setItem(store, token);
        render(data);
      } finally { if ($("join")) $("join").textContent = "准备实验 →"; }
    });
  }
  function render(data) {
    state = data;
    $("meter").hidden = !data.material;
    $("progress").innerHTML = '<ol class="steps">' + data.order.map(([code, mode], i) =>
      `<li class="${i < data.done ? "past" : i === data.done ? "current" : ""}">${i < data.done ? "✓" : i+1}　${topic(code).split(" ")[0]} · ${arm(mode)}</li>`
    ).join("") + '</ol>';
    if (data.report) return finish(data.report);
    const [code, mode] = data.order[data.done];
    if (!data.material) {
      stage.innerHTML = `<section class="panel spaced"><div class="badge">第 ${data.done+1} / 4 轮　${arm(mode)}</div>
        <h2>${topic(code)}</h2>
        <p>${mode === "manual" ? "从空白关系表开始，逐条选择起点、终点和证据行。" : "对照原件勾选本题需要的候选。遇到遗漏可手工补录。"}</p>
        <p class="minor">现在可以休息。打开材料后连续计时，切出标签页不会暂停。请在同一标签页完成。</p>
        <button class="btn pri" id="begin">打开材料并计时 →</button></section>`;
      $("begin").onclick = () => run(async () => {
        $("begin").textContent = "正在读取原件…";
        try { render(await api("begin", {round:data.done})); }
        finally { if ($("begin")) $("begin").textContent = "打开材料并计时 →"; }
      });
      window.scrollTo(0,0);
      return;
    }
    const m = data.material;
    const key = store + "." + data.reviewer + "." + data.done;
    since = performance.now() - data.elapsed_ms;
    clicks = data.sequence;
    edges = JSON.parse(sessionStorage.getItem(key) || "[]");
    broken = false;
    queue = Promise.resolve();
    tick();
    const select = (id, label, items) => `<select id="${id}" aria-label="${esc(label)}">
      <option value="">${esc(label)}</option>${items.map(([v,n]) => `<option value="${esc(v)}">${esc(n)}</option>`).join("")}</select>`;
    stage.innerHTML = `<div class="workgrid">
      <section class="panel spaced source">
        <h2>${esc(m.title)}</h2><p class="minor">${esc(m.location)}</p>
        <h3>${esc(m.question)}</h3><p class="minor">${esc(m.note)}</p>
        ${m.rows.map(r => `<div class="excerpt"><span class="rownum">${row(r.n)}</span><code>${esc(r.id)}</code><p>${esc(r.text)}</p></div>`).join("")}
      </section>
      <section class="panel spaced">
        <div class="exp-bar"><h2>${arm(mode)}</h2><span class="badge" id="num"></span></div>
        ${m.candidates ? `<p class="minor">候选可能包含题外项。勾选要保留的关系，逐条检查证据行。</p><div class="choices" id="choices"></div>` : ""}
        <h3>${m.candidates ? "补录遗漏的关系" : "按原表逐条录入"}</h3>
        <div class="entry">
          ${select("source",m.labels[0],m.left.map(v=>[v,v]))}
          ${select("target",m.labels[1],m.right.map(v=>[v,v]))}
          ${select("evidence","证据行",m.rows.map(r=>[r.n,row(r.n)]))}
          <button class="btn" id="add">添加</button>
        </div>
        <div class="choices" id="chosen"></div>
        <p class="exp-notice" id="warning" role="status" hidden></p>
        <div class="exp-review buttonrow">
          <button class="btn pri" id="submit">核对并提交本轮</button>
          <button class="linkbtn" id="skip" hidden>保留不匹配结果并结束本轮</button>
        </div>
        <p class="minor">只统计任务区鼠标或触屏的实际按下次数。键盘输入不计入点击。</p>
      </section></div>`;
    const id = edge => JSON.stringify(edge);
    const has = edge => edges.some(e => id(e) === id(edge));
    const edgeText = e => `<span>${esc(e[0])} → ${esc(e[1])}</span><span>${row(e[2])}</span>`;
    function redraw() {
      sessionStorage.setItem(key,JSON.stringify(edges));
      $("num").textContent = "已录入 " + edges.length + " 条";
      $("submit").disabled = !edges.length;
      $("skip").disabled = !edges.length;
      if (m.candidates) {
        for (const el of $("choices").querySelectorAll("input"))
          el.checked = has(m.candidates[Number(el.value)]);
      }
      const all = edges.map((e,i) => ({e,i})).filter(o =>
        !m.candidates || !m.candidates.some(c => id(c) === id(o.e)));
      $("chosen").innerHTML = all.map(({e,i}) =>
        `<div class="edge">${edgeText(e)}<button class="linkbtn" data-i="${i}">移除</button></div>`).join("");
      $("chosen").hidden = !all.length;
    }
    function warn(text) {
      $("warning").textContent = text;
      $("warning").hidden = !text;
    }
    if (m.candidates) {
      $("choices").innerHTML = m.candidates.map((e,i) =>
        `<label class="edge"><input type="checkbox" value="${i}">${edgeText(e)}</label>`).join("");
      $("choices").onchange = e => {
        const edge = m.candidates[Number(e.target.value)];
        if (e.target.checked) edges.push(edge);
        else edges = edges.filter(r => id(r) !== id(edge));
        redraw();
      };
    }
    $("chosen").onclick = e => {
      if (e.target.dataset.i == null) return;
      edges.splice(Number(e.target.dataset.i),1);
      redraw();
    };
    $("add").onclick = () => {
      const edge = [$("source").value,$("target").value,Number($("evidence").value)];
      if (!edge.every(Boolean)) return warn("请选择起点、终点和证据行。");
      if (has(edge)) return warn("这条关系已录入。");
      edges.push(edge);
      $("target").value = "";
      warn("");
      redraw();
    };
    function send(finish_unmatched) {
      run(async () => {
        await queue;
        if (broken) throw new Error("点击记录未同步，请刷新当前标签页再继续。");
        const next = await api("submit", {round:data.done,sequence:clicks,edges,finish_unmatched});
        if (next.mismatch) {
          $("skip").hidden = false;
          warn("与原件核定结果不一致。请查漏项、题外项和证据行，纠错时间继续计入。也可保留本轮结果，该任务将不计入节省率。");
          return;
        }
        sessionStorage.removeItem(key);
        render(next);
      });
    }
    $("submit").onclick = () => send(false);
    $("skip").onclick = () => send(true);
    $("skip").hidden = !data.attempt;
    redraw();
    window.scrollTo(0,0);
  }
  function finish(report) {
    const c = report.comparison;
    const change = metric => {
      const f = c.savings_fraction?.[metric];
      if (f == null) return "无法计算";
      return (f < 0 ? "增加 " : "减少 ") + (100*Math.abs(f)).toFixed(1) + "%";
    };
    stage.innerHTML = `<section class="panel spaced">
      <div class="exp-bar"><h2>四轮已完成</h2><button class="btn pri" id="download">下载对照结果 JSON</button></div>
      <p>有效配对 ${c.pairs} / 2，结果不一致 ${c.outcome_mismatches} 组。只比较两种操作均核验正确的任务。</p>
      <div class="changes"><div>辅助组总耗时<strong>${change("elapsed_ms")}</strong></div>
        <div>辅助组点击次数<strong>${change("clicks")}</strong></div></div>
      <div class="exp-records"><table><thead><tr><th>轮次</th><th>任务</th><th>模式</th><th>耗时</th><th>点击</th><th>提交次数</th><th>核验</th></tr></thead>
        <tbody>${report.trials.map((t,i) => `<tr><td>${i+1}</td><td>${topic(t.task)}</td><td>${arm(t.arm)}</td>
          <td>${(t.elapsed_ms/1000).toFixed(3)} 秒</td><td>${t.clicks}</td><td>${t.attempts}</td><td>${t.correct ? "通过" : "不匹配"}</td></tr>`).join("")}</tbody>
      </table></div>
      <p class="minor">结果限于本人和这两个任务。小样本、熟悉效应和输入习惯都可能影响结果。纯键盘操作下手工组点击数为零时，不计算点击节省率。</p>
      <button id="newStudy" class="btn">下一位评测员</button></section>`;
    $("download").onclick = () => {
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([JSON.stringify(report,null,2)], {type:"application/json"}));
      a.download = "effort-" + report.reviewer + ".json";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href),1000);
    };
    $("newStudy").onclick = reset;
    window.scrollTo(0,0);
  }
  function reset() {
    token = null;
    sessionStorage.removeItem(store);
    welcome();
  }
  function tick() {
    if (!state?.material) return;
    const seconds = Math.max(0, Math.floor((performance.now()-since)/1000));
    $("clock").textContent = [Math.floor(seconds/60),seconds%60].map(x => String(x).padStart(2,"0")).join(":");
    $("count").textContent = clicks + " 次点击";
  }
  setInterval(tick,250);
  stage.addEventListener("pointerdown", e => {
    if (!state?.material || busy || !e.isTrusted || !e.isPrimary || e.button !== 0 || broken) return;
    const sequence = ++clicks, round = state.done;
    tick();
    queue = queue.then(() => api("click", {sequence,round})).catch(() => {
      broken = true;
      error("点击同步失败，请刷新当前标签页。");
    });
  },true);
  window.addEventListener("beforeunload", e => {
    if (state?.material) { e.preventDefault(); e.returnValue = ""; }
  });
  if (token) run(async () => {
    try { render(await api("view")); }
    catch (e) {
      if (e.status === 403) { reset(); error(e.message); }
      else error("会话暂时无法读取。请检查本机服务，并在当前标签页刷新重试。");
    }
  });
  else welcome();
})();
