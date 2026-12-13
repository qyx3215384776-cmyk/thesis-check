/* 投资逻辑核对工作台 · 前端（无构建步骤，原生 JS） */
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const VERDICTS = ["符合预期", "不及预期", "显著不及预期", "暂无法验证"];
const STATUS = { pass: "满足", fail: "不满足", missing: "没提到", incompatible: "口径不可比", na: "不适用", neutral: "无相关表态", error: "表达式错误" };
const VIEWS = [["check", "检查表"], ["timeline", "逻辑演变"], ["changes", "本季变化"], ["card", "逻辑卡"], ["docs", "材料"], ["eval", "评测"]];

const S = { meta: null, cardId: null, view: "check", period: null, check: null, facts: new Map(), cites: new Map(), nCite: 0, open: new Set() };

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw Object.assign(new Error((data && (data.detail || data.error || (data.errors || []).join("；"))) || r.statusText), { data });
  return data;
}
function toast(msg) {
  const t = $("#toast"); t.textContent = msg; t.classList.add("show");
  clearTimeout(toast._t); toast._t = setTimeout(() => t.classList.remove("show"), 2200);
}

/* ---------- 注册表：页面里的按钮只带 id，点击时再取数据 ---------- */
function regFact(f) { if (f) S.facts.set(f.id, f); return f ? f.id : ""; }
function regCite(c, fact) { const k = "c" + (++S.nCite); S.cites.set(k, { cite: c, fact }); return k; }

function verdictHTML(v, gap) {
  return `<span class="verdict v-${esc(v)}">${esc(v)}</span>${gap ? `<span class="gapkind">${esc(gap)}</span>` : ""}`;
}
function tags(f) {
  if (!f) return "";
  let t = "";
  if (f.estimated) t += `<span class="tag est" title="由累计数相减推算，非公司直接披露">推算</span>`;
  else if (f.derived) t += `<span class="tag calc" title="${esc(f.formula || "")}">代码计算</span>`;
  if (f.cite && f.cite.secondary) t += `<span class="tag sec" title="媒体报道，非公司公告">二手来源</span>`;
  return t;
}
function markBtn(f, text) {
  regFact(f);
  return `<button class="mark" data-fact="${esc(f.id)}" title="打开原文：${esc(f.cite ? f.cite.doc_title + " " + f.cite.page_label : "")}">${esc(text ?? f.summary)}</button>${tags(f)}`;
}
function valueBlock(f) {
  const parts = (f.summary || "").split("，");
  let main = parts.shift();
  if (f.text) return markBtn(f, f.text.length > 30 ? f.text.slice(0, 30) + "…" : f.text).replace('class="mark"', 'class="mark txt"');
  return `${markBtn(f, main)}${parts.length ? `<span class="delta">${esc(parts.join("，"))}</span>` : ""}`;
}
function pageChip(c, fact, label) {
  const k = regCite(c, fact);
  return `<button class="pagechip" data-cite="${k}" title="${esc(c.doc_title)}">${esc(label || shortDoc(c) + " p" + c.page)}</button>`;
}
function shortDoc(c) {
  const t = c.doc_type || "";
  if (t.includes("季度")) return "三季报";
  if (t.includes("半年度")) return "A股半年报";
  if (t.includes("中期")) return "H股中报";
  if (t.includes("年度")) return "年报";
  if (t.includes("投资者关系")) return "调研记录";
  if (t.includes("业绩会")) return "业绩会报道";
  return "材料";
}

/* ---------- 路由 ---------- */
function go(cardId, view, period) {
  location.hash = `#/${cardId}/${view || S.view}${period ? "/" + period : ""}`;
}
async function route() {
  const [, cid, view, period] = location.hash.split("?")[0].split("/");
  if (!S.meta) S.meta = await api("/api/meta");
  const cards = S.meta.cards;
  const wide = !cid || cid === "hs" || cid === "memo";
  if (!route._empty) route._empty = [$("#vhead").innerHTML, $("#vscroll").innerHTML];
  if ($(".app").classList.contains("wide") !== wide) {
    $("#vhead").innerHTML = route._empty[0]; $("#vscroll").innerHTML = route._empty[1]; $("#vfoot").hidden = true;
  }
  $(".app").classList.toggle("wide", wide);
  $("#viewer").classList.remove("open");
  if (wide) {
    S.cardId = null; S.view = cid === "memo" ? "memo:" + view : "hs";
    renderRail();
    $("#body").innerHTML = `<div class="loading">正在载入…</div>`;
    try {
      if (cid === "memo") { await renderMemo(view); renderRail(); } else await renderOverview();
    } catch (e) { $("#body").innerHTML = `<div class="err-box">${esc(e.message)}</div>`; }
    $("#body").scrollTop = 0;
    return;
  }
  if (cid === "new") { S.cardId = null; S.view = "new"; renderRail(); renderNew(); return; }
  S.cardId = cards.find((c) => c.id === cid) ? cid : (cards.find((c) => c.id === "midea") || cards[0]).id;
  S.view = VIEWS.some(([v]) => v === view) ? view : "check";
  S.period = period || null;
  renderRail();
  await renderHead();
  renderView();
}
window.addEventListener("hashchange", route);

function renderRail() {
  const name = (c) => (S.meta.companies[c.company] || {}).name || c.company;
  const onHs = S.view === "hs" || String(S.view).startsWith("memo:");
  const memoName = String(S.view).startsWith("memo:") && HS.memo ? HS.memo.name : null;
  $("#hslist").innerHTML = `<li><button data-hsgo="1" aria-current="${onHs}"><span class="t">覆盖总览（50 家）</span>
    <span class="s">${memoName ? "当前：" + esc(memoName) : "恒生科技指数成份股备忘录"}</span></button></li>`;
  renderHsNav();
  $("#cardlist").innerHTML = S.meta.cards.map((c) => `
    <li><button data-go="${esc(c.id)}" aria-current="${c.id === S.cardId}">
      <span class="t">${esc(c.title)}</span>
      <span class="s">${c.simulated ? "模拟示例" : "自建"}${c.edited ? "（已编辑）" : ""}</span>
    </button></li>`).join("");
  $("#railfoot").innerHTML = window.STATIC
    ? `在线静态版：结果为预先生成，复核记录只保存在本浏览器。上传材料、新建逻辑卡、全文搜索请在本地运行。`
    : `引擎 ${esc(S.meta.engine_version)}<br>${S.meta.llm ? "大模型：已配置（仅用于拆分逻辑）" : "大模型：未配置，全部功能照常可用"}`;
}

