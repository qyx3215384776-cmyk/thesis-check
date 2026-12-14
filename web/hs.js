/* 恒生科技 50 家：覆盖总览 + 公司备忘录。
   备忘录 Markdown 是内容标准：这里只渲染与标注，不改写任何数字、结论或缺失标记。 */
"use strict";

window.U = window.U || ((p) => p);   // 静态网站会把 /api、/files 路径换成预先生成的文件
const HS = { ov: null, memo: null, cits: [], lastOverview: null };
const HS_LABEL_CLASS = { "维持": "l-keep", "维持，但部分假设不及预期": "l-partial", "部分假设不及预期": "l-partial", "不及预期": "l-weak", "显著不及预期": "l-refuted" };
const HS_VERDICTS = ["符合预期", "不及预期", "显著不及预期", "暂无法验证"];
const HS_SECTIONS = { conclusion: "结论", thesis: "投资逻辑", check: "本期业绩与假设对照", ops: "经营指标", valuation: "估值", catalysts: "催化剂与风险", next: "下一步跟踪", sources: "材料来源" };
const HS_DISCLAIMER = "所有投资逻辑均为模拟示例，不代表任何真实基金观点，也不构成投资建议。";

function labelTag(l) { return `<span class="ltag ${HS_LABEL_CLASS[l] || ""}">${esc(l)}</span>`; }
function vTag(v) { return `<span class="verdict v-${esc(v)}">${esc(v)}</span>`; }

