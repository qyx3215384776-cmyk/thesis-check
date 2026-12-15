/* 在线静态版的数据垫片（只在 GitHub Pages 构建中加载）。
   原来发给 Python 服务的请求，改为读取构建时预先生成的 JSON 文件；
   复核记录保存在本浏览器（localStorage）；需要实时运行的操作返回明确的提示。 */
"use strict";
window.STATIC = true;
(() => {
  const realFetch = window.fetch.bind(window);
  let manifest = null, docs = null, memoFiles = null;
  const ready = realFetch("data/manifest.json").then((r) => r.json()).then((m) => {
    manifest = m.api; docs = m.docs; memoFiles = m.memo_files;
  });
  const RKEY = "thesischeck_reviews_v1";
  const loadReviews = () => { try { return JSON.parse(localStorage.getItem(RKEY) || "{}"); } catch (e) { return {}; } };
  const saveReviews = (r) => { try { localStorage.setItem(RKEY, JSON.stringify(r)); } catch (e) { /* 存储不可用时只在本页生效 */ } };
  const json = (obj, status = 200) => new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json" } });
  const unsupported = () => json({ detail: "在线静态版不支持这个操作：上传、新建与保存逻辑卡、全文搜索需要在本地运行完整版（见 README）。" }, 400);
  const now = () => { const d = new Date(), p = (x) => String(x).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`; };

  window.U = (path) => {
    let m;
    if ((m = path.match(/^\/api\/page\/([^/]+)\/(\d+)\.png$/))) return `data/pages/${decodeURIComponent(m[1])}_${m[2]}.png`;
    if ((m = path.match(/^\/files\/([^/#?]+)/))) return `files/${m[1]}.pdf`;
    if ((m = path.match(/^\/api\/hstech\/memo\/(\d+)\/export$/))) return memoFiles && memoFiles[m[1]] ? `memos/${memoFiles[m[1]]}` : "#";
    return path;
  };

  async function fromManifest(key) {
    const f = manifest[key];
    if (!f) return null;
    return (await realFetch("data/api/" + f)).json();
  }

  window.fetch = async (input, opts = {}) => {
    const url = typeof input === "string" ? input : input.url;
    if (!url.startsWith("/api/")) return realFetch(input, opts);
    await ready;
    const key = decodeURIComponent(url);
    const method = (opts.method || "GET").toUpperCase();
    let m;
    if (method === "POST" && (m = key.match(/^\/api\/review\/([^/]+)\/([^/]+)\/([^/?]+)$/))) {
      const [, card, period, hid] = m;
      const data = JSON.parse(opts.body || "{}");
      if (![undefined, null, "", "符合预期", "不及预期", "显著不及预期", "暂无法验证"].includes(data.verdict_override)) return json({ ok: false, error: "结论只能是四种之一" }, 400);
      const all = loadReviews();
      const cur = ((all[card] = all[card] || {})[period] = all[card][period] || {})[hid] || {};
      const next = { ...cur };
      for (const k of ["checked", "verdict_override", "note"]) if (k in data) next[k] = data[k];
      next.updated_at = now();
      all[card][period][hid] = next;
      saveReviews(all);
      return json({ ok: true, review: next });
    }
    if (method !== "GET") return unsupported();
    if (key.includes("/search?")) return unsupported();
    if ((m = key.match(/^\/api\/checklist\/([^/?]+)/))) {
      const data = await fromManifest(key);
      if (!data) return json({ detail: "没有预先生成这一页" }, 404);
      const rv = ((loadReviews()[m[1]] || {})[data.period]) || {};
      for (const row of data.rows) row.review = rv[row.hyp.id] || {};
      return json(data);
    }
    if ((m = key.match(/^\/api\/cite\?doc_id=([^&]+)&page=(\d+)&start=(\d+)&end=(\d+)/))) {
      const data = await fromManifest(key);
      if (data) return json(data);
      const d = docs[m[1]];
      if (!d) return json({ detail: "没有这份材料" }, 404);
      const page = +m[2], off = d.page_label_offset;
      return json({ rects: [], width: 1, height: 1, doc_id: m[1], page, n_pages: d.n_pages, doc_title: d.title,
        page_label: `PDF 第 ${page} 页` + (off ? `（印刷页 ${page + off}）` : ""), source_type: d.source_type, page_note: d.page_note });
    }
    const data = await fromManifest(key);
    if (data) return json(data);
    if (key.startsWith("/api/hstech/locate")) {
      // 精确键缺失时：若请求带了页码，仍打开该页（不做高亮）。避免构建时 around 与前端不一致或
      // Playwright 漏点导致整页打不开；缺图时由 img onerror 提示。
      let doc = null, page = 0;
      for (const part of key.split("?")[1]?.split("&") || []) {
        const [n, ...rest] = part.split("=");
        const v = rest.join("=");
        if (n === "doc_id") doc = decodeURIComponent(v || "");
        if (n === "page") page = +(v || 0);
      }
      if (doc && page > 0) {
        const d = docs[doc] || {};
        return json({ doc_id: doc, page, rects: [], found: [], tried: [], searched: false,
          width: 1, height: 1, n_pages: d.n_pages || page, doc_title: d.title || "" });
      }
      return json({ page: null, rects: [], found: [], tried: [], searched: true });
    }
    return json({ detail: "在线静态版没有预先生成这项数据，请在本地运行完整版。" }, 404);
  };

  // 复核记录导出：用预先生成的核对结果，合并本浏览器里的复核记录后在本地生成文件
  const ST = { pass: "满足", fail: "不满足", missing: "数据没提到", incompatible: "口径不可比", na: "不适用", neutral: "无相关表态", error: "表达式错误" };
  function toMd(data) {
    const m = data.meta, L = [`# 投资逻辑复核记录：${m.card}`, ""];
    if (m.simulated) L.push(`> **${m.disclaimer}**`, "");
    L.push(`- 本期：${m.period}；上期：${m.prev_period}`, `- 生成时间：${m.generated_at}；引擎版本：${m.engine_version}（在线静态版，核对结果为预先生成）`,
      `- ${m.model_usage}`, `- 结论分布：` + Object.entries(m.summary).map(([k, v]) => `${k} ${v}`).join("，"), `- 已核对：${m.reviewed} / ${m.total}`, "");
    for (const r of data.records) {
      L.push(`## ${r.hyp_id} ${r.title}`, "", `**假设**：${r.statement}`, "", `**判断口径**：${r.caliber}`, "",
        "| 系统结论 | 分析师结论 | 已核对 | 复核时间 |", "|---|---|---|---|",
        `| ${r.engine_verdict} | ${r.analyst_verdict || "（沿用系统结论）"} | ${r.checked ? "是" : "否"} | ${r.reviewed_at || "—"} |`, "",
        `系统理由：${r.engine_reason}`, "");
      if (r.note) L.push(`分析师备注：${r.note}`, "");
      L.push("条件逐项：");
      for (const c of r.conditions) L.push(`- [${ST[c.status] || c.status}] ${c.label}：${c.explain}`);
      if (r.signals.length) L.push("", "提示信号：", ...r.signals.map((s) => `- ${s}`));
      if (r.citations.length) {
        L.push("", "原文引用：");
        for (const c of r.citations) L.push(`- ${c.metric}${c.estimated ? "（推算）" : c.derived ? "（代码计算）" : ""}：${c.summary} —— ${c.doc}，${c.page}：「${c.snippet}」`);
      }
      if (r.counter_evidence.length) {
        L.push("", "反方证据：");
        for (const x of r.counter_evidence) L.push(x.doc ? `- [${x.strength}] ${x.doc}，${x.page}：「${x.snippet}」` : `- [${x.strength}] ${x.explain}`);
      }
      L.push("");
    }
    const names = { guidance: "指引变化", basis: "口径变化", new_risks: "新出现的风险", persistent_risks: "持续的风险", omissions: "上期提过、本期没再提" };
    L.push("## 本季变化清单", "");
    for (const [k, v] of Object.entries(data.changes)) {
      L.push(`### ${names[k] || k}`);
      if (!v.length) L.push("- （无）");
      for (const it of v) L.push(`- **${it.title}**：${it.detail}${it.cites.length ? `（${it.cites.join("；")}）` : ""}`);
      L.push("");
    }
    L.push("## 材料", "", ...data.docs.map((d) => `- ${d.title}（${d.type}，${d.standard}）${d.url || ""}`));
    return L.join("\n") + "\n";
  }
  function download(name, text, type) {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([text], { type }));
    a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  document.addEventListener("click", async (e) => {
    const a = e.target.closest('a[href^="/api/export/"]');
    if (!a) return;
    e.preventDefault();
    const u = new URL(a.getAttribute("href"), location.origin);
    const card = u.pathname.split("/").pop(), period = u.searchParams.get("period"), fmt = u.searchParams.get("fmt") || "md";
    const res = await window.fetch(`/api/export/${card}?period=${period}&fmt=json`);
    const data = await res.json();
    const rv = ((loadReviews()[card] || {})[period]) || {};
    for (const r of data.records) {
      const x = rv[r.hyp_id] || {};
      r.analyst_verdict = x.verdict_override || null; r.final_verdict = x.verdict_override || r.engine_verdict;
      r.checked = !!x.checked; r.note = x.note || ""; r.reviewed_at = x.updated_at || null;
    }
    data.meta.reviewed = data.records.filter((r) => r.checked).length;
    data.meta.generated_at = now();
    const base = `复核记录_${card}_${period}`;
    if (fmt === "json") download(base + ".json", JSON.stringify(data, null, 2), "application/json");
    else download(base + ".md", toMd(data), "text/markdown");
  }, true);
})();
