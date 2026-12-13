"""本季变化清单：指引上调或下调、口径变化、新出现的风险、上期提过本期没再提。

最后一项专门针对「遗漏比编造更难发现」：把上期材料中出现、而本期材料完全没有出现的
指标和话题逐一列出，并附上期原文位置，提醒分析师追问。
"""
import re

from .docindex import get_index
from .evidence import sentences
from .facts import STD_LABEL
from .metrics import fmt_value, label
from .textnorm import to_simplified

RISK_TERMS = ["商誉减值", "汇兑损失", "汇率损失", "关税", "贸易保护", "地缘政治", "诉讼", "安全监管",
              "停产", "事故", "瓦斯", "地质条件", "滞纳金", "资产报废", "原材料", "竞争加剧", "需求端", "欠量",
              "延后", "所得税费用", "应收账款", "存货跌价", "价格下行", "减产"]
DOWN = ["下调", "困难", "难度", "难以", "低于预期", "不及", "放缓", "压力"]
UP = ["上调", "提高目标", "超额完成", "上修"]
GUIDE = re.compile(r"(全年|年度|四季度|下半年)[^。;]{0,24}(目标|计划|预算|指引|预期|展望)")


def _main_docs(docs):
    return [d for d in docs if d.get("source_type") == "公司公告"]


def _first_hit(store, docs, term):
    t = to_simplified(term)
    for d in docs:
        idx = get_index(d["path"])
        for pg in range(1, idx.n_pages + 1):
            text = idx.norm(pg)
            i = text.find(t)
            if i >= 0:
                for s, e in sentences(idx, pg):
                    if s <= i < e:
                        return {"doc_id": d["id"], "page": pg, "start": s, "end": e,
                                "snippet": idx.orig_text(pg, s, e)}
                return {"doc_id": d["id"], "page": pg, "start": i, "end": i + len(t),
                        "snippet": idx.orig_text(pg, i, i + len(t))}
    return None


def _count(docs, term):
    t = to_simplified(term)
    n = 0
    for d in docs:
        idx = get_index(d["path"])
        n += sum(idx.norm(pg).count(t) for pg in range(1, idx.n_pages + 1))
    return n


def guidance_changes(store, card, company, period, prev_period):
    items = []
    cur_docs = store.docs_for(company, period)
    for d in cur_docs:
        idx = get_index(d["path"])
        for pg in range(1, idx.n_pages + 1):
            for s, e in sentences(idx, pg):
                t = idx.norm(pg)[s:e]
                if not GUIDE.search(t):
                    continue
                down = [w for w in DOWN if w in t]
                up = [w for w in UP if w in t]
                if not down and not up:
                    continue
                direction = "下调或转弱" if len(down) >= len(up) else "上调"
                items.append({
                    "category": "指引变化", "direction": direction,
                    "title": f"{d['doc_type']}：全年目标相关表述（{direction}）",
                    "detail": f"命中词：{'、'.join(down + up)}。来源类型：{d.get('source_type')}。",
                    "cites": [{"doc_id": d["id"], "page": pg, "start": s, "end": e, "snippet": idx.orig_text(pg, s, e)}],
                    "secondary": d.get("source_type", "").startswith("二手"),
                })
    # 同一份材料的多句表述合并为一条
    out, by_doc = [], {}
    for it in items:
        did = it["cites"][0]["doc_id"]
        if did in by_doc:
            by_doc[did]["cites"].extend(it["cites"])
            continue
        by_doc[did] = it
        out.append(it)
    for it in out:
        seen, cites = set(), []
        for c in it["cites"]:
            k = (c["doc_id"], c["page"], c["start"])
            if k not in seen:
                seen.add(k)
                cites.append(c)
        it["cites"] = cites
    plan, st, _ = store.get(company, period, "plan_output")
    if plan and out:
        out[0]["detail"] += f" 对照年初计划：{label('plan_output')} {fmt_value('plan_output', plan['value'])}（{store.docs[plan['cite']['doc_id']]['doc_type']}）。"
        out[0]["cites"].append(plan["cite"])
    if not out:
        out.append({"category": "指引变化", "direction": "未发现", "title": "本期材料未发现指引上调或下调的表述",
                    "detail": "在本期全部材料中未检索到「全年/年度…目标/计划/指引」与上调、下调或困难等词同时出现的句子。这不等于指引不变，只说明材料里没有写。",
                    "cites": []})
    return out