async function renderHead() {
  S.check = await api(`/api/checklist/${S.cardId}${S.period ? "?period=" + S.period : ""}`);
  const ck = S.check, card = ck.card;
  S.period = ck.period;
  const opts = ck.periods.map((p) => `<option value="${p.id}" ${p.id === ck.period ? "selected" : ""}>${esc(p.label)}</option>`).join("");
  $("#head").innerHTML = `
    <div class="row1">
      <h2>${esc(card.title)}</h2>
      <div class="periods"><label>本期 <select id="period">${opts}</select></label>
        <span>上期：${esc(ck.prev_period_label || "无")}</span></div>
    </div>
    ${card.simulated ? `<p class="sim"><b>模拟的示例逻辑</b>：${esc(card.disclaimer)}</p>` : ""}
    <div class="tabs" role="tablist">${VIEWS.map(([v, l]) => `<button role="tab" data-view="${v}" aria-selected="${v === S.view}">${l}</button>`).join("")}</div>`;
  $("#period").onchange = (e) => go(S.cardId, S.view, e.target.value);
}

function renderView() {
  const body = $("#body");
  S.facts.clear(); S.cites.clear();
  ({ check: renderCheck, timeline: renderTimeline, changes: renderChanges, card: renderCard, docs: renderDocs, eval: renderEval })[S.view]();
  body.scrollTop = 0;
}

/* ================================================================ 检查表 */
function valList(items, isPrev) {
  if (!items || !items.length) return `<span class="val missing"><span class="none">无</span></span>`;
  return `<div class="vals">${items.filter((d) => !(isPrev && d.related)).map((d) => {
    if (d.status === "ok" && d.fact) return `<div class="val"><span class="lab">${esc(d.label)}</span>${valueBlock(d.fact)}</div>`;
    if (d.status === "reference" && d.fact) return `<div class="val"><span class="lab">${esc(d.label)}</span>${valueBlock(d.fact)}<span class="tag std" title="${esc(d.reason)}">${esc(d.fact.standard)}，不参与判断</span></div>`;
    if (d.status === "incompatible") return `<div class="val missing"><span class="lab">${esc(d.label)}</span><span class="none" title="${esc(d.reason)}">口径不可比</span>${d.fact ? " " + markBtn(d.fact, "看原文") : ""}</div>`;
    return `<div class="val missing"><span class="lab">${esc(d.label)}</span><span class="none" title="${esc(d.reason)}">本期未披露</span></div>`;
  }).join("")}</div>`;
}
function pagesOf(row) {
  const seen = new Set(), out = [];
  for (const f of row.result.facts) {
    for (const c of f.cites || [f.cite]) {
      const k = c.doc_id + ":" + c.page;
      if (seen.has(k)) continue; seen.add(k);
      out.push(pageChip(c, f));
    }
  }
  if (!out.length) {
    const prev = row.previous.filter((d) => d.fact).slice(0, 2);
    return `<span class="val missing"><span class="none">本期材料中未找到</span></span>${prev.length ? `<div class="meta-line">上期见：</div><div class="pages">${prev.map((d) => pageChip(d.fact.cite, d.fact)).join("")}</div>` : ""}`;
  }
  return `<div class="pages">${out.slice(0, 6).join("")}</div>`;
}

function renderCheck() {
  const ck = S.check;
  const n = ck.rows.length, done = ck.rows.filter((r) => r.review.checked).length;
  const sum = VERDICTS.map((v) => `<div>${verdictHTML(v)}<b>${ck.summary[v]}</b></div>`).join("");
  $("#body").innerHTML = `
    <div class="toolbar">
      <span>本期材料：${ck.docs.map((d) => `<button class="pagechip" data-doc="${esc(d.id)}">${esc(shortDoc(d))}</button>`).join(" ")}</span>
      <span class="spacer"></span>
      <a class="btn" href="/api/export/${S.cardId}?period=${ck.period}&fmt=md">导出复核记录（Markdown）</a>
      <a class="btn" href="/api/export/${S.cardId}?period=${ck.period}&fmt=json">导出 JSON</a>
      <button class="btn" onclick="window.print()">打印检查表</button>
    </div>
    <div class="summary">${sum}<div class="reviewed">已核对 <b>${done}</b> / ${n}</div></div>
    <table class="checklist">
      <thead><tr><th style="width:92px">结论</th><th style="width:25%">假设</th><th>本期实际值<br>${esc(ck.period_label)}</th><th>上期值<br>${esc(ck.prev_period_label || "—")}</th><th style="width:124px">原文位置与反方证据</th><th style="width:126px">复核</th></tr></thead>
      <tbody>${ck.rows.map(rowHTML).join("")}</tbody>
    </table>
    <p class="meta-line">结论由规则代码逐条比较得出：符合预期＝条件都满足；不及预期＝有数据且不满足（数据不支持）；显著不及预期＝命中卡片写明的显著不及预期条件；暂无法验证＝本期没有披露所需数据（数据没提到）或只有口径不可比的数据。</p>`;
  for (const id of S.open) { const r = ck.rows.find((x) => x.hyp.id === id); if (r) toggleRow(id, true); }
}

function rowHTML(row) {
  const r = row.result, h = row.hyp, rv = row.review;
  const ev = row.evidence_counts, nCounter = ev.counter_data + ev.counter_text;
  const final = rv.verdict_override || r.verdict;
  const prevV = row.prev_verdict ? `<div class="meta-line">上期结论：${esc(row.prev_verdict)}</div>` : "";
  return `
  <tr class="hrow" id="row-${h.id}">
    <td>${verdictHTML(r.verdict, r.gap_kind)}${rv.verdict_override && rv.verdict_override !== r.verdict ? `<div class="meta-line">分析师改为<br>${verdictHTML(rv.verdict_override)}</div>` : ""}</td>
    <td><span class="hid">${esc(h.id)}</span> <span class="htitle">${esc(h.title)}</span>
      <div class="hstmt">${esc(h.statement)}</div>
      <button class="expand" data-toggle="${h.id}" aria-expanded="false">展开条件与证据</button></td>
    <td>${valList(row.current)}</td>
    <td>${valList(row.previous, true)}${prevV}</td>
    <td>${pagesOf(row)}
        <button class="expand counter ${nCounter ? "" : "zero"}" data-toggle="${h.id}">${nCounter ? `${nCounter} 条反方证据` : "未发现反方证据"}</button>
        <div class="meta-line" style="margin-top:0">支持证据 ${ev.support_text} 条</div></td>
    <td><div class="review">
      <label><input type="checkbox" data-review="${h.id}" data-k="checked" ${rv.checked ? "checked" : ""}> 已核对</label>
      <select data-review="${h.id}" data-k="verdict_override" aria-label="改写结论">
        <option value="">沿用系统结论</option>${VERDICTS.map((v) => `<option ${rv.verdict_override === v ? "selected" : ""}>${v}</option>`).join("")}
      </select>
      ${rv.note ? `<span class="noted">备注：${esc(rv.note.slice(0, 40))}${rv.note.length > 40 ? "…" : ""}</span>` : ""}
    </div></td>
  </tr>`;
}

