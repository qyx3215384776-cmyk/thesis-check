"""反方证据提示：除了支持逻辑的证据，也列出与逻辑相反的原文段落，减少确认偏误。

两类反方证据：
1. 数据反证（确定）：规则判为不满足的条件、触发的提示信号、展示指标中方向不利的数字；
2. 文字反证（候选）：本期 / 上期材料中，同时含「假设主题词」和「不利信号词」的句子。
   这是关键词规则召回的候选段落，界面上标注「需人工判读」。
"""
import re

from .docindex import get_index
from .metrics import fmt_field, label

BOILERPLATE = ["前瞻性", "敬请投资者", "注意投资风险", "不构成", "概不负责"]
UP_IS_BAD = {"cost", "selling_exp", "selling_ratio", "selling_mkt_ratio_h", "coal_unit_cost", "po_cost",
             "coal_labor_cost"}
_SPLIT = re.compile(r"[。;!?！？]")


def sentences(idx, page):
    text = idx.norm(page)
    start = 0
    for m in _SPLIT.finditer(text + "。"):
        end = min(m.end(), len(text))
        s, e = start, end
        start = m.end()
        if e - s < 12:
            continue
        while e - s > 220:  # 过长的片段（多为表格）切开
            yield s, s + 220
            s += 220
        yield s, e


def _digit_ratio(t):
    d = sum(ch.isdigit() or ch in ",.%-()" for ch in t)
    return d / max(1, len(t))


def text_evidence(store, hyp, company, period, prev_period, limit=6):
    topics = hyp.get("topics", [])
    neg = hyp.get("neg_cues", [])
    pos = hyp.get("pos_cues", [])
    counter, support, seen = [], [], set()
    for per, weight in ((period, 3), (prev_period, 0)):
        if not per:
            continue
        for d in store.docs_for(company, per):
            idx = get_index(d["path"])
            for pg in range(1, idx.n_pages + 1):
                for s, e in sentences(idx, pg):
                    t = idx.norm(pg)[s:e]
                    groups = len(re.findall(r"\d[\d,.]*", t))
                    if _digit_ratio(t) > 0.45 or (groups >= 8 and _digit_ratio(t) > 0.2) \
                            or any(b in t[:30] for b in BOILERPLATE):
                        continue
                    th = [k for k in topics if k in t]
                    if not th:
                        continue
                    nh = [k for k in neg if k in t]
                    ph = [k for k in pos if k in t]
                    if not nh and not ph:
                        continue
                    key = t[:40]
                    if key in seen:
                        continue
                    seen.add(key)
                    score = 2 * len(th) + len(nh) + len(ph) + weight + (1 if re.search(r"\d", t) else 0)
                    item = {
                        "kind": "text", "period": per, "is_current": per == period,
                        "doc_id": d["id"], "doc_title": d["title"], "source_type": d.get("source_type"),
                        "cite": {"doc_id": d["id"], "page": pg, "start": s, "end": e,
                                 "snippet": idx.orig_text(pg, s, e)},
                        "topics": th, "neg": nh, "pos": ph, "score": score,
                    }
                    if len(nh) > len(ph):
                        counter.append(item)
                    elif len(ph) > len(nh):
                        support.append(item)
    counter.sort(key=lambda x: -x["score"])
    support.sort(key=lambda x: -x["score"])
    return counter[:limit], support[:limit]


def data_evidence(store, hyp, result, company, period):
    """规则层面的反证：不满足的条件、提示信号、展示指标中的不利数字。"""
    facts_by_id = {f["id"]: f for f in store.facts}
    out = []
    for c in result["conditions"]:
        if c["status"] == "fail":
            out.append({"kind": "condition", "label": c["label"], "explain": c["explain"],
                        "facts": c["facts"], "strength": "确定"})
    for s in result["signals"]:
        out.append({"kind": "signal", "label": s["label"], "explain": s["explain"], "facts": s["facts"],
                    "strength": "提示"})
    for m in hyp.get("display", []):
        f, status, _ = store.get(company, period, m, period_type="Q" if m.endswith("_q") else None)
        if not f:
            continue
        bad = None
        if f.get("yoy") is not None and f["metric"] not in UP_IS_BAD and f["yoy"] < 0:
            bad = f"{label(m)}同比 {fmt_field(m, 'yoy', f['yoy'])}"
        elif f.get("pp") is not None and ((f["pp"] < 0) != (m in UP_IS_BAD)) and f["pp"] != 0:
            bad = f"{label(m)}同比 {fmt_field(m, 'pp', f['pp'])}"
        elif f.get("change") is not None and m in UP_IS_BAD and f["change"] > 0:
            bad = f"{label(m)}同比 {fmt_field(m, 'change', f['change'])}"
        if bad:
            if f.get("estimated"):
                bad += "（推算）"
            if not any(f["id"] in o["facts"] for o in out):
                out.append({"kind": "metric", "label": "方向不利的指标", "explain": bad, "facts": [f["id"]],
                            "strength": "提示"})
    return out


def evidence_for(store, hyp, result, company, period, prev_period):
    counter_text, support_text = text_evidence(store, hyp, company, period, prev_period)
    return {
        "counter_data": data_evidence(store, hyp, result, company, period),
        "counter_text": counter_text,
        "support_text": support_text,
    }
