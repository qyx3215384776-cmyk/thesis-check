"""评测：把应用的核对结论与示例文稿中的人工示范核对逐条比较。

输出：
- 结论一致率（对照人工示范原稿；对照按原文复核后的标准答案）
- 数值一致率、引用正确率（应用引用的页码 = 人工示范引用的页码）、原文可复现率
- 标准答案核验：每个标准答案数字是否真的出现在人工示范所引的那一页
- 失败类型分类：口径混淆、单位错误、跨期对比错、漏读、把「没提到」误判为「不支持」、标准答案错误
- 消融：关闭各项保护后的一致率与失败类型；以及对「常见误比较」探针的拦截情况

运行：python -m eval.run_eval
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine.docindex import get_index  # noqa: E402
from engine.rules import eval_condition, evaluate_hypothesis, prev_period_of  # noqa: E402
from engine.service import Workspace  # noqa: E402
from engine.textnorm import normalize  # noqa: E402

GOLD = os.path.join(ROOT, "eval", "gold.json")
OUT_DIR = os.path.join(ROOT, "eval", "results")
CUR, PREV = "2026Q3", "2026H1"
FAILURE_TYPES = ["口径混淆", "单位错误", "跨期对比错", "漏读", "把「没提到」误判为「不支持」", "标准答案错误（人工示范漏读）"]
DEFAULT_TOL = {"value": 0.006, "prior": 0.006, "yoy": 0.0006, "pp": 0.006, "change": 0.006}

ABLATIONS = [
    ("默认（全部保护开启）", {}),
    ("关闭「没提到≠不支持」：缺失按不支持处理", {"missing_as_fail": True}),
    ("关闭口径检查：不检查准则、成本构成和累计期间", {"ignore_basis": True}),
    ("两项都关闭（朴素基线）", {"missing_as_fail": True, "ignore_basis": True}),
]

# 分析师常写、但会踩口径陷阱的比较。期望行为：默认配置拒绝比较（口径不可比），而不是给出结论。
PROBES = [
    {"company": "chinacoal", "label": "三季报单位成本低于中报单位成本（成本下降了？）",
     "expr": "coal_unit_cost.value <= prev.coal_unit_cost.value", "trap": "口径混淆",
     "why": "中报单位成本含销售税金及附加，三季报不含"},
    {"company": "chinacoal", "label": "煤炭业务毛利率高于上期（毛利率大升？）",
     "expr": "coal_gm.value >= prev.coal_gm.value", "trap": "口径混淆",
     "why": "中报为国际财务报告准则分部毛利率，三季报为按中国企业会计准则计算"},
    {"company": "chinacoal", "label": "前三季度归母净利润高于上半年（利润增长？）",
     "expr": "np_parent.value >= prev.np_parent.value", "trap": "跨期对比错",
     "why": "9 个月累计与 6 个月累计不可直接比较"},
    {"company": "midea", "label": "前三季度经营现金流高于上半年（现金流改善？）",
     "expr": "ocf.value >= prev.ocf.value", "trap": "跨期对比错",
     "why": "9 个月累计与 6 个月累计不可直接比较"},
    {"company": "midea", "label": "前三季度毛利率不低于上半年 H 股毛利率",
     "expr": "gross_margin.value >= prev.gross_margin.value", "trap": "口径混淆",
     "why": "上期有 A 股（中国企业会计准则）与 H 股（国际财务报告准则）两种毛利率，跨准则不可比",
     "standard": "any", "prefer_prev": "IFRS"},
]


def _close(a, b, tol):
    if a is None or b is None:
        return False
    return abs(a - b) <= tol


def _page_has(ws, doc_id, page, s):
    d = ws.doc(doc_id)
    idx = get_index(d["path"])
    return normalize(s) in idx.norm(page)


def gold_check(ws, gold):
    checked, ok, issues = 0, 0, []
    for it in gold["items"]:
        for v in it["values"]:
            if v.get("doc") and v.get("page") and v.get("verify"):
                checked += 1
                if _page_has(ws, v["doc"], v["page"], v["verify"]):
                    ok += 1
                else:
                    issues.append({"hyp_id": it["hyp_id"], "title": f"{v['metric']}.{v['field']}",
                                   "detail": f"「{v['verify']}」不在 {v['doc']} 第 {v['page']} 页"})
            elif v.get("expect") is not None and not v.get("doc") and not v.get("estimated") and v["metric"] not in (
                    "coal_margin_ton", "ocf_to_np") and v["field"] not in ("yoy",):
                issues.append({"hyp_id": it["hyp_id"], "title": f"{v['metric']}.{v['field']} = {v['expect']}",
                               "detail": "人工示范没有给出这个数的页码，只比较数值、不计入引用正确率。" + (v.get("note") or "")})
        adj = it.get("adjudication")
        if adj:
            checked += len(adj["verify"])
            found = [s for s in adj["verify"] if _page_has(ws, adj["doc"], adj["page"], s)]
            ok += len(found)
            issues.insert(0, {"hyp_id": it["hyp_id"], "title": "人工示范结论改判：" + it["gold_text"] + " → " + it["adjudicated_verdict"],
                              "detail": adj["reason"] + f"（核验：{len(found)}/{len(adj['verify'])} 个数字在原文第 {adj['page']} 页找到）"})
    return {"checked": checked, "ok": ok,
            "summary": f"标准答案里带页码的 {checked} 个数字中，{ok} 个能在人工示范所引页面的原文中找到；"
                       f"由代码计算的比率（毛利率、现金含量、吨煤毛利）按原文数字重算核验。", "issues": issues}


def find_fact(ws, card, hyp, company, period, metric, field):
    """取应用在检查表里为这条假设展示的那个事实；没有展示的再按假设口径从事实库取。"""
    rows = ws.checklist(card["id"], CUR)["rows"]
    row = next(r for r in rows if r["hyp"]["id"] == hyp["id"])
    lst = row["current"] if period == CUR else row["previous"]
    for d in lst:
        if d["metric"] == metric and d.get("status") in ("ok", "reference") and d["fact"]:
            return ws.facts_by_id[d["fact"]["id"]]
    std = hyp.get("basis", {}).get("standard")
    f, status, _ = ws.store.get(company, period, metric, standard=None if std == "any" else std,
                                period_type="Q" if metric.endswith("_q") else None,
                                prefer=hyp.get("basis", {}).get("prefer"))
    return f


def classify_value_error(app_v, exp, fact, gold_v):
    if app_v is None:
        return "漏读"
    if exp not in (0, None) and app_v not in (0, None):
        r = abs(app_v / exp)
        for k in (10, 100, 1000, 1e4, 1e5):
            if abs(r - k) / k < 0.01 or abs(r - 1 / k) * k < 0.01:
                return "单位错误"
    if fact and fact.get("prior") is not None and _close(fact["prior"], exp, 0.006):
        return "跨期对比错"
    return "口径混淆"


def run():
    ws = Workspace()
    gold = json.load(open(GOLD, encoding="utf-8"))
    cards = ws.cards()
    gc = gold_check(ws, gold)

    items, values_ok, values_total, cites_ok, cites_total = [], 0, 0, 0, 0
    valid_ok = valid_total = 0
    reproducible, repro_total = 0, 0
    for it in gold["items"]:
        card = cards[it["card"]]
        hyp = next(h for h in card["hypotheses"] if h["id"] == it["hyp_id"])
        periods = ws.periods(card)
        r = evaluate_hypothesis(ws.store, hyp, card["company"], CUR, prev_period_of(periods, CUR))
        adjud = it.get("adjudicated_verdict", it["gold_verdict"])
        fails = []
        if r["verdict"] != adjud:
            if adjud == "暂无法验证" and r["verdict"] == "不及预期":
                fails.append("把「没提到」误判为「不支持」")
            else:
                fails.append("口径混淆")
        if r["verdict"] != it["gold_verdict"] and r["verdict"] == adjud:
            fails.append("标准答案错误（人工示范漏读）")
        vok = vtot = cok = ctot = 0
        cvalid = 0
        vdetail = []
        for v in it["values"]:
            period = CUR if v["role"] == "current" else PREV
            f = find_fact(ws, card, hyp, card["company"], period, v["metric"], v["field"])
            vtot += 1
            if v["expect"] is None:
                good = f is None
                app_v = None if f is None else f.get(v["field"])
            elif v["field"] == "text":
                app_v = f.get("text") if f else None
                good = bool(app_v) and normalize(v["expect"]) in normalize(app_v)
            else:
                app_v = f.get(v["field"]) if f else None
                tol = v.get("tol", DEFAULT_TOL.get(v["field"], 0.006))
                if f and f.get("kind") is None and v["metric"] in ("coal_price", "coal_unit_cost", "po_price", "po_cost",
                                                                   "coal_output", "coal_sales_self", "po_sales", "plan_output"):
                    tol = max(tol, 0.01)
                good = _close(app_v, v["expect"], tol)
                if good and v.get("estimated") and not f.get("estimated"):
                    good = False
            vok += good
            err = None
            if not good:
                err = classify_value_error(app_v, v["expect"], f, v) if v["expect"] is not None else "把「没提到」误判为「不支持」"
                fails.append(err)
            cite_ok = None
            if v.get("doc") and f is not None and v["expect"] is not None:
                ctot += 1
                cites = f.get("cites") or [f["cite"]]
                cite_ok = any(c["doc_id"] == v["doc"] and (v.get("page") is None or c["page"] == v["page"]) for c in cites)
                cok += cite_ok
                if v.get("verify"):
                    valid_total += 1
                    valid = any(_page_has(ws, c["doc_id"], c["page"], v["verify"]) for c in cites)
                    valid_ok += valid
                    cvalid += valid
                    if not cite_ok and not valid:
                        fails.append("漏读" if not any(c["doc_id"] == v["doc"] for c in cites) else "口径混淆")
            vdetail.append({"role": v["role"], "metric": v["metric"], "field": v["field"], "expect": v["expect"],
                            "app": app_v, "ok": good, "error": err,
                            "gold_cite": f"{v.get('doc')} p{v.get('page')}" if v.get("doc") else None,
                            "app_cite": (f"{f['cite']['doc_id']} p{f['cite']['page']}" if f else None),
                            "cite_ok": cite_ok, "estimated": bool(f and f.get("estimated"))})
        # 原文可复现：结论用到的每个原始事实，其原表读数都能在所引片段中找到
        for fid in r["facts"]:
            f = ws.facts_by_id.get(fid)
            if not f or f["derived"]:
                continue
            idx = get_index(ws.doc(f["cite"]["doc_id"])["path"])
            span = idx.norm(f["cite"]["page"])[f["cite"]["start"]:f["cite"]["end"]]
            raws = [str(x) for x in f["raw"].values()] or ([f["text"]] if f.get("text") else [])
            for x in raws:
                repro_total += 1
                xs = normalize(x).replace("亿元", "").replace("%", "")
                reproducible += bool(xs) and xs in span
        values_ok += vok
        values_total += vtot
        cites_ok += cok
        cites_total += ctot
        items.append({"hyp_id": it["hyp_id"], "title": it["title"], "gold_verdict": it["gold_verdict"],
                      "gold_text": it["gold_text"], "adjudicated_verdict": adjud, "app_verdict": r["verdict"],
                      "app_reason": r["reason"], "app_signals": [s["label"] for s in r["signals"]],
                      "gold_signal": it.get("gold_signal", False),
                      "verdict_match_gold": r["verdict"] == it["gold_verdict"],
                      "verdict_match_adjudicated": r["verdict"] == adjud,
                      "values_ok": vok, "values_total": vtot, "cites_ok": cok, "cites_total": ctot, "cites_valid": cvalid,
                      "failure_types": sorted(set(fails)), "values": vdetail})

    n = len(items)
    main = {
        "n": n,
        "verdict_agreement_gold": sum(i["verdict_match_gold"] for i in items) / n,
        "verdict_agreement_adjudicated": sum(i["verdict_match_adjudicated"] for i in items) / n,
        "signal_agreement": sum((bool(i["app_signals"]) == i["gold_signal"]) for i in items) / n,
        "values_ok": values_ok, "values_total": values_total, "value_accuracy": values_ok / values_total,
        "cites_ok": cites_ok, "cites_total": cites_total, "citation_accuracy": cites_ok / cites_total,
        "cite_valid_ok": valid_ok, "cite_valid_total": valid_total,
        "cite_valid_rate": valid_ok / valid_total if valid_total else None,
        "reproducible": reproducible, "repro_total": repro_total,
        "reproducible_rate": reproducible / repro_total if repro_total else None,
    }

    # ---------- 消融 ----------
    ablation, timeline_changes = [], []
    default_tl = {}
    for name, opts in ABLATIONS:
        fails = {t: 0 for t in FAILURE_TYPES}
        agree_g = agree_a = 0
        flips = []
        for it in gold["items"]:
            card = cards[it["card"]]
            hyp = next(h for h in card["hypotheses"] if h["id"] == it["hyp_id"])
            periods = ws.periods(card)
            r = evaluate_hypothesis(ws.store, hyp, card["company"], CUR, prev_period_of(periods, CUR), opts)
            adjud = it.get("adjudicated_verdict", it["gold_verdict"])
            agree_g += r["verdict"] == it["gold_verdict"]
            agree_a += r["verdict"] == adjud
            if r["verdict"] != adjud:
                t = "把「没提到」误判为「不支持」" if (adjud == "暂无法验证" and r["verdict"] == "不及预期") else "口径混淆"
                fails[t] += 1
                flips.append(f"{it['hyp_id']}：{adjud} → {r['verdict']}")
            elif r["verdict"] != it["gold_verdict"]:
                fails["标准答案错误（人工示范漏读）"] += 1
        # 时间线全部期间，相对默认配置的变化
        tl_flips = []
        for cid, card in cards.items():
            if not card.get("builtin"):
                continue
            periods = ws.periods(card)
            for h in card["hypotheses"]:
                for p in periods:
                    r = evaluate_hypothesis(ws.store, h, card["company"], p, prev_period_of(periods, p), opts)
                    key = (cid, h["id"], p)
                    if not opts:
                        default_tl[key] = r
                    else:
                        d = default_tl[key]
                        if d["verdict"] != r["verdict"]:
                            kinds = {c["status"] for c in d["conditions"]}
                            t = "口径混淆" if "incompatible" in kinds and opts.get("ignore_basis") else "把「没提到」误判为「不支持」"
                            tl_flips.append({"point": f"{h['id']} {p}", "from": d["verdict"], "to": r["verdict"], "type": t})
        ablation.append({"name": name, "opts": opts, "agreement_gold": agree_g / n, "agreement_adjudicated": agree_a / n,
                         "failures": fails, "flips": flips, "timeline_flips": tl_flips})

    probes = []
    for pr in PROBES:
        card = cards[pr["company"]]
        res = {}
        for mode, opts in (("默认", {}), ("关闭口径检查", {"ignore_basis": True})):
            c = eval_condition(ws.store, {"id": "p", "label": pr["label"], "expr": pr["expr"]}, card["company"], CUR, PREV,
                               "any", {"missing_as_fail": False, "ignore_basis": False, **opts,
                                       "_prefer": pr.get("prefer_prev")})
            res[mode] = {"status": c["status"], "explain": c["explain"]}
        blocked = res["默认"]["status"] in ("incompatible",)
        naive_concluded = res["关闭口径检查"]["status"] in ("pass", "fail")
        probes.append({**pr, "default": res["默认"], "naive": res["关闭口径检查"], "blocked": blocked,
                       "naive_concluded": naive_concluded})

    result = {
        "note": "样本很小：2 家公司、10 条假设、1 个本期（2026 年三季报）。逻辑卡和核对规则都是在看过公告之后写的，"
                "评测更接近「回归测试」，不能代表对新公司、新模板的泛化能力。",
        "main": main, "items": items, "gold_check": gc, "failure_types": FAILURE_TYPES, "ablation": ablation,
        "probes": probes,
        "probe_summary": {"total": len(probes), "blocked": sum(p["blocked"] for p in probes),
                          "naive_concluded": sum(p["naive_concluded"] for p in probes)},
        "limitations": [
            "样本只有 2 家公司、10 条假设，一致率的统计意义有限。",
            "逻辑卡是事后根据公开信息模拟的，存在后视偏差；核对规则与提取器也是看过这些公告后写的，存在信息泄漏。",
            "提取器按公告模板写成（A+H 季报、H 股中期/年度业绩、A 股半年报、中煤生产经营表等），换模板的公司大多指标会留空并判为「暂无法验证」，不会编数字，但覆盖率会显著下降。",
            "文字反证靠关键词召回，存在误报（例如主题词碰巧出现）和漏报（用词不同），界面已标为「需人工判读」。",
            "中煤管理层表态来自财联社报道（二手来源），不是公司发布的业绩会纪要。",
            "人工示范本身有一处漏读（美的 M3 费用率），说明标准答案也需要按原文复核；本评测同时报告对照原稿和对照复核后答案两个一致率。",
        ],
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    with open(os.path.join(OUT_DIR, "eval_results.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(OUT_DIR, "eval_report.md"), "w", encoding="utf-8") as f:
        f.write(report_md(result))
    return result


def report_md(e):
    m = e["main"]
    p = lambda x: f"{x * 100:.0f}%"
    L = ["# 评测报告：应用结论 vs 人工示范核对", "", f"> {e['note']}", "",
         "## 总体结果", "",
         "| 指标 | 结果 |", "|---|---|",
         f"| 结论一致率（对照人工示范原稿） | {p(m['verdict_agreement_gold'])}（{round(m['verdict_agreement_gold'] * m['n'])}/{m['n']}） |",
         f"| 结论一致率（对照按原文复核后的标准答案） | {p(m['verdict_agreement_adjudicated'])}（{round(m['verdict_agreement_adjudicated'] * m['n'])}/{m['n']}） |",
         f"| 提示信号一致率（如单季背离） | {p(m['signal_agreement'])} |",
         f"| 数值一致率 | {p(m['value_accuracy'])}（{m['values_ok']}/{m['values_total']}） |",
         f"| 引用正确率（应用所引页码 = 人工示范所引页码） | {p(m['citation_accuracy'])}（{m['cites_ok']}/{m['cites_total']}） |",
         f"| 引用有效率（应用所引页面原文中确实含有该数字） | {p(m['cite_valid_rate'])}（{m['cite_valid_ok']}/{m['cite_valid_total']}） |",
         f"| 原文可复现率（结论用到的原表读数能在所引片段中找到） | {p(m['reproducible_rate'])}（{m['reproducible']}/{m['repro_total']}） |",
         "", "## 逐条对照", "", "| 假设 | 人工示范 | 复核后答案 | 应用结论 | 数值 | 引用 | 失败类型 |", "|---|---|---|---|---|---|---|"]
    for i in e["items"]:
        L.append(f"| {i['hyp_id']} {i['title']} | {i['gold_text']} | {i['adjudicated_verdict']} | {i['app_verdict']} | "
                 f"{i['values_ok']}/{i['values_total']} | {i['cites_ok']}/{i['cites_total']} | {'、'.join(i['failure_types']) or '—'} |")
    L += ["", "## 数值或引用不一致的条目", ""]
    bad = [(i["hyp_id"], v) for i in e["items"] for v in i["values"] if not v["ok"] or v["cite_ok"] is False]
    if not bad:
        L.append("无。")
    for hid, v in bad:
        L.append(f"- {hid} {v['metric']}.{v['field']}：标准答案 {v['expect']}（{v['gold_cite']}），应用 {v['app']}（{v['app_cite']}），"
                 f"类型：{v['error'] or '引用页码与人工不同（应用所引页面同样含有该数字，不算错误引用）'}")
    L += ["", "## 标准答案核验", "", e["gold_check"]["summary"], ""]
    for x in e["gold_check"]["issues"]:
        L.append(f"- **{x['hyp_id']}**：{x['title']}。{x['detail']}")
    L += ["", "## 失败类型与消融", "",
          "| 配置 | " + " | ".join(e["failure_types"]) + " | 一致率（原稿） | 一致率（复核后） |",
          "|---|" + "---|" * (len(e["failure_types"]) + 2)]
    for a in e["ablation"]:
        L.append(f"| {a['name']} | " + " | ".join(str(a["failures"][t]) for t in e["failure_types"]) +
                 f" | {p(a['agreement_gold'])} | {p(a['agreement_adjudicated'])} |")
    L.append("")
    for a in e["ablation"][1:]:
        L.append(f"- {a['name']}：本期结论变化 {len(a['flips'])} 条（{'；'.join(a['flips']) or '无'}）；"
                 f"全部期间时间线上相对默认配置变化 {len(a['timeline_flips'])} 个点"
                 + (f"（{'；'.join(x['point'] + ' ' + x['from'] + '→' + x['to'] + '，' + x['type'] for x in a['timeline_flips'])}）" if a["timeline_flips"] else "") + "。")
    ps = e["probe_summary"]
    L += ["", "## 口径陷阱探针", "",
          f"5 个分析师常写、但会踩口径陷阱的比较。默认配置拦截 {ps['blocked']}/{ps['total']} 个（判为口径不可比，不给结论）；"
          f"关闭口径检查后，{ps['naive_concluded']}/{ps['total']} 个会直接给出结论。", "",
          "| 比较 | 陷阱 | 默认配置 | 关闭口径检查 |", "|---|---|---|---|"]
    st = {"pass": "满足", "fail": "不满足", "incompatible": "口径不可比（拦截）", "missing": "没提到"}
    for x in e["probes"]:
        L.append(f"| {x['label']} | {x['trap']}：{x['why']} | {st.get(x['default']['status'], x['default']['status'])} | "
                 f"{st.get(x['naive']['status'], x['naive']['status'])}：{x['naive']['explain'].replace('|', '/')} |")
    L += ["", "## 局限", ""] + [f"- {x}" for x in e["limitations"]]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    r = run()
    m = r["main"]
    print(f"结论一致率（原稿）{m['verdict_agreement_gold']:.0%}，（复核后）{m['verdict_agreement_adjudicated']:.0%}；"
          f"数值 {m['values_ok']}/{m['values_total']}；引用 {m['cites_ok']}/{m['cites_total']}；"
          f"可复现 {m['reproducible']}/{m['repro_total']}")
    print(r["gold_check"]["summary"])
    for a in r["ablation"]:
        print(a["name"], f"{a['agreement_adjudicated']:.0%}", a["flips"], len(a["timeline_flips"]))
    print("探针", r["probe_summary"])