async function toggleRow(id, forceOpen) {
  const tr = $("#row-" + id);
  if (!tr) return;
  const next = tr.nextElementSibling;
  if (next && next.classList.contains("detail")) {
    if (forceOpen) return;
    next.remove(); tr.classList.remove("open"); S.open.delete(id);
    tr.querySelector("[data-toggle]").setAttribute("aria-expanded", "false");
    return;
  }
  S.open.add(id);
  tr.classList.add("open");
  tr.querySelector("[data-toggle]").setAttribute("aria-expanded", "true");
  const row = S.check.rows.find((x) => x.hyp.id === id);
  const r = row.result;
  const condHTML = r.conditions.map((c) => `
    <div class="cond"><span class="cs cs-${c.status}">${STATUS[c.status] || c.status}</span>
      <div><div>${esc(c.label)}</div><div class="explain">${esc(c.explain)}</div>
      ${c.facts && c.facts.length ? `<div class="pages" style="margin-top:4px">${c.facts.map((f) => markBtn(f, f.label + " " + f.cite.page_label)).join(" ")}</div>` : ""}</div></div>`).join("");
  const sig = r.signals.map((s) => `<div class="signal"><b>提示</b>：${esc(s.label)}<div class="explain">${esc(s.explain)}</div></div>`).join("");
  const ref = r.refute ? `<div class="meta-line">显著不及预期条件：${esc(r.refute.label)}（${STATUS[r.refute.status] === "满足" ? "已命中" : r.refute.status === "fail" ? "未命中" : "无法评估：" + esc(r.refute.explain)}）</div>` : "";
  const tr2 = document.createElement("tr");
  tr2.className = "detail";
  tr2.innerHTML = `<td colspan="6"><div class="grid">
    <div class="panel"><h4>条件逐项（规则计算）</h4>${condHTML}${sig}${ref}
      <div class="meta-line">判断口径：${esc(row.hyp.caliber || "—")}</div>
      <div class="meta-line">本期看哪里：${esc(row.hyp.where || "—")}</div>
      ${row.hyp.refute_note ? `<div class="meta-line">${esc(row.hyp.refute_note)}</div>` : ""}
      <div class="meta-line">系统理由：${esc(r.reason)}</div>
      <h4 style="margin-top:14px">复核备注</h4>
      <textarea class="note" id="note-${id}" placeholder="写下核对过程、改写结论的理由或需要追问管理层的问题">${esc(row.review.note || "")}</textarea>
      <button class="btn small" data-savenote="${id}">保存备注</button>
    </div>
    <div class="panel" id="ev-${id}"><h4>反方证据与支持证据</h4><div class="loading">正在检索原文…</div></div>
  </div></td>`;
  tr.after(tr2);
  const ev = await api(`/api/evidence/${S.cardId}/${id}?period=${S.period}`);
  const box = $("#ev-" + id);
  if (!box) return;
  const item = (x, cls) => {
    const k = regCite(x.cite, null);
    return `<div class="evi"><div class="q" data-cite="${k}">「${esc(x.cite.snippet.slice(0, 150))}${x.cite.snippet.length > 150 ? "…" : ""}」</div>
      <div class="src">${esc(x.period_label)}${x.is_current ? "（本期）" : "（上期）"}，${esc(shortDoc(x.cite))} ${esc(x.cite.page_label)}${x.cite.secondary ? '<span class="tag sec">二手来源</span>' : ""}；命中：${esc([...x.topics, ...(cls === "neg" ? x.neg : x.pos)].join("、"))}</div></div>`;
  };
  box.innerHTML = `<h4>反方证据与支持证据</h4>
    <div class="evi-head">数据反证 <span class="n">规则判定，确定</span></div>
    ${ev.counter_data.length ? ev.counter_data.map((x) => `<div class="evi"><span class="tag ${x.strength === "确定" ? "sec" : "std"}">${esc(x.strength)}</span> ${esc(x.explain)}
      <div class="pages" style="margin-top:3px">${x.facts.map((f) => markBtn(f, f.label + " " + f.cite.page_label)).join(" ")}</div></div>`).join("") : `<div class="muted">没有不满足的条件或方向不利的指标。</div>`}
    <div class="evi-head">文字反证 <span class="n">关键词规则召回的候选段落，需人工判读</span></div>
    ${ev.counter_text.length ? ev.counter_text.map((x) => item(x, "neg")).join("") : `<div class="muted">本期与上期材料中没有找到同时含主题词和不利信号词的句子。</div>`}
    <div class="evi-head">支持证据 <span class="n">候选</span></div>
    ${ev.support_text.length ? ev.support_text.slice(0, 4).map((x) => item(x, "pos")).join("") : `<div class="muted">无</div>`}`;
}

async function saveReview(hid, patch) {
  try {
    await api(`/api/review/${S.cardId}/${S.period}/${hid}`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(patch) });
    const row = S.check.rows.find((x) => x.hyp.id === hid);
    Object.assign(row.review, patch);
    toast(patch.note !== undefined ? "备注已保存" : patch.checked !== undefined ? (patch.checked ? "已标记为已核对" : "已取消核对标记") : "结论已改写");
    const keepOpen = new Set(S.open);
    renderCheck(); S.open = keepOpen;
  } catch (e) { toast("保存失败：" + e.message); }
}