def basis_changes(store, card, company, period, prev_period):
    items = []
    cur = _main_docs(store.docs_for(company, period))
    prev = _main_docs(store.docs_for(company, prev_period)) if prev_period else []
    cs = {d.get("standard") for d in cur if d.get("standard")}
    ps = {d.get("standard") for d in prev if d.get("standard")}
    if cs and ps and not (cs & ps):
        cites = []
        for d in cur + prev:
            hit = _first_hit(store, [d], "中国企业会计准则编制" if d.get("standard") == "PRC" else "国际财务报告")
            if hit:
                cites.append(hit)
        items.append({
            "category": "口径变化", "title": "本期与上期主报告的会计准则不同",
            "detail": f"上期主报告：{'、'.join(STD_LABEL[s] for s in sorted(ps))}；本期主报告：{'、'.join(STD_LABEL[s] for s in sorted(cs))}。"
                      "归母净利润、毛利率等指标不能直接连成趋势；系统只在同一准则内比较同比，跨期比较时会拒绝不同准则的数据。",
            "cites": cites[:3]})
    if card and any(d.get("standard") == "PRC" for d in cur) and any(d.get("standard") == "PRC" for d in prev):
        both = {d.get("standard") for d in prev}
        if len(both) > 1:
            items.append({
                "category": "口径变化", "title": "上期同时有 A 股（中国企业会计准则）和 H 股（国际财务报告准则）两套报告",
                "detail": "核对时按卡片写明的准则选取数据：本系统对要求「中国企业会计准则」的假设只取 A 股报告的数据。",
                "cites": []})
    # 单位成本构成
    uc_cur = [f for f in store.candidates(company, period, "coal_unit_cost") if not f["derived"]]
    uc_prev = [f for f in store.candidates(company, prev_period, "coal_unit_cost") if not f["derived"]] if prev_period else []
    if uc_cur and uc_prev:
        a, b = uc_cur[0], uc_prev[0]
        if a["attrs"].get("includes_sales_tax") != b["attrs"].get("includes_sales_tax"):
            items.append({
                "category": "口径变化", "title": "单位销售成本的构成项目变了",
                "detail": f"上期 {fmt_value('coal_unit_cost', b['value'])}（{'含' if b['attrs'].get('includes_sales_tax') else '不含'}销售税金及附加），"
                          f"本期 {fmt_value('coal_unit_cost', a['value'])}（{'含' if a['attrs'].get('includes_sales_tax') else '不含'}销售税金及附加）。"
                          "两者不能直接比较；系统只在同一份报告内比较单位成本的同比变化。",
                "cites": [b["cite"], a["cite"]]})
    # 分部毛利率口径
    gm_cur = [f for f in store.candidates(company, period, "coal_gm")]
    gm_prev = [f for f in store.candidates(company, prev_period, "coal_gm")] if prev_period else []
    if gm_cur and gm_prev and gm_cur[0]["standard"] != gm_prev[0]["standard"]:
        a, b = gm_cur[0], gm_prev[0]
        items.append({
            "category": "口径变化", "title": "煤炭业务毛利率：中报与三季报口径不同",
            "detail": f"上期 {fmt_value('coal_gm', b['value'])}（{STD_LABEL[b['standard']]}，公告披露），"
                      f"本期 {fmt_value('coal_gm', a['value'])}（{STD_LABEL[a['standard']]}，{'代码按三季报数据计算' if a['derived'] else '公告披露'}）。不能连成趋势。",
            "cites": [b["cite"], a["cite"]]})
    # 营业总收入 vs 营业收入
    tr, _, _ = store.get(company, period, "total_revenue")
    rv = [f for f in store.candidates(company, period, "revenue") if f["attrs"].get("table") == "income_statement"]
    if tr and rv:
        items.append({
            "category": "口径变化", "title": "营业总收入 ≠ 营业收入",
            "detail": f"本期营业总收入 {fmt_value('total_revenue', tr['value'])}，营业收入 {fmt_value('revenue', rv[0]['value'])}，"
                      "差额为利息收入、手续费及佣金收入。毛利率、费用率的分母用营业收入；H 股「收入」对应营业总收入。",
            "cites": [tr["cite"]]})
    # 同一期间两种口径的毛利率
    if prev_period:
        g = store.candidates(company, prev_period, "gross_margin")
        stds = {f["standard"]: f for f in g}
        if "PRC" in stds and "IFRS" in stds:
            a, b = stds["PRC"], stds["IFRS"]
            items.append({
                "category": "口径变化", "title": f"{prev_period} 同一期间的毛利率因口径不同而不同",
                "detail": f"A 股（中国企业会计准则，代码按营业收入计算）{fmt_value('gross_margin', a['value'])}；"
                          f"H 股（国际财务报告准则，公告披露）{fmt_value('gross_margin', b['value'])}。卡片 M3 统一用 A 股口径。",
                "cites": [a["cite"], b["cite"]]})
    # 追溯调整
    for d in cur:
        hit = _first_hit(store, [d], "进行了追溯调整")
        if hit:
            items.append({"category": "口径变化", "title": "上年同期数据经过追溯调整",
                          "detail": "季度报告中的上年同期数有「调整前」「调整后」两列；系统取调整后数计算同比。",
                          "cites": [hit]})
    # 派息基数口径（看最近两次派息）
    divs = sorted([f for f in store.facts if f["company"] == company and f["metric"] == "div_payout"],
                  key=lambda f: f["period"])
    h1s = [f for f in divs if f["period"].endswith("H1")]
    if len(h1s) >= 2 and h1s[-1]["standard"] != h1s[-2]["standard"]:
        a, b = h1s[-1], h1s[-2]
        items.append({"category": "口径变化", "title": "中期派息的利润基数换了口径",
                      "detail": f"{b['period']} 中期按{STD_LABEL[b['standard']]}归母净利润的 {b['value']*100:.0f}% 派息；"
                                f"{a['period']} 中期改为按{STD_LABEL[a['standard']]}归母净利润的 {a['value']*100:.0f}%。比例相同，基数不同。",
                      "cites": [b["cite"], a["cite"]]})
    return items


