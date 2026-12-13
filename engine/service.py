"""服务层：把事实库、核对引擎、证据、变化清单、复核记录组织成界面需要的数据。"""
import copy
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import threading

import pymupdf

from .changes import change_list
from .convert import convert_html_file, convert_text_file
from .docindex import get_index
from .evidence import evidence_for
from .facts import (ROOT, STATE_DIR, STD_LABEL, UPLOAD_DIR, USER_REG, FactStore, load_registry, period_label,
                    period_sort_key)
from .metrics import METRICS, fmt_field, fmt_value, kind, label
from .rules import evaluate_hypothesis, prev_period_of, validate_expr
from . import llm

ENGINE_VERSION = "1.0.0"
SAMPLE_CARDS = os.path.join(ROOT, "data", "samples", "cards")
USER_CARDS = os.path.join(STATE_DIR, "cards")
REVIEWS = os.path.join(STATE_DIR, "reviews.json")
PAGE_CACHE = os.path.join(ROOT, "data", "cache", "pages")
_LOCK = threading.RLock()


def _now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _read(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


class Workspace:
    def __init__(self):
        os.makedirs(USER_CARDS, exist_ok=True)
        os.makedirs(UPLOAD_DIR, exist_ok=True)
        self.reload()

    # ------------------------------------------------------------ 基础
    def reload(self):
        with _LOCK:
            self.reg = load_registry()
            self.store = FactStore(self.reg)
            self.facts_by_id = {f["id"]: f for f in self.store.facts}
            self._eval_cache = {}

    def doc(self, doc_id):
        return self.store.docs.get(doc_id)

    def cards(self):
        out = {}
        for fn in sorted(os.listdir(SAMPLE_CARDS)):
            if fn.endswith(".json"):
                c = _read(os.path.join(SAMPLE_CARDS, fn), None)
                c["builtin"] = True
                out[c["id"]] = c
        for fn in sorted(os.listdir(USER_CARDS)):
            if fn.endswith(".json"):
                c = _read(os.path.join(USER_CARDS, fn), None)
                c["edited"] = c["id"] in out
                c["builtin"] = out.get(c["id"], {}).get("builtin", False)
                out[c["id"]] = c
        return out

    def card(self, cid):
        c = self.cards().get(cid)
        if not c:
            raise KeyError(cid)
        return c

    def save_card(self, card):
        errors = []
        for h in card.get("hypotheses", []):
            for c in h.get("conditions", []):
                if c.get("type") == "text":
                    continue
                err = validate_expr(c.get("expr", ""))
                if err:
                    errors.append(f"{h.get('id')}·{c.get('label')}：{err}")
        if errors:
            return {"ok": False, "errors": errors}
        if not re.match(r"^[A-Za-z0-9_\-]+$", card.get("id", "")):
            return {"ok": False, "errors": ["卡片 id 只能用字母、数字、下划线和短横线"]}
        card = {k: v for k, v in card.items() if k not in ("builtin", "edited")}
        card["updated_at"] = _now()
        _write(os.path.join(USER_CARDS, card["id"] + ".json"), card)
        self._eval_cache.clear()
        return {"ok": True}

    def reset_card(self, cid):
        p = os.path.join(USER_CARDS, cid + ".json")
        if os.path.exists(p):
            os.remove(p)
        self._eval_cache.clear()

    def companies(self):
        return {cid: {**c, "periods": c["periods"]} for cid, c in self.reg["companies"].items()}

    def periods(self, card):
        return [p for p in self.reg["companies"].get(card["company"], {}).get("periods", []) if not p.endswith("PLAN")]

    # ------------------------------------------------------------ 引用
    def page_label(self, doc_id, page):
        d = self.doc(doc_id) or {}
        off = d.get("page_label_offset")
        s = f"PDF 第 {page} 页"
        if off:
            s += f"（印刷页 {page + off}）"
        return s

    def cite_view(self, cite):
        if not cite:
            return None
        d = self.doc(cite["doc_id"]) or {}
        return {**cite, "doc_title": d.get("title"), "doc_type": d.get("doc_type"),
                "source_type": d.get("source_type"), "page_label": self.page_label(cite["doc_id"], cite["page"]),
                "secondary": str(d.get("source_type", "")).startswith("二手")}

    def cite_rects(self, doc_id, page, start, end):
        d = self.doc(doc_id)
        idx = get_index(d["path"])
        w, h = idx.page_size(page)
        return {"rects": idx.bboxes(page, start, end), "width": w, "height": h}

    def render_page(self, doc_id, page, zoom=2.0):
        d = self.doc(doc_id)
        os.makedirs(PAGE_CACHE, exist_ok=True)
        key = hashlib.sha1(f"{d['path']}|{page}|{zoom}".encode()).hexdigest()[:16]
        out = os.path.join(PAGE_CACHE, f"{doc_id}_{page}_{key}.png")
        if not os.path.exists(out):
            doc = pymupdf.open(d["path"])
            pix = doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
            pix.save(out)
        return out

    def fact_summary(self, f, with_prior=True):
        if f is None:
            return None
        m = f["metric"]
        if f.get("text"):
            main = f"「{f['text']}」"
        else:
            main = fmt_value(m, f["value"])
        parts = [main]
        if f.get("change") is not None and kind(m) in ("price",):
            s = f"同比 {fmt_field(m, 'change', f['change'])}"
            if f.get("yoy") is not None:
                s += f"（{fmt_field(m, 'yoy', f['yoy'])}）"
            parts.append(s)
        elif f.get("yoy") is not None and kind(m) not in ("ratio",):
            parts.append(f"同比 {fmt_field(m, 'yoy', f['yoy'])}")
        if f.get("pp") is not None:
            parts.append(f"同比 {fmt_field(m, 'pp', f['pp'])}")
        if with_prior and f.get("prior") is not None and kind(m) in ("ratio", "price"):
            parts.append(f"上年同期 {fmt_value(m, f['prior'])}")
        return "，".join(parts)

    def fact_view(self, f):
        if f is None:
            return None
        return {
            "id": f["id"], "metric": f["metric"], "label": label(f["metric"]), "period": f["period"],
            "period_label": period_label(self.reg, f["period"]) if not f["period"].endswith("PLAN") else f["period"][:4] + " 年计划",
            "period_type": "单季" if f["period_type"] == "Q" else "年初至今累计",
            "standard": STD_LABEL.get(f["standard"], f["standard"]), "summary": self.fact_summary(f),
            "value": f["value"], "prior": f["prior"], "yoy": f["yoy"], "change": f["change"], "pp": f["pp"],
            "text": f.get("text"), "derived": f["derived"], "estimated": f["estimated"],
            "formula": f.get("formula"), "notes": f["notes"], "checks": f["checks"], "raw": f["raw"],
            "cite": self.cite_view(f["cite"]), "cites": [self.cite_view(c) for c in f.get("cites", [f["cite"]])],
            "inputs": [self.fact_view(self.facts_by_id[i]) for i in f.get("inputs", []) if i in self.facts_by_id],
            "source_type": f.get("source_type"),
        }

    # ------------------------------------------------------------ 核对
    def evaluate(self, card, period, opts=None):
        key = (card["id"], period, json.dumps(card.get("hypotheses"), sort_keys=True, ensure_ascii=False),
               json.dumps(opts or {}, sort_keys=True))
        if key in self._eval_cache:
            return self._eval_cache[key]
        periods = self.periods(card)
        prev = prev_period_of(periods, period)
        res = [evaluate_hypothesis(self.store, h, card["company"], period, prev, opts) for h in card["hypotheses"]]
        self._eval_cache[key] = res
        return res

    def _display(self, card, hyp, period, follow=None):
        """follow：{指标: 准则}，上期值优先取与本期值相同准则的数据，避免把两种口径并排展示。"""
        out = []
        for m in hyp.get("display", []) + hyp.get("related", []):
            pt = "Q" if m.endswith("_q") else None
            if m in ("obm_growth_text", "mgmt_output_target", "deducted_np_note", "plan_output"):
                pt = None
            std = hyp.get("basis", {}).get("standard")
            prefer = (follow or {}).get(m) or hyp.get("basis", {}).get("prefer")
            f, status, reason = self.store.get(card["company"], period, m, standard=None if std == "any" else std,
                                               period_type=pt, prefer=prefer)
            if f is None and status == "incompatible":
                f2, _, _ = self.store.get(card["company"], period, m, period_type=pt)
                out.append({"metric": m, "label": label(m), "status": "reference" if f2 else "incompatible",
                            "reason": reason, "fact": self.fact_view(f2)})
                continue
            out.append({"metric": m, "label": label(m), "status": status if f else "missing",
                        "reason": reason, "related": m in hyp.get("related", []), "fact": self.fact_view(f)})
        return out

    def checklist(self, card_id, period=None):
        card = self.card(card_id)
        periods = self.periods(card)
        period = period or card.get("current_period") or periods[-1]
        prev = prev_period_of(periods, period)
        results = self.evaluate(card, period)
        prev_results = self.evaluate(card, prev) if prev else [None] * len(results)
        reviews = _read(REVIEWS, {}).get(card_id, {}).get(period, {})
        rows = []
        for h, r, pr in zip(card["hypotheses"], results, prev_results):
            ev = evidence_for(self.store, h, r, card["company"], period, prev)
            cur_disp = self._display(card, h, period)
            follow = {d["metric"]: {"中国企业会计准则": "PRC", "国际财务报告准则": "IFRS"}.get(d["fact"]["standard"])
                      for d in cur_disp if d.get("fact")}
            rows.append({
                "hyp": {k: h.get(k) for k in ("id", "title", "statement", "caliber", "where", "refute_note")},
                "result": self._result_view(r),
                "prev_verdict": pr["verdict"] if pr else None,
                "current": cur_disp,
                "previous": self._display(card, h, prev, follow) if prev else [],
                "evidence_counts": {"counter_data": len(ev["counter_data"]), "counter_text": len(ev["counter_text"]),
                                    "support_text": len(ev["support_text"])},
                "review": reviews.get(h["id"], {}),
            })
        summary = {v: sum(1 for x in rows if x["result"]["verdict"] == v) for v in
                   ["被证实", "被削弱", "被推翻", "无法判断"]}
        docs = [self._doc_view(d) for d in self.store.docs_for(card["company"], period)]
        return {"card": self._card_view(card), "period": period, "prev_period": prev,
                "period_label": period_label(self.reg, period),
                "prev_period_label": period_label(self.reg, prev) if prev else None,
                "periods": [{"id": p, "label": period_label(self.reg, p)} for p in periods],
                "rows": rows, "summary": summary, "docs": docs, "llm": llm.provider()}

    def _result_view(self, r):
        rv = copy.deepcopy(r)
        for c in rv["conditions"] + ([rv["refute"]] if rv.get("refute") else []):
            c["facts"] = [self.fact_view(self.facts_by_id[i]) for i in c.get("facts", []) if i in self.facts_by_id]
        for s in rv["signals"]:
            s["facts"] = [self.fact_view(self.facts_by_id[i]) for i in s.get("facts", []) if i in self.facts_by_id]
        rv["facts"] = [self.fact_view(self.facts_by_id[i]) for i in rv.get("facts", []) if i in self.facts_by_id]
        return rv

    def _card_view(self, card):
        return {k: card.get(k) for k in ("id", "title", "company", "simulated", "disclaimer", "written_at",
                                          "core_logic", "kpis", "weaken", "refute", "unknown", "builtin",
                                          "edited", "current_period", "previous_period", "updated_at")} | {
            "company_name": self.reg["companies"].get(card["company"], {}).get("name"),
            "code": self.reg["companies"].get(card["company"], {}).get("code"),
            "hypotheses": card["hypotheses"]}

    def _doc_view(self, d):
        return {k: d.get(k) for k in ("id", "title", "doc_type", "standard", "published", "period", "source_type",
                                       "url", "page_note", "builtin", "company")} | {
            "standard_label": STD_LABEL.get(d.get("standard")) if d.get("standard") else "—",
            "pages": get_index(d["path"]).n_pages if os.path.exists(d["path"]) else 0,
            "period_label": period_label(self.reg, d["period"]),
            "n_facts": sum(1 for f in self.store.facts if f["cite"]["doc_id"] == d["id"] and not f["derived"])}

    # ------------------------------------------------------------ 时间线（跨季度逻辑演变）
    def timeline(self, card_id):
        card = self.card(card_id)
        periods = self.periods(card)
        rows = []
        per_period = {p: self.evaluate(card, p) for p in periods}
        for i, h in enumerate(card["hypotheses"]):
            pts = []
            for p in periods:
                r = per_period[p][i]
                facts = [self.facts_by_id[x] for x in r["facts"] if x in self.facts_by_id]
                main = facts[0] if facts else None
                key_vals = []
                for c in r["conditions"]:
                    if c["status"] in ("pass", "fail"):
                        key_vals.append(("✓ " if c["status"] == "pass" else "✗ ") + c["explain"].lstrip("✓✗ "))
                    elif c["status"] in ("missing", "incompatible"):
                        key_vals.append("— " + c["explain"])
                if r.get("refute") and r["refute"]["status"] == "pass":
                    key_vals.insert(0, "推翻条件命中：" + r["refute"]["label"] + "（" + r["refute"]["explain"].replace("✓ ", "") + "）")
                pts.append({"period": p, "period_label": period_label(self.reg, p), "verdict": r["verdict"],
                            "reason": r["reason"], "gap_kind": r["gap_kind"], "details": key_vals,
                            "signals": [s["label"] for s in r["signals"]],
                            "cite": self.cite_view(main["cite"]) if main else None,
                            "docs": [{"id": d["id"], "title": d["title"], "doc_type": d["doc_type"]}
                                     for d in self.store.docs_for(card["company"], p)]})
            changes = sum(1 for a, b in zip(pts, pts[1:]) if a["verdict"] != b["verdict"])
            rows.append({"hyp": {"id": h["id"], "title": h["title"], "statement": h["statement"]},
                         "points": pts, "n_changes": changes})
        return {"card": self._card_view(card), "periods": [{"id": p, "label": period_label(self.reg, p)} for p in periods],
                "rows": rows,
                "note": "时间线把同一条假设按卡片口径套用到已有各期材料上（含逻辑卡写成之前的期间，属于回溯检验）。"
                        "各期主报告的会计准则不同，系统只在同一准则内比较；口径不可比时标为「无法判断」。"}

    # ------------------------------------------------------------ 证据、变化清单
    def evidence(self, card_id, hyp_id, period=None):
        card = self.card(card_id)
        periods = self.periods(card)
        period = period or card.get("current_period") or periods[-1]
        prev = prev_period_of(periods, period)
        h = next(x for x in card["hypotheses"] if x["id"] == hyp_id)
        r = evaluate_hypothesis(self.store, h, card["company"], period, prev)
        ev = evidence_for(self.store, h, r, card["company"], period, prev)
        for x in ev["counter_data"]:
            x["facts"] = [self.fact_view(self.facts_by_id[i]) for i in x["facts"] if i in self.facts_by_id]
        for k in ("counter_text", "support_text"):
            for x in ev[k]:
                x["cite"] = self.cite_view(x["cite"])
                x["period_label"] = period_label(self.reg, x["period"])
        return {"hyp": {"id": h["id"], "title": h["title"], "statement": h["statement"]}, "verdict": r["verdict"],
                "period": period, "prev_period": prev, **ev}

    def changes(self, card_id, period=None):
        card = self.card(card_id)
        periods = self.periods(card)
        period = period or card.get("current_period") or periods[-1]
        prev = prev_period_of(periods, period)
        cl = change_list(self.store, card, card["company"], period, prev)
        for k, items in cl.items():
            for it in items:
                it["cites"] = [self.cite_view(c) for c in it.get("cites", []) if c]
        return {"period": period, "prev_period": prev, "period_label": period_label(self.reg, period),
                "prev_period_label": period_label(self.reg, prev) if prev else None, **cl}

    # ------------------------------------------------------------ 复核
    def set_review(self, card_id, period, hyp_id, data):
        with _LOCK:
            allr = _read(REVIEWS, {})
            cur = allr.setdefault(card_id, {}).setdefault(period, {}).get(hyp_id, {})
            hist = cur.get("history", [])
            new = {**cur}
            for k in ("checked", "verdict_override", "note"):
                if k in data:
                    new[k] = data[k]
            if data.get("verdict_override") not in (None, "", "被证实", "被削弱", "被推翻", "无法判断"):
                return {"ok": False, "error": "结论只能是四种之一"}
            new["updated_at"] = _now()
            hist.append({"at": new["updated_at"], **{k: data[k] for k in ("checked", "verdict_override", "note") if k in data}})
            new["history"] = hist[-50:]
            allr[card_id][period][hyp_id] = new
            _write(REVIEWS, allr)
            return {"ok": True, "review": new}

    def export(self, card_id, period=None, fmt="md"):
        cl = self.checklist(card_id, period)
        ch = self.changes(card_id, cl["period"])
        card = cl["card"]
        records = []
        for row in cl["rows"]:
            r, h, rv = row["result"], row["hyp"], row["review"]
            ev = self.evidence(card_id, h["id"], cl["period"])
            cites = []
            for f in r["facts"]:
                for c in f["cites"]:
                    cites.append({"metric": f["label"], "summary": f["summary"], "derived": f["derived"],
                                  "estimated": f["estimated"], "formula": f.get("formula"),
                                  "doc": c["doc_title"], "page": c["page_label"],
                                  "snippet": re.sub(r"\s+", " ", c["snippet"])[:160]})
            records.append({
                "hyp_id": h["id"], "title": h["title"], "statement": h["statement"], "caliber": h["caliber"],
                "engine_verdict": r["verdict"], "engine_reason": r["reason"],
                "analyst_verdict": rv.get("verdict_override") or None,
                "final_verdict": rv.get("verdict_override") or r["verdict"],
                "checked": bool(rv.get("checked")), "note": rv.get("note", ""), "reviewed_at": rv.get("updated_at"),
                "conditions": [{"label": c["label"], "status": c["status"], "explain": c["explain"]} for c in r["conditions"]],
                "signals": [s["label"] for s in r["signals"]],
                "citations": cites,
                "counter_evidence": [{"explain": x["explain"], "strength": x["strength"]} for x in ev["counter_data"]] +
                                    [{"doc": x["cite"]["doc_title"], "page": x["cite"]["page_label"],
                                      "snippet": re.sub(r"\s+", " ", x["cite"]["snippet"])[:160], "strength": "候选（需人工判读）"}
                                     for x in ev["counter_text"][:3]],
            })
        meta = {"card": card["title"], "card_id": card["id"], "simulated": card.get("simulated"),
                "disclaimer": card.get("disclaimer"), "period": cl["period_label"], "prev_period": cl["prev_period_label"],
                "generated_at": _now(), "engine_version": ENGINE_VERSION,
                "model_usage": "核对与算术由规则代码完成；未使用大模型生成结论或数字",
                "summary": cl["summary"],
                "reviewed": sum(1 for x in records if x["checked"]), "total": len(records)}
        data = {"meta": meta, "records": records,
                "changes": {k: [{"title": it["title"], "detail": it["detail"],
                                 "cites": [f"{c['doc_title']} {c['page_label']}" for c in it["cites"]]} for it in v]
                            for k, v in ch.items() if isinstance(v, list)},
                "docs": [{"title": d["title"], "type": d["doc_type"], "standard": d["standard_label"], "url": d["url"]}
                         for d in cl["docs"]]}
        if fmt == "json":
            return json.dumps(data, ensure_ascii=False, indent=2)
        return self._export_md(data)

    def _export_md(self, data):
        m = data["meta"]
        L = [f"# 投资逻辑复核记录：{m['card']}", ""]
        if m.get("simulated"):
            L += [f"> **{m['disclaimer']}**", ""]
        L += [f"- 本期：{m['period']}；上期：{m['prev_period']}",
              f"- 生成时间：{m['generated_at']}；引擎版本：{m['engine_version']}",
              f"- {m['model_usage']}",
              f"- 结论分布：" + "，".join(f"{k} {v}" for k, v in m["summary"].items()),
              f"- 已核对：{m['reviewed']} / {m['total']}", ""]
        for r in data["records"]:
            L += [f"## {r['hyp_id']} {r['title']}", "", f"**假设**：{r['statement']}", "",
                  f"**判断口径**：{r['caliber']}", "",
                  f"| 系统结论 | 分析师结论 | 已核对 | 复核时间 |", "|---|---|---|---|",
                  f"| {r['engine_verdict']} | {r['analyst_verdict'] or '（沿用系统结论）'} | {'是' if r['checked'] else '否'} | {r['reviewed_at'] or '—'} |", "",
                  f"系统理由：{r['engine_reason']}", ""]
            if r["note"]:
                L += [f"分析师备注：{r['note']}", ""]
            L += ["条件逐项："]
            st = {"pass": "满足", "fail": "不满足", "missing": "数据没提到", "incompatible": "口径不可比",
                  "na": "不适用", "neutral": "无相关表态", "error": "表达式错误"}
            for c in r["conditions"]:
                L.append(f"- [{st.get(c['status'], c['status'])}] {c['label']}：{c['explain']}")
            if r["signals"]:
                L += ["", "提示信号："] + [f"- {s}" for s in r["signals"]]
            if r["citations"]:
                L += ["", "原文引用："]
                for c in r["citations"]:
                    tag = "（推算）" if c["estimated"] else ("（代码计算）" if c["derived"] else "")
                    L.append(f"- {c['metric']}{tag}：{c['summary']} —— {c['doc']}，{c['page']}：「{c['snippet']}」")
            if r["counter_evidence"]:
                L += ["", "反方证据："]
                for x in r["counter_evidence"]:
                    if "doc" in x:
                        L.append(f"- [{x['strength']}] {x['doc']}，{x['page']}：「{x['snippet']}」")
                    else:
                        L.append(f"- [{x['strength']}] {x['explain']}")
            L.append("")
        L += ["## 本季变化清单", ""]
        names = {"guidance": "指引变化", "basis": "口径变化", "new_risks": "新出现的风险",
                 "persistent_risks": "持续的风险", "omissions": "上期提过、本期没再提"}
        for k, v in data["changes"].items():
            L.append(f"### {names.get(k, k)}")
            if not v:
                L.append("- （无）")
            for it in v:
                src = f"（{'；'.join(it['cites'])}）" if it["cites"] else ""
                L.append(f"- **{it['title']}**：{it['detail']}{src}")
            L.append("")
        L += ["## 材料", ""] + [f"- {d['title']}（{d['type']}，{d['standard']}）{d['url'] or ''}" for d in data["docs"]]
        return "\n".join(L) + "\n"

    # ------------------------------------------------------------ 上传
    def upload(self, filename, content, company, period, doc_type, company_name=None, company_code=None):
        safe = re.sub(r"[^A-Za-z0-9_.\-一-鿿]", "_", os.path.basename(filename))
        if not re.match(r"^\d{4}(H1|Q1|Q3|FY)$", period or ""):
            return {"ok": False, "error": "期间格式应为 2026Q3 / 2026H1 / 2025FY"}
        if not re.match(r"^[A-Za-z0-9_\-]+$", company or ""):
            return {"ok": False, "error": "公司 id 只能用字母、数字、下划线和短横线"}
        h = hashlib.sha1(content).hexdigest()[:10]
        base, ext = os.path.splitext(safe)
        ext = ext.lower()
        raw_name = f"{h}_{base}{ext}"
        raw_path = os.path.join(UPLOAD_DIR, raw_name)
        with open(raw_path, "wb") as f:
            f.write(content)
        note = None
        if ext == ".pdf":
            pdf_name = raw_name
            try:
                pymupdf.open(raw_path)
            except Exception:
                return {"ok": False, "error": "无法打开该 PDF"}
        elif ext in (".html", ".htm"):
            pdf_name = f"{h}_{base}.pdf"
            convert_html_file(raw_path, os.path.join(UPLOAD_DIR, pdf_name), "由上传的网页 HTML 转存为 PDF，页码为转存后页码")
            note = "由网页 HTML 转存为 PDF，页码为转存后页码"
        elif ext in (".txt", ".md"):
            pdf_name = f"{h}_{base}.pdf"
            convert_text_file(raw_path, os.path.join(UPLOAD_DIR, pdf_name), base, "由上传的文本转存为 PDF，页码为转存后页码")
            note = "由文本转存为 PDF，页码为转存后页码"
        else:
            return {"ok": False, "error": "支持 PDF、HTML、TXT、MD"}
        idx = get_index(os.path.join(UPLOAD_DIR, pdf_name))
        head = "".join(idx.norm(p) for p in range(1, min(idx.n_pages, 40) + 1))
        std = None
        if "中国企业会计准则编制" in head or "根据中国企业会计准则" in head:
            std = "PRC"
        elif "国际财务报告" in head:
            std = "IFRS"
        from .extractors import detect_templates
        templates = detect_templates(idx)
        user = _read(USER_REG, {"companies": {}, "docs": [], "period_labels": {}})
        if company not in self.reg["companies"] and company not in user["companies"]:
            user["companies"][company] = {"name": company_name or company, "code": company_code or "", "periods": []}
        if company in user["companies"] and period not in user["companies"][company]["periods"]:
            user["companies"][company]["periods"].append(period)
        elif company in self.reg["companies"] and period not in self.reg["companies"][company]["periods"]:
            user["companies"].setdefault(company, {"name": self.reg["companies"][company]["name"],
                                                   "code": self.reg["companies"][company]["code"], "periods": []})
            user["companies"][company]["periods"].append(period)
        y, s = period[:4], period[4:]
        user["period_labels"].setdefault(period, {"H1": f"{y} 年中期", "Q1": f"{y} 年一季度", "Q3": f"{y} 年前三季度",
                                                  "FY": f"{y} 年度"}[s])
        doc_id = f"up_{h}"
        user["docs"] = [d for d in user["docs"] if d["id"] != doc_id]
        user["docs"].append({"id": doc_id, "file": pdf_name, "source_file": raw_name, "company": company,
                             "period": period, "title": base, "doc_type": doc_type or "上传材料", "standard": std,
                             "published": dt.date.today().isoformat(), "templates": templates,
                             "source_type": "公司公告" if doc_type in ("季度报告", "中期业绩公告", "年度业绩公告", "业绩公告") else "上传材料",
                             "page_note": note, "url": None, "uploaded_at": _now()})
        _write(USER_REG, user)
        self.reload()
        n = sum(1 for f in self.store.facts if f["cite"]["doc_id"] == doc_id and not f["derived"])
        return {"ok": True, "doc_id": doc_id, "pages": idx.n_pages, "standard": STD_LABEL.get(std) if std else "未识别",
                "templates": templates, "n_facts": n,
                "facts": [self.fact_view(f) for f in self.store.facts if f["cite"]["doc_id"] == doc_id]}

    def delete_upload(self, doc_id):
        user = _read(USER_REG, {"companies": {}, "docs": [], "period_labels": {}})
        user["docs"] = [d for d in user["docs"] if d["id"] != doc_id]
        _write(USER_REG, user)
        self.reload()
        return {"ok": True}

    def docs(self, company=None):
        return [self._doc_view(d) for d in self.reg["docs"] if company is None or d["company"] == company]

    def doc_facts(self, doc_id):
        return [self.fact_view(f) for f in self.store.facts if f["cite"]["doc_id"] == doc_id and not f["derived"]]

    def search(self, doc_id, q):
        from .textnorm import normalize
        d = self.doc(doc_id)
        idx = get_index(d["path"])
        qn = normalize(q)
        out = []
        if not qn:
            return out
        for pg in range(1, idx.n_pages + 1):
            t = idx.norm(pg)
            i = t.find(qn)
            while i >= 0 and len(out) < 50:
                out.append({"doc_id": doc_id, "page": pg, "start": i, "end": i + len(qn),
                            "snippet": idx.orig_text(pg, max(0, i - 30), i + len(qn) + 30),
                            "page_label": self.page_label(doc_id, pg)})
                i = t.find(qn, i + 1)
        return out