/* ================================================================ 逻辑演变 */
async function renderTimeline() {
  $("#body").innerHTML = `<div class="loading">正在把各期结论连成时间线…</div>`;
  const tl = await api(`/api/timeline/${S.cardId}`);
  const head = tl.periods.map((p) => `<th>${esc(p.label)}</th>`).join("");
  const rows = tl.rows.map((r) => `
    <tr><td style="min-width:180px"><span class="hid">${esc(r.hyp.id)}</span> <span class="htitle">${esc(r.hyp.title)}</span>
      <div class="track">${r.points.map((p) => `<span class="t-${esc(p.verdict)}" title="${esc(p.period_label)}：${esc(p.verdict)}"></span>`).join("")}</div>
      <div class="meta-line">结论变化 ${r.n_changes} 次</div></td>
    ${r.points.map((p) => {
      const k = p.cite ? regCite(p.cite, null) : "";
      return `<td class="cell"><button class="cellbtn" ${k ? `data-cite="${k}"` : "disabled"} title="${k ? "打开当期原文" : "当期没有可引用的原文"}">
        ${verdictHTML(p.verdict, p.gap_kind)}</button>
        <div class="tdetail">${p.details.map((d) => esc(d)).join("<br>")}${p.signals.length ? `<br><b>提示：</b>${esc(p.signals.join("；"))}` : ""}</div>
        ${p.cite ? `<div class="pages" style="margin-top:4px">${pageChip(p.cite, null)}</div>` : ""}</td>`;
    }).join("")}</tr>`).join("");
  $("#body").innerHTML = `<div class="note-box">${esc(tl.note)}</div>
    <table class="timeline"><thead><tr><th>假设</th>${head}</tr></thead><tbody>${rows}</tbody></table>`;
}

/* ================================================================ 本季变化 */
async function renderChanges() {
  $("#body").innerHTML = `<div class="loading">正在比较本期与上期材料…</div>`;
  const c = await api(`/api/changes/${S.cardId}?period=${S.period}`);
  const item = (it, cls) => `<div class="chg ${cls}"><div class="ct">${esc(it.title)}${it.secondary ? '<span class="tag sec">二手来源</span>' : ""}</div>
    <div class="cd">${esc(it.detail)}</div>
    ${it.category === "指引变化" ? it.cites.filter((x) => x.snippet && x.snippet.length < 200).map((x) => `<div class="cd">「${esc(x.snippet)}」</div>`).join("") : ""}
    ${it.cites && it.cites.length ? `<div class="pages">${it.cites.map((x) => pageChip(x, null, shortDoc(x) + " " + x.page_label)).join("")}</div>` : ""}</div>`;
  $("#body").innerHTML = `
    <p class="meta-line" style="margin-top:0">本期：${esc(c.period_label)}；对比上期：${esc(c.prev_period_label || "无")}。所有条目都由规则从原文检出并附位置。</p>
    <div class="chg-sec"><h3>指引上调或下调</h3><p>全年目标、计划、预算相关的表述及方向。</p>
      ${c.guidance.map((it) => item(it, it.direction === "下调或转弱" ? "down" : "")).join("")}</div>
    <div class="chg-sec"><h3>口径变化</h3><p>会计准则、成本构成、收入口径、追溯调整、派息基数的变化。跨口径的数字不能直接连成趋势。</p>
      ${c.basis.length ? c.basis.map((it) => item(it, "basis")).join("") : `<div class="muted">未发现。</div>`}</div>
    <div class="chg-sec"><h3>新出现的风险</h3><p>本期材料出现、上期材料没有出现的风险词。</p>
      ${c.new_risks.length ? c.new_risks.map((it) => item(it, "risk")).join("") : `<div class="chg"><div class="cd">本期没有出现上期未提过的风险词。</div></div>`}
      ${c.persistent_risks.length ? `<details class="persist"><summary>持续出现的风险（${c.persistent_risks.length} 项）</summary>${c.persistent_risks.map((it) => item(it, "risk")).join("")}</details>` : ""}</div>
    <div class="chg-sec"><h3>上期提过、本期没再提</h3><p>遗漏比编造更难发现。下列指标或话题在上期材料出现，本期全部材料中都没有；附上期原文位置，便于追问。</p>
      ${c.omissions.length ? c.omissions.map((it) => item(it, "omit")).join("") : `<div class="muted">未发现。</div>`}</div>`;
}

/* ================================================================ 逻辑卡 */
async function renderCard(editing) {
  const card = await api(`/api/cards/${S.cardId}`);
  if (editing) return renderEditor(card, false);
  const meta = S.meta.cards.find((c) => c.id === S.cardId) || {};
  $("#body").innerHTML = `
    <div class="toolbar"><button class="btn primary" id="btn-edit">编辑逻辑卡</button>
      ${meta.builtin && meta.edited ? `<button class="btn" id="btn-reset">恢复内置版本</button>` : ""}
      <span class="spacer"></span><span class="meta-line">${card.updated_at ? "最后编辑：" + esc(card.updated_at) : esc(card.written_at || "")}</span></div>
    <div class="cardview">
      <h3>核心逻辑</h3><p>${esc(card.core_logic)}</p>
      <h3>关键假设与判断口径</h3>
      ${card.hypotheses.map((h) => `<div class="hypcard"><div class="hh"><span class="hid">${esc(h.id)}</span><span class="htitle">${esc(h.title)}</span></div>
        <p style="margin-top:4px">${esc(h.statement)}</p>
        <dl class="kv"><dt>判断口径</dt><dd>${esc(h.caliber || "—")}</dd><dt>本期看哪里</dt><dd>${esc(h.where || "—")}</dd>
        <dt>规则条件</dt><dd>${(h.conditions || []).map((c) => `${esc(c.label)}${c.expr ? ` <code class="expr">${esc(c.expr)}</code>` : ' <span class="tag std">管理层表态</span>'}${c.applies_to ? `（仅 ${esc(c.applies_to.join("/"))}）` : ""}`).join("<br>") || "—"}</dd>
        ${h.refute ? `<dt>显著不及预期条件</dt><dd>${esc(h.refute.label)} <code class="expr">${esc(h.refute.expr)}</code></dd>` : ""}
        ${(h.signals || []).length ? `<dt>提示信号</dt><dd>${h.signals.map((s) => esc(s.label)).join("<br>")}</dd>` : ""}</dl></div>`).join("")}
      <h3>要跟踪的 KPI</h3><p>${esc((card.kpis || []).join("；"))}</p>
      <h3>什么情况算逻辑不及预期或显著不及预期</h3>
      <dl class="kv"><dt>不及预期</dt><dd>${esc(card.weaken || "—")}</dd><dt>显著不及预期</dt><dd>${esc(card.refute || "—")}</dd><dt>暂无法验证</dt><dd>${esc(card.unknown || "—")}</dd></dl>
    </div>`;
  $("#btn-edit").onclick = () => renderEditor(card, false);
  const rs = $("#btn-reset");
  if (rs) rs.onclick = async () => { await api(`/api/cards/${S.cardId}`, { method: "DELETE" }); S.meta = await api("/api/meta"); toast("已恢复内置版本"); route(); };
}