def risk_changes(store, card, company, period, prev_period):
    cur = store.docs_for(company, period)
    prev = store.docs_for(company, prev_period) if prev_period else []
    terms = list(dict.fromkeys(RISK_TERMS))
    new, persistent = [], []
    for t in terms:
        nc = _count(cur, t)
        if not nc:
            continue
        npv = _count(prev, t) if prev else 0
        hit = _first_hit(store, cur, t)
        item = {"category": "新出现的风险" if npv == 0 else "持续的风险", "term": t,
                "title": f"「{t}」", "detail": f"本期材料出现 {nc} 次，上期材料出现 {npv} 次。",
                "cites": [hit] if hit else []}
        (new if npv == 0 else persistent).append(item)
    # 本期变动原因说明里的不利项目（来自公告原文）
    for metric in ("asset_impairment",):
        f, st, _ = store.get(company, period, metric)
        if f and f.get("prior") and f["value"] is not None and abs(f["value"]) > abs(f["prior"]) * 1.5:
            reason = "；".join(n for n in f["notes"] if n.startswith("变动原因"))
            persistent.insert(0, {"category": "持续的风险", "term": label(metric), "title": f"「{label(metric)}」同比扩大",
                                  "detail": f"本期 {fmt_value(metric, abs(f['value']))}，上年同期 {fmt_value(metric, abs(f['prior']))}。{reason}",
                                  "cites": [f["cite"]]})
    return new, persistent


def omissions(store, card, company, period, prev_period):
    """上期提过、本期没再提：指标披露缺口 + 话题缺口。"""
    if not prev_period:
        return []
    items = []
    metrics = card.get("kpi_metrics", []) if card else []
    for m in metrics:
        pf = [f for f in store.candidates(company, prev_period, m) if not f["derived"]]
        cf = store.candidates(company, period, m)  # 本期含代码计算的同名指标（如按 A 股口径算出的毛利率）
        if pf and not cf:
            f = pf[0]
            v = f["text"] if f.get("text") else fmt_value(m, f["value"])
            items.append({"category": "上期提过、本期没再提", "kind": "指标", "title": f"指标「{label(m)}」",
                          "detail": f"上期披露：{v}（{store.docs[f['cite']['doc_id']]['doc_type']}）。本期材料未披露，相关假设只能判为「暂无法验证」，不能用总量推断分项。",
                          "cites": [f["cite"]]})
    cur = store.docs_for(company, period)
    prev = store.docs_for(company, prev_period)
    for t in (card.get("watch_topics", []) if card else []):
        if _count(prev, t) and not _count(cur, t):
            hit = _first_hit(store, prev, t)
            items.append({"category": "上期提过、本期没再提", "kind": "话题", "title": f"话题「{t}」",
                          "detail": "上期材料提到，本期全部材料（含季报与期后调研记录）均未出现。可能只是季报篇幅较短，建议在业绩会或调研中追问。",
                          "cites": [hit] if hit else []})
    return items


def change_list(store, card, company, period, prev_period):
    new, persistent = risk_changes(store, card, company, period, prev_period)
    return {
        "guidance": guidance_changes(store, card, company, period, prev_period),
        "basis": basis_changes(store, card, company, period, prev_period),
        "new_risks": new,
        "persistent_risks": persistent,
        "omissions": omissions(store, card, company, period, prev_period),
    }