/* ---------------- Markdown（只覆盖备忘录用到的语法） ---------------- */
function normalizeAround(s) {
  return (s || "").replace(/\*\*|`/g, "").replace(/<br\s*\/?>/gi, " ").replace(/\s+/g, " ").trim().slice(-300);
}
function hsInline(text, ctx, rowBefore) {
  const raw = text || "";
  const marks = [];
  const reB = /［([^［］]*?)］/g;
  let m;
  while ((m = reB.exec(raw))) {
    if (!/PDF|页|頁/.test(m[1])) continue;
    marks.push({ start: m.index, end: m.index + m[0].length, inner: m[1], bracket: true });
  }
  const reP = /((?:本期|上期|中期|年度|年报|经营更新|公告|九个月|第二季度|第三季度|六月底)?\s?PDF(?:\s?(?:摘要|分部表|毛利节))?\s?(?:约)?第\s?\d+(?:\s?[–\-、,，]\s?\d+)*\s?页)/g;
  while ((m = reP.exec(raw))) {
    if (marks.some((x) => m.index >= x.start && m.index < x.end)) continue;
    marks.push({ start: m.index, end: m.index + m[0].length, inner: m[1], bracket: false });
  }
  marks.sort((a, b) => a.start - b.start);
  const prefix = rowBefore ? rowBefore + " " : "";
  let s = "", pos = 0;
  for (const mk of marks) {
    s += esc(raw.slice(pos, mk.start));
    const around = normalizeAround(prefix + raw.slice(0, mk.start));
    s += citBtn(esc(raw.slice(mk.start, mk.end)), mk.inner, ctx, mk.bracket, around);
    pos = mk.end;
  }
  s += esc(raw.slice(pos));
  s = s.replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  s = s.replace(/(https?:\/\/[^\s<）)]+)/g, (u) => `<a href="${u}" target="_blank" rel="noopener">${u}</a>`);
  s = s.replace(/（推算）|推算值|（推算值）/g, (x) => `<span class="est-inline" title="由累计数相减或年化推算，非公司直接披露">${x}</span>`);
  s = s.replace(/二手来源/g, `<span class="sec-inline">二手来源</span>`);
  s = s.replace(/&lt;br&gt;/g, "<br>");
  return s;
}
function parseCitePages(plain) {
  const pm = plain.match(/第\s?(\d+(?:\s?[–\-、,，]\s?\d+)*)\s?页/);
  if (!pm) return { page: null, page2: null, pages: [] };
  const pages = [];
  for (const part of pm[1].split(/[、,，]/)) {
    const range = part.match(/(\d+)\s*[–\-]\s*(\d+)/);
    if (range) {
      const a = +range[1], b = +range[2];
      const lo = Math.min(a, b), hi = Math.max(a, b);
      for (let i = lo; i <= hi; i++) pages.push(i);
    } else {
      const n = part.match(/\d+/);
      if (n) pages.push(+n[0]);
    }
  }
  const uniq = [...new Set(pages)];
  return { page: uniq[0] || null, page2: uniq.length > 1 ? uniq[uniq.length - 1] : null, pages: uniq };
}
function citBtn(shown, inner, ctx, bracket, around) {
  const plain = inner.replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'");
  const parsed = parseCitePages(plain);
  let snippet = null;
  if (bracket) {
    const i = plain.search(/[：:]/);
    if (i >= 0) snippet = plain.slice(i + 1).replace(/^\s*「|」\s*$/g, "").trim();
  }
  const k = HS.cits.push({ raw: plain, page: parsed.page, page2: parsed.page2, pages: parsed.pages, snippet, ctx, around: around || "" }) - 1;
  return '<button class="cit" data-hscit="' + k + '" title="' + (parsed.page ? '打开出处' : '查看出处说明') + '">' + shown + '</button>';
}
function hsMd(md, ctx) {
  const lines = (md || "").split("\n");
  let out = "", i = 0;
  const listStack = [];
  const closeLists = (depth) => { while (listStack.length > depth) out += `</${listStack.pop()}>`; };
  while (i < lines.length) {
    const ln = lines[i];
    if (/^\s*$/.test(ln)) { closeLists(0); i++; continue; }
    if (ln.startsWith("|")) {
      closeLists(0);
      const rows = [];
      while (i < lines.length && lines[i].startsWith("|")) rows.push(lines[i++]);
      const cells = (r) => r.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
      const head = cells(rows[0]);
      const body = rows.slice(rows[1] && /^\|\s*-/.test(rows[1]) ? 2 : 1).map(cells);
      out += `<div class="tblwrap"><table class="mdt"><thead><tr>${head.map((h) => `<th>${hsInline(h, ctx)}</th>`).join("")}</tr></thead><tbody>${body.map((r) => {
        let prev = "";
        const tds = r.map((c, j) => {
          const html = hsInline(c, ctx + " " + (r[0] || ""), prev);
          prev = (prev + " " + c).trim();
          return `<td class="${j === 0 ? "c0" : (c.length <= 16 ? "nw" : "")}">${html}</td>`;
        }).join("");
        return `<tr>${tds}</tr>`;
      }).join("")}</tbody></table></div>`;
      continue;
    }
    let m;
    if ((m = ln.match(/^(#{3,4})\s+(.*)$/))) { closeLists(0); out += `<h4>${hsInline(m[2], ctx)}</h4>`; i++; continue; }
    if (ln.startsWith(">")) { closeLists(0); out += `<blockquote>${hsInline(ln.replace(/^>\s?/, ""), ctx)}</blockquote>`; i++; continue; }
    if ((m = ln.match(/^(\s*)([-*]|\d+\.)\s+(.*)$/))) {
      const depth = Math.floor(m[1].length / 2) + 1;
      const tag = /\d+\./.test(m[2]) ? "ol" : "ul";
      if (listStack.length < depth) { while (listStack.length < depth) { out += `<${tag}>`; listStack.push(tag); } }
      else closeLists(depth);
      out += `<li>${hsInline(m[3], ctx + " " + m[3])}</li>`;
      i++; continue;
    }
    if (/^\s+\S/.test(ln) && listStack.length) { out += `<div class="cont">${hsInline(ln.trim(), ctx)}</div>`; i++; continue; }
    closeLists(0);
    out += `<p>${hsInline(ln, ctx + " " + ln)}</p>`;
    i++;
  }
  closeLists(0);
  return out;
}

/* ---------------- 侧栏：50 家公司，按指数行业分组，可搜索 ---------------- */
const HSNAV = { open: null, q: "" };
async function renderHsNav() {
  if (!HS.ov) { try { HS.ov = await api("/api/hstech/overview"); } catch (e) { return; } }
  const box = $("#hsnav-list"), qEl = $("#hsnav-q");
  if (!box) return;
  const cur = String(S.view).startsWith("memo:") ? String(S.view).slice(5) : null;
  if (!HSNAV.open) {
    try { HSNAV.open = JSON.parse(sessionStorage.getItem("hsnav_open") || "null"); } catch (e) { /* 忽略 */ }
    if (!HSNAV.open) HSNAV.open = Object.fromEntries(HS.ov.industries.map((x) => [x, true]));
  }
  if (cur) { const r = HS.ov.rows.find((x) => x.code === cur); if (r) HSNAV.open[r.industry] = true; }
  const q = HSNAV.q.trim().toLowerCase();
  const match = (r) => !q || r.code.includes(q) || r.name.toLowerCase().replace(/\s/g, "").includes(q.replace(/\s/g, ""));
  const groups = HS.ov.industries.map((ind) => {
    const rows = HS.ov.rows.filter((r) => r.industry === ind && match(r));
    if (!rows.length) return "";
    const open = q ? true : HSNAV.open[ind] !== false;
    return `<details class="hsnav-g" data-ind="${esc(ind)}" ${open ? "open" : ""}>
      <summary>${esc(ind)}<span class="n">${rows.length}</span></summary>
      <ul>${rows.map((r) => `<li><a href="#/memo/${r.code}" aria-current="${r.code === cur}"><span class="c">${r.code}</span><span class="nm">${esc(r.name.replace(/ - /g, "-"))}</span></a></li>`).join("")}</ul>
    </details>`;
  }).join("");
  box.innerHTML = groups || `<p class="hsnav-empty">没有匹配的公司</p>`;
  box.querySelectorAll("details").forEach((d) => d.addEventListener("toggle", () => {
    if (HSNAV.q) return;
    HSNAV.open[d.dataset.ind] = d.open;
    try { sessionStorage.setItem("hsnav_open", JSON.stringify(HSNAV.open)); } catch (e) { /* 忽略 */ }
  }));
  if (qEl && !qEl.dataset.bound) {
    qEl.dataset.bound = "1";
    qEl.addEventListener("input", () => { HSNAV.q = qEl.value; renderHsNav(); });
    qEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { const a = box.querySelector("a"); if (a) location.hash = a.getAttribute("href"); }
    });
  }
  const a = box.querySelector('a[aria-current="true"]');
  if (a) { const br = box.getBoundingClientRect(), ar = a.getBoundingClientRect(); if (ar.top < br.top || ar.bottom > br.bottom) a.scrollIntoView({ block: "center" }); }
}

/* ---------------- 覆盖总览 ---------------- */
function hsParams() {
  const q = (location.hash.split("?")[1] || "");
  return Object.fromEntries(new URLSearchParams(q));
}
function hsSetParams(p) {
  const clean = Object.fromEntries(Object.entries(p).filter(([, v]) => v));
  const qs = new URLSearchParams(clean).toString();
  const h = "#/hs" + (qs ? "?" + qs : "");
  HS.lastOverview = h;
  try { sessionStorage.setItem("hs_overview", h); } catch (e) { /* 部分环境禁用存储 */ }
  history.replaceState(null, "", h);
}
async function renderOverview() {
  if (!HS.ov) HS.ov = await api("/api/hstech/overview");
  const ov = HS.ov, p = hsParams();
  HS.lastOverview = location.hash;
  try { sessionStorage.setItem("hs_overview", location.hash); } catch (e) { /* 忽略 */ }
  const s = ov.summary;
  $("#head").innerHTML = `
    <div class="row1"><h2>恒生科技指数成份股覆盖</h2><span class="meta">50 家，数据截至 2026-12-13，收盘价为 2026-12-11</span></div>
    <p class="hs-sub">${esc(ov.intro[0] || "")}</p>
    <p class="hs-disc">${HS_DISCLAIMER}</p>`;
  const labelBtns = Object.entries(s.labels).map(([l, n]) => `<button class="lchip ${p.label === l ? "on" : ""}" data-hslabel="${esc(l)}">${labelTag(l)}<b>${n}</b> 家</button>`).join("");
  const tot = HS_VERDICTS.map((v) => `<span class="tot">${vTag(v)}<b>${s.totals[v]}</b></span>`).join("");
  $("#body").innerHTML = `
    ${ov.valid ? "" : `<div class="err-box"><b>备忘录之间的数字对不上，以下差异需要先核对：</b><ul>${ov.problems.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>`}
    <div class="hs-summary">
      <div class="hs-sum-block"><div class="hs-sum-title">结论标签（按各备忘录原文，点击筛选）</div><div class="lchips">${labelBtns}</div></div>
      <div class="hs-sum-block"><div class="hs-sum-title">五条硬假设合计 ${s.n_hypotheses} 条${ov.valid ? "，与 50 份备忘录逐条计数一致" : ""}</div><div class="tots">${tot}</div></div>
    </div>
    <div class="hs-filters" role="search">
      <label>指数行业 <select id="hs-ind"><option value="">全部</option>${ov.industries.map((x) => `<option ${p.ind === x ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>
      <label>结论标签 <select id="hs-label"><option value="">全部</option>${Object.keys(s.labels).map((x) => `<option ${p.label === x ? "selected" : ""}>${esc(x)}</option>`).join("")}</select></label>
      <label class="chk" title="${esc(ov.internet_note)}"><input type="checkbox" id="hs-net" ${p.net ? "checked" : ""}> 只看互联网平台</label>
      <input type="search" id="hs-q" placeholder="搜索代码或名称，例如 0700 或 腾讯" value="${esc(p.q || "")}" aria-label="搜索代码或名称">
      <button class="btn" id="hs-reset">清除筛选</button>
      <span class="hs-count" id="hs-count"></span>
    </div>
    <p class="hs-note" id="hs-netnote" ${p.net ? "" : "hidden"}>${esc(ov.internet_note)}</p>
    <div class="tblwrap"><table class="hs-table" id="hs-table"><colgroup id="hs-cols"></colgroup><thead id="hs-thead"></thead>
      <tbody id="hs-tbody"></tbody></table></div>
    <div class="hs-notes">${ov.notes.map((n) => `<h4>${esc(n.title)}</h4><p>${esc(n.text)}</p>`).join("")}</div>`;
  const wideCols = () => window.innerWidth >= 1850;
  const renderHeadCols = () => {
    const w = wideCols();
    $("#hs-cols").innerHTML = `<col style="width:2.6em"><col style="width:3.6em"><col${w ? ' style="width:9em"' : ""}><col style="width:6.6em"><col style="width:9.2em"><col style="width:14.2em">
      <col style="width:4.4em"><col style="width:4.4em"><col style="width:6.2em"><col style="width:5.4em"><col style="width:6.6em">${w ? '<col style="width:18%"><col>' : ""}`;
    $("#hs-thead").innerHTML = `<tr><th>#</th><th>代码</th><th>名称</th><th>指数行业</th><th>本期报告期</th><th>结论标签</th>
      <th class="num">符合预期</th><th class="num">不及预期</th><th class="num">显著不及预期</th><th class="num">暂无法验证</th>
      <th class="num">收盘价<br><span class="th-sub">2026-12-11</span></th>${w ? "<th>市值</th><th>估值倍数</th>" : ""}</tr>`;
  };
  const apply = () => {
    renderHeadCols();
    const w = wideCols(), ncol = w ? 13 : 11;
    const ind = $("#hs-ind").value, label = $("#hs-label").value, net = $("#hs-net").checked, q = $("#hs-q").value.trim().toLowerCase();
    hsSetParams({ ind, label, net: net ? "1" : "", q });
    $("#hs-netnote").hidden = !net;
    document.querySelectorAll(".lchip").forEach((b) => b.classList.toggle("on", b.dataset.hslabel === label));
    const rows = ov.rows.filter((r) => (!ind || r.industry === ind) && (!label || r.label === label) && (!net || r.internet) &&
      (!q || r.code.includes(q) || r.name.toLowerCase().includes(q) || r.name.replace(/\s/g, "").toLowerCase().includes(q)));
    $("#hs-count").textContent = `显示 ${rows.length} / ${ov.rows.length} 家`;
    $("#hs-tbody").innerHTML = rows.length ? rows.map((r) => `
      <tr class="hs-row" tabindex="0" data-hsmemo="${r.code}" aria-label="打开 ${esc(r.name)} 备忘录">
        <td class="muted nw">${r.idx}</td><td class="code">${r.code}</td>
        <td><span class="nm">${esc(r.name).replace(/ - /g, "&#8209;")}</span>${r.internet ? `<span class="tag std">互联网平台</span>` : ""}</td>
        <td class="nw">${esc(r.industry)}</td><td>${esc(r.period)}</td><td>${labelTag(r.label)}</td>
        ${HS_VERDICTS.map((v) => `<td class="num cnt ${r.counts[v] ? "c-" + v : "zero"}">${r.counts[v]}</td>`).join("")}
        <td class="num">${esc(r.close)}</td>${w ? `<td>${esc(r.mcap)}</td><td>${esc(r.multiple)}</td>` : ""}</tr>
      ${w ? "" : `<tr class="hs-valrow" data-hsmemo="${r.code}"><td></td><td colspan="${ncol - 1}"><span class="vk">市值</span><span>${esc(r.mcap)}</span><span class="vk">估值倍数</span><span>${esc(r.multiple)}</span></td></tr>`}
      <tr class="hs-sumrow" data-hsmemo="${r.code}"><td></td><td colspan="${ncol - 1}">${esc(r.summary)}</td></tr>`).join("")
      : `<tr><td colspan="${ncol}" class="empty">没有符合条件的公司。可以清除筛选后重试。</td></tr>`;
  };
  ["#hs-ind", "#hs-label", "#hs-net"].forEach((sel) => $(sel).addEventListener("change", apply));
  $("#hs-q").addEventListener("input", apply);
  let lastW = wideCols();
  window.onresize = () => { if (S.view === "hs" && wideCols() !== lastW) { lastW = wideCols(); apply(); } };
  $("#hs-reset").onclick = () => { $("#hs-ind").value = ""; $("#hs-label").value = ""; $("#hs-net").checked = false; $("#hs-q").value = ""; apply(); };
  document.querySelectorAll(".lchip").forEach((b) => b.onclick = () => { $("#hs-label").value = $("#hs-label").value === b.dataset.hslabel ? "" : b.dataset.hslabel; apply(); });
  apply();
}

/* ---------------- 公司备忘录 ---------------- */
function backToOverview() {
  let h = HS.lastOverview;
  try { h = h || sessionStorage.getItem("hs_overview"); } catch (e) { /* 忽略 */ }
  return h || "#/hs";
}
async function renderMemo(code) {
  HS.cits = [];
  const m = await api(`/api/hstech/memo/${code}`);
  HS.memo = m;
  const counts = HS_VERDICTS.map((v) => `<span class="tot sm">${vTag(v)}<b>${m.counted[v]}</b></span>`).join("");
  $("#head").innerHTML = `
    <div class="hs-crumb"><a href="${backToOverview()}" id="hs-back">返回覆盖总览</a>
      <span class="spacer"></span>
      ${m.prev_code ? `<a href="#/memo/${m.prev_code}">上一家</a>` : ""}${m.next_code ? `<a href="#/memo/${m.next_code}">下一家</a>` : ""}</div>
    <div class="row1"><h2>${esc(m.title.replace(/二级市场一页投资备忘录$/, "").trim())}</h2>${labelTag(m.label)}
      <span class="spacer"></span><a class="btn" href="${U(`/api/hstech/memo/${m.code}/export`)}" download="${esc(m.file)}">导出备忘录（Markdown）</a></div>
    <div class="hs-meta">
      <span>指数行业：${esc(m.industry)}</span><span>本期报告期：<b>${esc(m.period)}</b></span>
      ${m.internet ? `<span class="tag std">互联网平台</span>` : ""}
      <span class="tots inline">${counts}</span>
    </div>
    <p class="hs-disc">${HS_DISCLAIMER}数据截至 2026-12-13。</p>
    <nav class="hs-secnav" aria-label="章节">${m.sections.map((s, i) => `<a href="#sec-${s.key}" data-hssec="${s.key}">${i + 1}. ${esc(HS_SECTIONS[s.key] || s.title)}</a>`).join("")}</nav>`;
  const sec = (key) => m.sections.find((s) => s.key === key);
  const block = (key, inner) => {
    const s = sec(key), n = m.sections.indexOf(s) + 1;
    return `<section class="hs-sec" id="sec-${key}"><h3>${n}. ${esc(s.title)}</h3>${inner}</section>`;
  };
  // 1 结论
  const concl = block("conclusion", `<div class="hs-concl">${labelTag(m.label)}<div>${hsMd(sec("conclusion").md, "结论")}</div></div>
    <p class="hs-period">${esc(m.period_line)}</p>`);
  // 2 投资逻辑
  const thesis = block("thesis", `${m.context_note ? `<p class="hs-ctx">${esc(m.context_note)}</p>` : ""}<div class="md">${hsMd(sec("thesis").md, "投资逻辑")}</div>`);
  // 3 核对表
  const rows = m.check_rows.map((r) => {
    const x = m.cross_refs[r.id];
    return `<tr class="${r.hard ? "" : "side"}">
      <td class="c0">${r.hard ? `<span class="hid">${esc(r.id)}</span> ${hsInline(r.name, "")}` : `${hsInline(r.hyp_cell, "")}<div><span class="tag std">旁注，不计入五条</span></div>`}</td>
      <td>${r.verdict ? vTag(r.verdict) : ""}</td>
      <td>${hsInline(r.cond_md, "本期 " + r.cond_md, (r.name || "").replace(/[\d.%％+\-−≥≤<>]/g, " "))}${x ? `<div class="xref"><b>工作台核对卡的不同结论</b>：${esc(x.text)} <a href="#/${x.card}/check">打开美的核对卡</a></div>` : ""}</td>
      <td>${hsInline(r.prev_md, "上期 " + r.prev_md, (r.name || "").replace(/[\d.%％+\-−≥≤<>]/g, " "))}</td></tr>`;
  }).join("");
  const check = block("check", `
    <p class="hs-legend">${vTag("符合预期")} 本期高于条件，或仍为正　${vTag("不及预期")} 本期低于条件，或已经转负　${vTag("显著不及预期")} 差到触发了更差的那一条　${vTag("暂无法验证")} 公告没有给出所需数字</p>
    <div class="tblwrap"><table class="mdt hs-check"><colgroup><col style="width:16%"><col style="width:14%"><col><col style="width:18%"></colgroup>
      <thead><tr><th>假设</th><th>本期判断</th><th>与事前假设的对照</th><th>上期</th></tr></thead><tbody>${rows}</tbody></table></div>
    ${m.check_other_md ? `<div class="md">${hsMd(m.check_other_md, "本期")}</div>` : ""}`);
  // 4 经营指标
  const ops = block("ops", `<div class="md ops">${hsMd(sec("ops").md, "本期")}</div>`);
  // 5 估值
  const v = m.valuation;
  const val = block("valuation", `
    <div class="valcards">
      <div><span>收盘价（2026-12-11）</span><b>${esc(m.close)}</b></div>
      <div><span>市值</span><b>${esc(m.mcap)}</b></div>
      <div><span>估值倍数</span><b>${esc(m.multiple)}</b></div>
    </div>
    <div class="md">${hsMd(v.main_md, "估值")}</div>
    ${v.detail_md ? `<details class="valdetail"><summary>估值计算依据（${v.n_detail} 项，默认收起）</summary><div class="md">${hsMd(v.detail_md, "估值")}</div></details>` : ""}`);
  const cat = block("catalysts", `<div class="md">${hsMd(sec("catalysts").md, "本期")}</div>`);
  const nxt = block("next", `<div class="md">${hsMd(sec("next").md, "本期")}</div>`);
  const roleName = { current: "本期公告（推断）", previous: "上期公告（推断）", annual: "年度公告（推断）" };
  const srcs = block("sources", `<ul class="srclist">${m.sources.map((s) => `<li>
      ${s.role ? `<span class="tag std">${roleName[s.role]}</span>` : ""}${s.secondary ? `<span class="tag sec">二手来源</span>` : ""}${s.fetch_status === "ok" ? `<span class="tag calc">已收录，可打开引用页</span>` : ""}${s.fetch_status === "failed" ? `<span class="tag sec">PDF 未能下载</span>` : ""}${s.fetch_status === "no_link" ? `<span class="tag sec">没有链接</span>` : ""}
      ${hsInline(s.text, "")}</li>`).join("")}</ul>
    <div class="md">${hsMd(sec("sources").md.split("\n").filter((l) => !l.startsWith("- ")).join("\n"), "")}</div>
    <p class="meta-line">「本期／上期／年度」是按文件标题推断的对应关系，用于在点击「PDF 第 N 页」时定位文件；备忘录正文多数只写页码、未写文件名。</p>`);
  $("#body").innerHTML = `<article class="hs-memo">${concl}${thesis}${check}${ops}${val}${cat}${nxt}${srcs}</article>`;
}

/* ---------------- 备忘录引用 → 原文查看器 ---------------- */
function hsResolve(m, cit) {
  const s = m.sources, by = (role) => s.find((x) => x.role === role);
  const t = cit.raw + " " + (cit.ctx || "").slice(0, 200);
  let src = null, reason = "";
  const kw = [[/经营更新|最新经营情况|經營更新/, /最新经营情况|经营更新|經營更新/], [/第二季度|第二季|Q2/, /第二季度|第二季/], [/第三季度|第三季|Q3/, /第三季度|第三季/], [/六月底/, /六月底|六月/], [/九个月|九個月/, /九个月|九個月/], [/月报表|月報表|證券變動|股本变动|股本變動/, /月报表|月報表|證券變動|股本/], [/翌日披露/, /翌日披露/],
    [/中期財務報表|中期财务报表/, /中期財務報表|中期财务报表/], [/中期報告|中期报告/, /中期報告|中期报告/], [/演示|Presentation/, /Presentation|演示/]];
  for (const [a, b] of kw) if (a.test(cit.raw)) {
    src = s.find((x) => b.test(x.title));
    // 同一家同时有「月报表」和「股本变动」时，按引用点名的那一种选文件
    if (b.source === /月报表|月報表|證券變動|股本/.source) {
      if (/月报表|月報表/.test(cit.raw)) src = s.find((x) => /月报表|月報表/.test(x.title)) || src;
      else if (/股本变动|股本變動/.test(cit.raw)) src = s.find((x) => /股本变动|股本變動/.test(x.title)) || src;
    }
    if (src) { reason = "引用文字点名了这份文件"; break; }
  }
  if (!src && /本期/.test(cit.raw)) { src = by("current"); reason = "引用写明「本期」"; }
  if (!src && /上期/.test(cit.raw)) { src = by("previous"); reason = "引用写明「上期」"; }
  if (!src && /中期/.test(cit.raw)) { src = m.period_kind === "h1" ? by("current") : by("previous"); reason = "引用写明「中期」"; }
  if (!src && /年度|年报|年報|全年/.test(cit.raw)) { src = by("annual") || by("previous"); reason = "引用写明年度文件"; }
  if (!src) {
    // 估值明细常写成「（公司 文件名，PDF 第 N 页）」：用上下文中出现的文件名匹配
    for (const x of s) {
      const key = x.title.replace(/（.*$/, "").replace(/^\S+\s/, "").slice(0, 10);
      if (key.length >= 6 && t.includes(key)) { src = x; reason = "上下文写明了文件名"; break; }
    }
  }
  if (!src && /^上期/.test(cit.ctx || "")) { src = by("previous"); reason = "出现在「上期结论」列"; }
  if (!src) { src = by("current") || s[0]; reason = "未写明文件，按本期公告推断"; }
  return { src, reason };
}
async function openHsCite(k, preferPage) {
  const cit = HS.cits[k], m = HS.memo;
  if (!cit || !m) return;
  const { src, reason } = hsResolve(m, cit);
  $("#viewer").classList.add("open");
  const vhead = $("#vhead"), vscroll = $("#vscroll"), foot = $("#vfoot");
  const pageList = (cit.pages && cit.pages.length) ? cit.pages.slice() : (cit.page ? [cit.page] : []);
  const pageTxt = pageList.length
    ? (pageList.length === 1 ? ('PDF 第 ' + pageList[0] + ' 页')
      : (pageList.length === 2 && pageList[1] === pageList[0] + 1
          ? ('PDF 第 ' + pageList[0] + '–' + pageList[1] + ' 页')
          : ('PDF 第 ' + pageList.join('、') + ' 页')))
    : '备忘录未写页码';
  const srcLine = src
    ? (esc(src.title) + (src.url ? (' <a href="' + esc(src.url) + '" target="_blank" rel="noopener">打开公告原文</a>') : ''))
    : '备忘录未列出可对应的文件';
  const multiNav = pageList.length > 1
    ? ('<button class="btn small" id="vprev" title="上一出处页">上一页</button>' +
       '<button class="btn small" id="vnext" title="下一出处页">下一页</button>')
    : '';
  vhead.innerHTML = '<div class="vt">' + (src ? esc(src.title) : '出处说明') + '</div>' +
    '<div class="vs"><span id="vpagelabel">' + pageTxt + '</span>' + (src && src.secondary ? '<span class="tag sec">二手来源</span>' : '') +
    '<span class="vnav">' + multiNav + '<button class="btn small vclose" id="vclose">关闭</button></span></div>';
  $("#vclose").onclick = () => $("#viewer").classList.remove("open");
  foot.hidden = false;
  const footBase = '<div class="fx">备忘录原文：</div><div class="snip">' + esc(cit.raw) + '</div>' +
    '<div class="fx">对应文件：' + srcLine + '</div><div class="fx">对应依据：' + esc(reason) + '</div>';
  let info = null;
  const q = cit.snippet || '';
  const around = cit.around || '';
  async function locatePage(pg) {
    return api('/api/hstech/locate?doc_id=' + encodeURIComponent(src.local_doc_id) +
      '&page=' + (pg || 0) + '&q=' + encodeURIComponent(q) + '&around=' + encodeURIComponent(around));
  }
  try {
    if (src && src.local_doc_id && !cit.page && cit.snippet) {
      info = await locatePage(0);
      if (info.page) {
        $("#vpagelabel").textContent = "备忘录未写页码；系统在该文件中找到含这些短句的 PDF 第 " + info.page + " 页";
      }
    }
  } catch (e) { info = null; }
  try {
    if (src && src.local_doc_id && (pageList.length || q) && !info) {
      if (pageList.length > 1) {
        const preferred = preferPage && pageList.includes(preferPage) ? preferPage : null;
        if (preferred) {
          try { info = await locatePage(preferred); } catch (e) { info = null; }
        } else {
          let best = null, bestScore = -1;
          for (const pg of pageList) {
            let one = null;
            try { one = await locatePage(pg); } catch (e) { one = null; }
            if (!one || !one.page) continue;
            const score = (one.found || []).length;
            if (score > bestScore) { best = one; bestScore = score; }
          }
          info = best;
        }
      } else {
        info = await locatePage(pageList[0] || cit.page || 0);
      }
    }
  } catch (e) { info = null; }
  function bindMultiNav(currentPage) {
    if (pageList.length <= 1) return;
    const idx = Math.max(0, pageList.indexOf(currentPage));
    const prev = $("#vprev"), next = $("#vnext");
    if (prev) {
      prev.disabled = idx <= 0;
      prev.onclick = () => { if (idx > 0) openHsCite(k, pageList[idx - 1]); };
    }
    if (next) {
      next.disabled = idx >= pageList.length - 1;
      next.onclick = () => { if (idx < pageList.length - 1) openHsCite(k, pageList[idx + 1]); };
    }
    const label = pageList.length === 2 && pageList[1] === pageList[0] + 1
      ? ('PDF 第 ' + pageList[0] + '–' + pageList[1] + ' 页（正打开第 ' + currentPage + ' 页）')
      : ('PDF 第 ' + pageList.join('、') + ' 页（正打开第 ' + currentPage + ' 页）');
    const el = $("#vpagelabel"); if (el) el.textContent = label;
  }
  if (src && src.local_doc_id && info && info.page && info.width) {
    const pgNo = info.page;
    const rects = (info.rects || []).map((r) =>
      '<div class="hl" style="left:' + ((r[0] / info.width) * 100) + '%;top:' + ((r[1] / info.height) * 100) +
      '%;width:' + (((r[2] - r[0]) / info.width) * 100) + '%;height:' + (((r[3] - r[1]) / info.height) * 100) + '%"></div>'
    ).join('');
    vscroll.innerHTML = '<div class="pagewrap" id="pagewrap"><img src="' + U('/api/page/' + encodeURIComponent(src.local_doc_id) + '/' + pgNo + '.png') +
      '" onerror="this.replaceWith(Object.assign(document.createElement(\'p\'),{className:\'vempty\',textContent:\'这一页的图像没有收录。请用「打开公告原文」查看原文件。\'}))" alt="' +
      esc(src.title) + ' 第 ' + pgNo + ' 页">' + rects + '</div>';
    const img = $("#pagewrap img");
    img.onload = () => { const h = $("#pagewrap .hl"); if (h) h.scrollIntoView({ block: "center", behavior: "smooth" }); };
    const nFound = (info.found || []).length;
    const status = nFound
      ? (q ? ('已在该页原文中找到这段短句并高亮（' + nFound + ' 处）。' + (info.searched ? '页码由系统在文件中查找得出，备忘录原文没有写页码。' : ''))
        : ('已按这句话里的数字，在该页标出对应位置（' + nFound + ' 处）。'))
      : (q ? '在该页原文中没有找到这段短句，因此不做高亮；请对照页面人工核对。'
        : '这句话里的数字在该页对不上，因此不做高亮。');
    const multiNote = pageList.length > 1
      ? (' 多页引用共 ' + pageList.length + ' 页；当前打开含核对数字的第 ' + pgNo + ' 页，可用「上一页／下一页」切换。')
      : '';
    foot.innerHTML = footBase + '<div class="fx ' + ((info.found || []).length ? 'check-ok' : 'check-bad') + '">' + status + multiNote + '</div>';
    bindMultiNav(pgNo);
  } else {
    let title, body;
    if (!src) {
      title = '无法对应到具体文件';
      body = '这处引用对不上备忘录「材料来源」里的某一份文件，因此不打开页面，也不猜测是哪一份。';
    } else if (src.fetch_status === 'no_link') {
      title = '这份材料没有链接';
      body = '备忘录列出了材料名称，但没有给出可以下载的地址，因此打不开 PDF。';
    } else if (src.fetch_status === 'failed') {
      title = '没有取得 PDF';
      body = '下载没有得到可用的 PDF（' + (src.fetch_error || '失败') + '）。不猜测页码，请用原链接核对。';
    } else if (src.local_doc_id && !cit.page) {
      title = '无法定位页面';
      body = '备忘录这处引用没有写页码，在文件里也没有找到这些短句，因此不打开页面、不做高亮。';
    } else if (src.local_doc_id) {
      title = '这一页打不开';
      body = '文件已收录，但这一页的图像不在库里，也不在页码范围内。不另猜一页。';
    } else {
      title = '无法打开这一页';
      body = '这处引用目前对不上可以打开的 PDF 页面。';
    }
    vscroll.innerHTML = '<div class="srccard"><h3>' + title + '</h3><p>' + body + '</p>' +
      '<dl><dt>文件</dt><dd>' + srcLine + '</dd><dt>页码</dt><dd>' + pageTxt + '</dd>' +
      '<dt>原文短句</dt><dd>' + (cit.snippet ? ('「' + esc(cit.snippet) + '」') : '备忘录在这里只写了页码，没有引原文短句') + '</dd></dl>' +
      '<p class="meta-line">页码和文件名只采用备忘录原文写明的内容。</p></div>';
    foot.innerHTML = footBase;
    if (pageList.length > 1 && src && src.local_doc_id) bindMultiNav(pageList[0]);
  }
}
document.addEventListener("click", (e) => {
  const c = e.target.closest("[data-hscit]");
  if (c) { e.preventDefault(); openHsCite(+c.dataset.hscit); return; }
  const r = e.target.closest("[data-hsmemo]");
  if (r && !e.target.closest("a,button,input,select")) { location.hash = "#/memo/" + r.dataset.hsmemo; return; }
  const sn = e.target.closest("[data-hssec]");
  if (sn) { e.preventDefault(); const el = document.getElementById("sec-" + sn.dataset.hssec); if (el) el.scrollIntoView({ behavior: "smooth", block: "start" }); }
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter") { const r = e.target.closest && e.target.closest("tr[data-hsmemo]"); if (r) location.hash = "#/memo/" + r.dataset.hsmemo; }
});