function metricOptions() {
  return Object.entries(S.meta.metrics).filter(([, v]) => v.kind !== "text").map(([k, v]) => `<option value="${k}">${esc(v.label)}（${k}）</option>`).join("");
}
function hypEditorHTML(h, i) {
  const conds = (h.conditions || []).map((c, j) => c.type === "text"
    ? `<div class="edcond" data-text='${esc(JSON.stringify(c))}'><input type="text" value="${esc(c.label)}" data-f="label"><span class="meta-line">管理层表态条件（${esc(c.metric)}）</span><button class="btn small" data-delcond>删除</button></div>`
    : `<div class="edcond"><input type="text" value="${esc(c.label)}" placeholder="条件说明" data-f="label"><input type="text" value="${esc(c.expr || "")}" placeholder="例如 building_rev.yoy >= 0.05" data-f="expr"><button class="btn small" data-delcond>删除</button></div>`).join("");
  return `<div class="edhyp" data-i="${i}" data-orig='${esc(JSON.stringify(h))}'>
    <div class="hdr"><input type="text" value="${esc(h.id)}" data-f="id" style="width:70px"><input type="text" value="${esc(h.title)}" data-f="title" placeholder="假设名称"><button class="btn small" data-delhyp>删除这条假设</button></div>
    ${h.needs_review ? `<p class="warn">${esc(h.note || "需要补充可核对的条件")}</p>` : ""}
    <label>假设（可核对的条件，可带「若……则……」）</label><textarea data-f="statement">${esc(h.statement || "")}</textarea>
    <label>判断口径（用哪张表、哪个期间、是否合并口径、哪种会计准则）</label><input type="text" data-f="caliber" value="${esc(h.caliber || "")}">
    <label>会计准则要求</label><select data-f="standard">
      ${[["any", "不限（同一准则内比较）"], ["PRC", "中国企业会计准则"], ["IFRS", "国际财务报告准则"]].map(([v, l]) => `<option value="${v}" ${((h.basis || {}).standard || "any") === v ? "selected" : ""}>${l}</option>`).join("")}</select>
    <label>规则条件（全部满足＝符合预期；任一不满足＝不及预期；缺数据＝暂无法验证）</label>
    <div class="conds">${conds}</div>
    <button class="btn small" data-addcond style="margin-top:6px">添加条件</button>
  </div>`;
}
function renderEditor(card, isNew, target) {
  (target || $("#body")).innerHTML = `
    <div class="form cardview">
      ${isNew ? "" : `<p class="meta-line">编辑后保存，检查表会按新条件重新核对。条件表达式可用字段：value 本期值、prior 上年同期、yoy 同比、change 同比增减额、pp 百分点变动；prev.指标.字段 表示上一期；PROGRESS 表示期间进度。</p>`}
      <label>卡片标题</label><input type="text" id="ed-title" value="${esc(card.title)}">
      <label>核心逻辑</label><textarea id="ed-core">${esc(card.core_logic || "")}</textarea>
      <label>什么情况算不及预期</label><textarea id="ed-weaken">${esc(card.weaken || "")}</textarea>
      <label>什么情况算显著不及预期</label><textarea id="ed-refute">${esc(card.refute || "")}</textarea>
      <div id="ed-hyps">${card.hypotheses.map(hypEditorHTML).join("")}</div>
      <div class="toolbar" style="margin-top:10px"><button class="btn" id="ed-addhyp">添加假设</button>
        <label style="margin:0;font-size:12px">指标速查 <select id="ed-metrics" style="width:auto">${metricOptions()}</select></label>
        <span class="spacer"></span><button class="btn" id="ed-cancel">取消</button><button class="btn primary" id="ed-save">保存逻辑卡</button></div>
      <div id="ed-msg"></div>
    </div>`;
  const box = $("#ed-hyps");
  box.addEventListener("click", (e) => {
    if (e.target.matches("[data-delcond]")) e.target.closest(".edcond").remove();
    if (e.target.matches("[data-delhyp]")) e.target.closest(".edhyp").remove();
    if (e.target.matches("[data-addcond]")) {
      e.target.previousElementSibling.insertAdjacentHTML("beforeend", `<div class="edcond"><input type="text" placeholder="条件说明" data-f="label"><input type="text" placeholder="例如 gross_margin.pp >= -1" data-f="expr"><button class="btn small" data-delcond>删除</button></div>`);
    }
  });
  $("#ed-addhyp").onclick = () => {
    const n = box.children.length + 1;
    box.insertAdjacentHTML("beforeend", hypEditorHTML({ id: "H" + n, title: "", statement: "", conditions: [], basis: { standard: "any" } }, n - 1));
  };
  $("#ed-metrics").onchange = (e) => { navigator.clipboard && navigator.clipboard.writeText(e.target.value); toast("已复制指标名 " + e.target.value); };
  $("#ed-cancel").onclick = () => (isNew ? go("midea", "check") : renderCard());
  $("#ed-save").onclick = async () => {
    const hyps = [...box.querySelectorAll(".edhyp")].map((el) => {
      const orig = JSON.parse(el.dataset.orig || "{}");
      const g = (f) => el.querySelector(`[data-f="${f}"]`).value.trim();
      const conds = [...el.querySelectorAll(".edcond")].map((c, j) => {
        if (c.dataset.text) return { ...JSON.parse(c.dataset.text), label: c.querySelector('[data-f="label"]').value.trim() };
        const prev = (orig.conditions || []).find((x) => x.expr === c.querySelector('[data-f="expr"]').value.trim()) || {};
        return { ...prev, id: "abcdefgh"[j], label: c.querySelector('[data-f="label"]').value.trim(), expr: c.querySelector('[data-f="expr"]').value.trim() };
      }).filter((c) => c.type === "text" || c.expr);
      return { ...orig, id: g("id"), title: g("title"), statement: g("statement"), caliber: g("caliber"),
        basis: { ...(orig.basis || {}), standard: g("standard") }, conditions: conds, needs_review: undefined, note: undefined };
    });
    const out = { ...card, title: $("#ed-title").value.trim(), core_logic: $("#ed-core").value.trim(), weaken: $("#ed-weaken").value.trim(),
      refute: $("#ed-refute").value.trim(), hypotheses: hyps };
    try {
      await api("/api/cards", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(out) });
      S.meta = await api("/api/meta");
      toast("逻辑卡已保存");
      go(out.id, "check");
      if (!isNew) route();
    } catch (e) {
      $("#ed-msg").innerHTML = `<div class="err">没有保存：${esc(e.message)}</div>`;
    }
  };
}

/* ---------- 新建逻辑卡：自然语言 → 拆分 → 确认 ---------- */
function renderNew() {
  $("#head").innerHTML = `<div class="row1"><h2>新建逻辑卡</h2></div>
    <p class="meta-line">先用一段话写下投资逻辑，系统把它拆成几条可核对的假设；你逐条确认、修改条件后再保存。</p><div style="height:12px"></div>`;
  const comps = Object.entries(S.meta.companies).map(([k, v]) => `<option value="${k}">${esc(v.name)}（${esc(v.code || k)}）</option>`).join("");
  $("#body").innerHTML = `<div class="form cardview">
    <label>公司（新公司请先到「材料」页上传公告）</label><select id="nw-company">${comps}</select>
    <label>卡片 id（字母或数字）</label><input type="text" id="nw-id" value="my_${Date.now().toString(36).slice(-4)}">
    <label>卡片标题</label><input type="text" id="nw-title" placeholder="例如：美的集团（我的逻辑）">
    <label>用自然语言写投资逻辑</label>
    <textarea id="nw-text" style="min-height:120px" placeholder="例如：国内需求走弱，增长要靠海外接棒，海外收入增速应高于国内；楼宇科技收入同比不低于5%；合并毛利率同比降幅不超过1个百分点，销售费用率继续下降；经营现金流同比降幅不超过10%，经营现金流/归母净利润不低于1.0。"></textarea>
    <div class="toolbar" style="margin-top:10px"><button class="btn primary" id="nw-split">拆成假设</button>
      <span class="meta-line">${S.meta.llm ? "已配置大模型：先用模型拆分，输出会经过数字与表达式校验；失败时改用规则拆分。" : "未配置大模型：使用规则拆分。"}</span></div>
    <div id="nw-out"></div></div><div id="nw-editor" style="margin-top:14px"></div>`;
  if (window.STATIC) {
    $("#nw-split").disabled = true;
    $("#nw-out").innerHTML = `<p class="warn">在线静态版不能新建逻辑卡：拆分假设和按新条件核对都需要在本地运行完整版。</p>`;
  }
  $("#nw-split").onclick = async () => {
    const text = $("#nw-text").value.trim();
    if (!text) { toast("先写一段投资逻辑"); return; }
    const r = await api("/api/split", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ text }) });
    const company = $("#nw-company").value;
    const card = { id: $("#nw-id").value.trim(), company, title: $("#nw-title").value.trim() || (S.meta.companies[company].name + "（自建逻辑）"),
      simulated: false, core_logic: text, kpis: [], weaken: "", refute: "", unknown: "报告期未披露对应指标时判为暂无法验证。", hypotheses: r.hypotheses };
    $("#nw-out").innerHTML = `<p class="okmsg">${esc(r.method)}：得到 ${r.hypotheses.length} 条假设草稿。请逐条确认。</p>
      ${r.warnings.map((w) => `<p class="warn">${esc(w)}</p>`).join("")}`;
    renderEditor(card, true, $("#nw-editor"));
    $("#nw-editor").insertAdjacentHTML("afterbegin", `<div class="note-box">确认后点「保存逻辑卡」。带黄色提示的假设还缺少可核对的条件。</div>`);
  };
}

/* ================================================================ 材料 */
async function renderDocs() {
  const card = S.check.card;
  const docs = await api(`/api/docs`);
  const comps = Object.entries(S.meta.companies).map(([k, v]) => `<option value="${k}" ${k === card.company ? "selected" : ""}>${esc(v.name)}</option>`).join("");
  const byPeriod = docs.filter((d) => d.company === card.company);
  $("#body").innerHTML = `
    ${window.STATIC ? `<div class="note-box">在线静态版不能上传材料。下表是内置样本及每份材料预先提取的事实；上传新材料请在本地运行完整版。</div>` : ""}
    <form class="upload" id="upform" ${window.STATIC ? "hidden" : ""}>
      <b>上传材料</b> <span class="meta-line">业绩公告、业绩演示材料、业绩会纪要或投资者关系活动记录；支持 PDF、HTML、TXT、MD（非 PDF 会转存为 PDF 以便按页引用）。</span>
      <div class="fields" style="margin-top:10px">
        <label>文件<br><input type="file" name="file" required accept=".pdf,.html,.htm,.txt,.md"></label>
        <label>公司<br><select name="company" id="up-company">${comps}<option value="__new">新公司…</option></select></label>
        <label>期间<br><select name="period">${["2026Q3", "2026H1", "2025FY", "2025H1", "2026Q1", "2026FY"].map((p) => `<option ${p === S.period ? "selected" : ""}>${p}</option>`).join("")}</select></label>
        <label>材料类型<br><select name="doc_type">${["季度报告", "中期业绩公告", "年度业绩公告", "业绩演示材料", "业绩会纪要", "投资者关系活动记录"].map((t) => `<option>${t}</option>`).join("")}</select></label>
      </div>
      <div class="fields" id="up-newco" hidden style="margin-top:8px"><label>新公司 id<br><input type="text" name="new_id" placeholder="例如 haier"></label>
        <label>公司名称<br><input type="text" name="company_name"></label><label>代码<br><input type="text" name="company_code" placeholder="例如 6690.HK"></label></div>
      <div style="margin-top:10px"><button class="btn primary">上传并提取</button> <span id="up-msg" class="meta-line"></span></div>
    </form>
    <table class="doctable"><thead><tr><th>期间</th><th>材料</th><th>类型</th><th>会计准则</th><th>页数</th><th>提取事实</th><th></th></tr></thead>
    <tbody>${byPeriod.map((d) => `<tr><td>${esc(d.period_label)}</td><td>${esc(d.title)}${d.page_note ? `<div class="meta-line">${esc(d.page_note)}</div>` : ""}${d.url ? `<div class="meta-line"><a href="${esc(d.url)}" target="_blank" rel="noopener">公开来源</a></div>` : ""}</td>
      <td>${esc(d.doc_type)}${String(d.source_type).startsWith("二手") ? '<span class="tag sec">二手来源</span>' : ""}</td><td>${esc(d.standard_label)}</td><td>${d.pages}</td><td>${d.n_facts}</td>
      <td><button class="btn small" data-docfacts="${esc(d.id)}">查看事实</button> <a class="btn small" href="${U(`/files/${d.id}`)}" target="_blank">原 PDF</a>
      ${d.builtin ? "" : `<button class="btn small" data-deldoc="${esc(d.id)}">删除</button>`}</td></tr>`).join("")}</tbody></table>
    <div id="docdetail"></div>`;
  $("#up-company").onchange = (e) => { $("#up-newco").hidden = e.target.value !== "__new"; };
  $("#upform").onsubmit = async (e) => {
    e.preventDefault();
    const fd = new FormData(e.target);
    if (fd.get("company") === "__new") fd.set("company", fd.get("new_id"));
    $("#up-msg").textContent = "正在上传、建立索引并提取…";
    try {
      const r = await api("/api/upload", { method: "POST", body: fd });
      S.meta = await api("/api/meta");
      $("#up-msg").textContent = `完成：${r.pages} 页，会计准则 ${r.standard}，识别模板 ${r.templates.join("、") || "无"}，提取 ${r.n_facts} 个事实。`;
      toast("材料已上传，核对结果已更新");
      await renderHead(); renderDocs().then(() => showDocFacts(r.doc_id));
    } catch (err) { $("#up-msg").textContent = "上传失败：" + err.message; }
  };
}
async function showDocFacts(docId) {
  const facts = await api(`/api/docs/${docId}/facts`);
  const box = $("#docdetail");
  if (!box) return;
  box.innerHTML = `<div class="panel" style="margin-top:14px"><h4>提取出的事实（${facts.length}）</h4>
    <div class="toolbar" ${window.STATIC ? "hidden" : ""}><input type="text" id="docq" placeholder="在这份材料里搜索原文" style="flex:1;border:1px solid var(--rule);border-radius:3px;padding:4px 8px"><button class="btn small" id="docsearch">搜索</button></div>
    <div id="docsr"></div>
    <div class="factlist">${facts.length ? facts.map((f) => `<div class="fl"><b>${esc(f.label)}</b>（${esc(f.period_label)}，${esc(f.period_type)}，${esc(f.standard)}）：${markBtn(f)} <span class="meta-line">${esc(f.cite.page_label)}</span></div>`).join("") : `<div class="muted">没有识别到预设指标。系统不会猜数字：这份材料的内容仍可在「反方证据」与「本季变化」中被检索。</div>`}</div></div>`;
  $("#docsearch").onclick = async () => {
    const q = $("#docq").value.trim(); if (!q) return;
    const hits = await api(`/api/docs/${docId}/search?q=${encodeURIComponent(q)}`);
    $("#docsr").innerHTML = hits.length ? hits.slice(0, 20).map((h) => `<div class="evi"><span class="q" data-cite="${regCite({ ...h, doc_title: "", doc_type: "" }, null)}">${esc(h.snippet)}</span> <span class="src">${esc(h.page_label)}</span></div>`).join("") : `<div class="muted">没有找到。</div>`;
  };
  box.scrollIntoView({ behavior: "smooth", block: "start" });
}

/* ================================================================ 评测 */
async function renderEval() {
  const e = await api("/api/eval");
  if (!e.available) { $("#body").innerHTML = `<div class="note-box">还没有评测结果。在项目目录运行 <code class="expr">python -m eval.run_eval</code> 生成。</div>`; return; }
  const m = e.main;
  const pct = (x) => (x == null ? "—" : (x * 100).toFixed(0) + "%");
  const rows = e.items.map((it) => `<tr class="${it.verdict_match_adjudicated ? "" : "mis"}"><td>${esc(it.hyp_id)}</td><td>${esc(it.gold_verdict)}</td><td>${esc(it.adjudicated_verdict)}${it.adjudicated_verdict !== it.gold_verdict ? '<span class="tag est">已改判</span>' : ""}</td>
    <td>${esc(it.app_verdict)}</td><td>${it.verdict_match_gold ? "一致" : "不一致"}</td><td>${it.values_ok}/${it.values_total}</td><td>${it.cites_ok}/${it.cites_total}<span class="meta-line">（有效 ${it.cites_valid}/${it.cites_total}）</span></td><td>${esc((it.failure_types || []).join("、") || "—")}</td></tr>`).join("");
  $("#body").innerHTML = `<div class="md">
    <div class="note-box">${esc(e.note)}</div>
    <div class="metrics">
      <div><b>${pct(m.verdict_agreement_gold)}</b><span>结论一致率（对照人工示范原稿，${m.n} 条）</span></div>
      <div><b>${pct(m.verdict_agreement_adjudicated)}</b><span>结论一致率（对照按原文复核后的标准答案）</span></div>
      <div><b>${pct(m.value_accuracy)}</b><span>数值一致率（${m.values_ok}/${m.values_total}）</span></div>
      <div><b>${pct(m.citation_accuracy)}</b><span>引用正确率（${m.cites_ok}/${m.cites_total}）</span></div>
    </div>
    <table class="evaltable"><thead><tr><th>假设</th><th>人工示范</th><th>复核后标准答案</th><th>应用结论</th><th>对照原稿</th><th>数值</th><th>引用（与人工同页）</th><th>失败类型</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="meta-line">引用有效＝应用所引页面原文中确实含有这个数字；原文可复现率 ${pct(m.reproducible_rate)}（${m.reproducible}/${m.repro_total}，结论用到的原表读数都能在所引片段中找到）。</p>
    <h3>失败类型分布</h3>
    <table class="evaltable"><thead><tr><th>配置</th>${e.failure_types.map((t) => `<th>${esc(t)}</th>`).join("")}<th>结论一致率</th></tr></thead>
    <tbody>${e.ablation.map((a) => `<tr><td>${esc(a.name)}</td>${e.failure_types.map((t) => `<td>${a.failures[t] || 0}</td>`).join("")}<td>${pct(a.agreement_adjudicated)}</td></tr>`).join("")}</tbody></table>
    <h3>口径陷阱探针</h3>
    <p>分析师常写、但会踩口径陷阱的比较。默认配置拦截 ${e.probe_summary.blocked}/${e.probe_summary.total} 个（判为口径不可比，不给结论）；关闭口径检查后 ${e.probe_summary.naive_concluded}/${e.probe_summary.total} 个会直接给出错误结论。</p>
    <table class="evaltable"><thead><tr><th>比较</th><th>陷阱</th><th>默认配置</th><th>关闭口径检查</th></tr></thead><tbody>
    ${e.probes.map((x) => `<tr><td>${esc(x.label)}</td><td>${esc(x.trap)}：${esc(x.why)}</td><td>${x.blocked ? "拦截：口径不可比" : esc(x.default.status)}</td><td>${esc(STATUS[x.naive.status] || x.naive.status)}：${esc(x.naive.explain)}</td></tr>`).join("")}</tbody></table>
    <h3>标准答案核验</h3><p>${esc(e.gold_check.summary)}</p>
    ${e.gold_check.issues.map((x) => `<div class="chg omit"><div class="ct">${esc(x.hyp_id)}：${esc(x.title)}</div><div class="cd">${esc(x.detail)}</div></div>`).join("")}
    <h3>局限</h3><ul>${e.limitations.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`;
}

/* ================================================================ 原文查看器 */
let viewerState = null;
async function openCite(cite, fact, cites) {
  if (!cite) return;
  viewerState = { cite, fact, cites: cites || (fact && fact.cites) || [cite] };
  $("#viewer").classList.add("open");
  const info = await api(`/api/cite?doc_id=${encodeURIComponent(cite.doc_id)}&page=${cite.page}&start=${cite.start || 0}&end=${cite.end || 0}`);
  viewerState.info = info;
  $("#vhead").innerHTML = `<div class="vt">${esc(info.doc_title)}</div>
    <div class="vs"><span>${esc(info.page_label)}，共 ${info.n_pages} 页</span>${String(info.source_type).startsWith("二手") ? '<span class="tag sec">二手来源</span>' : ""}
      ${info.page_note ? `<span>${esc(info.page_note)}</span>` : ""}
      <span class="vnav"><button class="btn small" id="vprev" ${cite.page <= 1 ? "disabled" : ""}>上一页</button>
      <button class="btn small" id="vnext" ${cite.page >= info.n_pages ? "disabled" : ""}>下一页</button>
      <a class="btn small" href="${U(`/files/${cite.doc_id}`)}#page=${cite.page}" target="_blank">原 PDF</a>
      <button class="btn small vclose" id="vclose">关闭</button></span></div>`;
  const rects = (info.rects || []).map((r) => `<div class="hl" style="left:${(r[0] / info.width) * 100}%;top:${(r[1] / info.height) * 100}%;width:${((r[2] - r[0]) / info.width) * 100}%;height:${((r[3] - r[1]) / info.height) * 100}%"></div>`).join("");
  $("#vscroll").innerHTML = `<div class="pagewrap" id="pagewrap"><img src="${U(`/api/page/${encodeURIComponent(cite.doc_id)}/${cite.page}.png`)}" alt="${esc(info.doc_title)} ${esc(info.page_label)}" onerror="this.replaceWith(Object.assign(document.createElement('p'),{className:'vempty',textContent:'在线静态版只收录了被引用到的页面图像。这一页请点「原 PDF」查看。'}))">${rects}</div>`;
  const img = $("#pagewrap img");
  img.onload = () => { const h = $("#pagewrap .hl"); if (h) h.scrollIntoView({ block: "center", behavior: "smooth" }); };
  $("#vprev").onclick = () => openCite({ ...cite, page: cite.page - 1, start: 0, end: 0 }, null);
  $("#vnext").onclick = () => openCite({ ...cite, page: cite.page + 1, start: 0, end: 0 }, null);
  $("#vclose").onclick = () => $("#viewer").classList.remove("open");
  renderVfoot();
}
function renderVfoot() {
  const { cite, fact, cites } = viewerState;
  const foot = $("#vfoot");
  if (!fact && !(cite && cite.snippet)) { foot.hidden = true; return; }
  foot.hidden = false;
  let h = "";
  if (cites && cites.length > 1) {
    h += `<div class="citetabs">${cites.map((c, i) => `<button class="pagechip" data-vcite="${i}" ${c.doc_id === cite.doc_id && c.page === cite.page && c.start === cite.start ? 'style="border-color:var(--ink)"' : ""}>引用 ${i + 1}：${esc(shortDoc(c))} p${c.page}</button>`).join("")}</div>`;
  }
  if (cite.snippet) h += `<div class="snip">${esc(cite.snippet)}</div>`;
  if (fact) {
    h += `<div><b>${esc(fact.label)}</b>：${esc(fact.summary)} ${tags(fact)}</div>
      <div class="fx">${esc(fact.period_label)}，${esc(fact.period_type)}，${esc(fact.standard)}</div>`;
    if (fact.formula) h += `<div class="fx">公式：${esc(fact.formula)}</div>`;
    if (fact.inputs && fact.inputs.length) h += `<div class="fx">输入：${fact.inputs.map((i) => markBtn(i, i.label + " " + i.summary)).join("；")}</div>`;
    for (const n of fact.notes || []) h += `<div class="fx">· ${esc(n)}</div>`;
    for (const c of fact.checks || []) h += `<div class="fx ${c.ok ? "check-ok" : "check-bad"}">${c.ok ? "自洽校验通过" : "自洽校验未通过"}：${esc(c.name)}（${esc(c.detail)}）</div>`;
    if (fact.raw && Object.keys(fact.raw).length) h += `<div class="fx">原表读数：${esc(Object.entries(fact.raw).map(([k, v]) => k + " " + v).join("；"))}</div>`;
  }
  foot.innerHTML = h;
}

/* ================================================================ 全局事件 */
document.addEventListener("click", (e) => {
  const t = e.target.closest("[data-fact],[data-cite],[data-go],[data-view],[data-toggle],[data-savenote],[data-doc],[data-docfacts],[data-deldoc],[data-vcite],[data-hsgo]");
  if (!t) return;
  if (t.dataset.hsgo) { location.hash = backToOverview(); return; }
  if (t.dataset.fact) { const f = S.facts.get(t.dataset.fact); if (f) { document.querySelectorAll(".mark.active").forEach((x) => x.classList.remove("active")); t.classList.add("active"); openCite(f.cite, f); } }
  else if (t.dataset.cite) { const c = S.cites.get(t.dataset.cite); if (c) openCite(c.cite, c.fact); }
  else if (t.dataset.vcite !== undefined) { const c = viewerState.cites[+t.dataset.vcite]; openCite(c, viewerState.fact, viewerState.cites); }
  else if (t.dataset.go) go(t.dataset.go, (S.view === "new" || !VIEWS.some(([v]) => v === S.view)) ? "check" : S.view);
  else if (t.dataset.view) go(S.cardId, t.dataset.view, S.period);
  else if (t.dataset.toggle) toggleRow(t.dataset.toggle);
  else if (t.dataset.savenote) saveReview(t.dataset.savenote, { note: $("#note-" + t.dataset.savenote).value });
  else if (t.dataset.doc) openCite({ doc_id: t.dataset.doc, page: 1, start: 0, end: 0 }, null);
  else if (t.dataset.docfacts) showDocFacts(t.dataset.docfacts);
  else if (t.dataset.deldoc) api(`/api/docs/${t.dataset.deldoc}`, { method: "DELETE" }).then(async () => { S.meta = await api("/api/meta"); toast("材料已删除"); await renderHead(); renderDocs(); });
});
document.addEventListener("change", (e) => {
  const t = e.target;
  if (t.dataset.review) saveReview(t.dataset.review, { [t.dataset.k]: t.type === "checkbox" ? t.checked : t.value || null });
});
$("#btn-new").onclick = () => { location.hash = "#/new"; };
route();
