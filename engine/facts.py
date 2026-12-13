"""事实库：汇总提取出的事实，并由代码计算衍生指标。

衍生指标的规则：
- 所有算术由这里的代码完成（不交给模型），并记录公式和输入事实，便于逐项核对；
- 只在「同一准则、同一口径」下计算；跨准则的不算；
- 由累计数相减得到的单季数，一律标注 estimated=True（界面显示「推算」）。
"""
import json
import os
from collections import defaultdict

from .docindex import get_index
from .extractors import extract
from .metrics import label

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ROOT, "data", "docs")
STATE_DIR = os.path.join(ROOT, "data", "state")
UPLOAD_DIR = os.path.join(STATE_DIR, "uploads")
SAMPLE_REG = os.path.join(ROOT, "data", "samples", "registry.json")
USER_REG = os.path.join(STATE_DIR, "registry_user.json")

STD_LABEL = {"PRC": "中国企业会计准则", "IFRS": "国际财务报告准则", None: "不适用"}
PERIOD_MONTHS = {"H1": 6, "Q3": 9, "FY": 12, "Q1": 3}


def period_progress(period):
    """期间进度（用于「全年计划 × 进度」类条件）：H1=6/12，Q3=9/12，FY=1。"""
    return PERIOD_MONTHS.get(period[4:], 12) / 12.0


def load_registry():
    with open(SAMPLE_REG, encoding="utf-8") as f:
        reg = json.load(f)
    for d in reg["docs"]:
        d["path"] = os.path.join(DOCS_DIR, d["file"])
        d["builtin"] = True
    if os.path.exists(USER_REG):
        with open(USER_REG, encoding="utf-8") as f:
            user = json.load(f)
        for cid, c in user.get("companies", {}).items():
            if cid in reg["companies"]:
                for p in c.get("periods", []):
                    if p not in reg["companies"][cid]["periods"]:
                        reg["companies"][cid]["periods"].append(p)
            else:
                reg["companies"][cid] = c
        for d in user.get("docs", []):
            d["path"] = os.path.join(UPLOAD_DIR, d["file"])
            d["builtin"] = False
            reg["docs"].append(d)
        reg["period_labels"].update(user.get("period_labels", {}))
    for c in reg["companies"].values():
        c["periods"].sort(key=period_sort_key)
    return reg


def period_sort_key(p):
    order = {"Q1": 1, "H1": 2, "Q3": 3, "FY": 4, "PLAN": 5}
    return (int(p[:4]), order.get(p[4:], 9))


def period_label(reg, p):
    return reg["period_labels"].get(p, p)


class FactStore:
    def __init__(self, reg=None):
        self.reg = reg or load_registry()
        self.docs = {d["id"]: d for d in self.reg["docs"]}
        self.facts = []
        self.by_key = defaultdict(list)  # (company, period, metric) -> [fact]
        for d in self.reg["docs"]:
            if not os.path.exists(d["path"]):
                continue
            idx = get_index(d["path"])
            for i, f in enumerate(extract(d, idx)):
                f["id"] = f"{d['id']}#{f['metric']}#{f['period_type']}#{i}"
                self._add(f)
        self._fill_yoy()
        self._derive()

    # ------------------------------------------------------------------
    def _add(self, f):
        self.facts.append(f)
        self.by_key[(f["company"], f["period"], f["metric"])].append(f)

    def _fill_yoy(self):
        for f in self.facts:
            if f["yoy"] is None and f["value"] is not None and f.get("prior") and f["metric"] not in (
                    "overseas_share", "gross_margin", "segment_gm", "coal_gm", "div_payout"):
                if isinstance(f["value"], (int, float)) and abs(f["prior"]) > 0:
                    f["yoy"] = f["value"] / f["prior"] - 1
                    f["notes"].append("同比由代码按「本期 ÷ 上年同期 − 1」计算")
            if f["change"] is None and f["value"] is not None and f.get("prior") is not None \
                    and f["metric"] in ("coal_price", "coal_unit_cost", "po_price", "po_cost"):
                f["change"] = f["value"] - f["prior"]

    def candidates(self, company, period, metric):
        out = list(self.by_key.get((company, period, metric), []))
        if not out and period[:4].isdigit():
            out = list(self.by_key.get((company, f"{period[:4]}PLAN", metric), []))
        return out

    def get(self, company, period, metric, standard=None, period_type=None, doc_id=None, prefer=None):
        """按口径选事实。返回 (fact, status, reason)。

        status: ok / missing（数据没提到） / incompatible（有数据但口径不同）
        """
        cands = self.candidates(company, period, metric)
        if period_type:
            cands = [f for f in cands if f["period_type"] == period_type]
        if not cands:
            return None, "missing", f"{period} 的材料中没有找到「{label(metric)}」"
        pool = cands
        if doc_id:
            same = [f for f in pool if f["cite"]["doc_id"] == doc_id]
            if same:
                pool = same
        if standard and standard != "any":
            ok = [f for f in pool if f["standard"] in (standard, None)]
            if not ok:
                stds = sorted({STD_LABEL.get(f["standard"], f["standard"]) for f in pool})
                return None, "incompatible", (
                    f"「{label(metric)}」只有{ '、'.join(stds)}口径的数据，"
                    f"卡片要求{STD_LABEL.get(standard)}口径，不能直接比较")
            pool = ok

        def score(f):
            filled = sum(f.get(k) is not None for k in ("value", "prior", "yoy", "change", "pp"))
            primary = 0 if self.docs.get(f["cite"]["doc_id"], {}).get("source_type") == "公司公告" else 1
            pref = 0 if (not prefer or f["standard"] == prefer) else 1
            return (pref, primary, f["derived"], -filled)

        pool.sort(key=score)
        return pool[0], "ok", ""

    # ------------------------------------------------------------------
    def _derived(self, base, metric, *, value, prior=None, change=None, pp=None, yoy=None, formula,
                 inputs, estimated=False, notes=None, standard=None, period_type=None, period=None):
        f = {
            "id": f"derived#{base['company']}#{period or base['period']}#{metric}#{len(self.facts)}",
            "metric": metric, "company": base["company"], "period": period or base["period"],
            "period_type": period_type or base["period_type"],
            "standard": standard if standard is not None else base["standard"],
            "scope": base.get("scope", "合并"),
            "value": value, "prior": prior, "yoy": yoy, "change": change, "pp": pp, "text": None,
            "raw": {}, "notes": notes or [], "attrs": {}, "checks": [],
            "derived": True, "estimated": estimated, "formula": formula,
            "inputs": [i["id"] for i in inputs],
            "cite": inputs[0]["cite"], "cites": [i["cite"] for i in inputs],
            "source_type": "代码计算",
        }
        self._add(f)
        return f

    def _pick(self, company, period, metric, standard=None, doc_id=None, need_prior=False, table=None):
        cands = [f for f in self.candidates(company, period, metric) if not f["derived"]]
        if standard:
            cands = [f for f in cands if f["standard"] == standard]
        if doc_id:
            cands = [f for f in cands if f["cite"]["doc_id"] == doc_id]
        if table:
            cands = [f for f in cands if f["attrs"].get("table") == table] or cands
        if need_prior:
            cands = [f for f in cands if f["prior"] is not None]
        cands = [f for f in cands if f["period_type"] == "YTD" and f["value"] is not None]
        return cands[0] if cands else None

    def _derive(self):
        comps = self.reg["companies"]
        for cid, comp in comps.items():
            periods = comp["periods"]
            for p in periods:
                docs = [d for d in self.reg["docs"] if d["company"] == cid and d["period"] == p]
                for d in docs:
                    std = d.get("standard")
                    if std != "PRC":
                        continue
                    did = d["id"]
                    # 毛利率 = 1 − 营业成本 ÷ 营业收入（中国企业会计准则，同一份报告）
                    rev = self._pick(cid, p, "revenue", "PRC", did, need_prior=True, table="income_statement") \
                        or self._pick(cid, p, "revenue", "PRC", did, need_prior=True)
                    cost = self._pick(cid, p, "cost", "PRC", did, need_prior=True)
                    if rev and cost:
                        v = 1 - cost["value"] / rev["value"]
                        pr = 1 - cost["prior"] / rev["prior"]
                        self._derived(rev, "gross_margin", value=v, prior=pr, pp=(v - pr) * 100,
                                      formula="毛利率 = 1 − 营业成本 ÷ 营业收入", inputs=[rev, cost],
                                      notes=["中国企业会计准则口径；分母为营业收入（不是营业总收入）"])
                    sell = self._pick(cid, p, "selling_exp", "PRC", did, need_prior=True)
                    if rev and sell:
                        v = sell["value"] / rev["value"]
                        pr = sell["prior"] / rev["prior"]
                        self._derived(rev, "selling_ratio", value=v, prior=pr, pp=(v - pr) * 100,
                                      formula="销售费用率 = 销售费用 ÷ 营业收入", inputs=[rev, sell],
                                      notes=["中国企业会计准则口径「销售费用」，与 H 股「销售及营销开支」口径不同"])
                    # 煤炭业务毛利率（三季报口径）
                    gp = self._pick(cid, p, "coal_gp", "PRC", did)
                    crev = self._pick(cid, p, "coal_rev", "PRC", did)
                    if gp and crev and gp["prior"] and crev["prior"]:
                        v, pr = gp["value"] / crev["value"], gp["prior"] / crev["prior"]
                        self._derived(gp, "coal_gm", value=v, prior=pr, pp=(v - pr) * 100,
                                      formula="煤炭业务毛利率 = 煤炭业务毛利 ÷ 煤炭业务营业收入",
                                      inputs=[gp, crev],
                                      notes=["中国企业会计准则口径，按三季报数据计算；与中报国际财务报告准则口径的分部毛利率不可直接连成趋势"])
                # 经营现金流 ÷ 归母净利润（同一期间、同一准则）
                for std in ("PRC", "IFRS"):
                    ocf = self._pick(cid, p, "ocf", std)
                    np_ = self._pick(cid, p, "np_parent", std)
                    if ocf and np_:
                        self._derived(ocf, "ocf_to_np", value=ocf["value"] / np_["value"],
                                      formula="经营活动现金流量净额 ÷ 归母净利润", inputs=[ocf, np_],
                                      standard=std)
                # 吨煤毛利 = 售价 − 单位销售成本（同一份报告）
                for d in docs:
                    pr_ = self._pick(cid, p, "coal_price", doc_id=d["id"])
                    uc = self._pick(cid, p, "coal_unit_cost", doc_id=d["id"])
                    if pr_ and uc and pr_["prior"] is not None and uc["prior"] is not None:
                        v, pv = pr_["value"] - uc["value"], pr_["prior"] - uc["prior"]
                        self._derived(pr_, "coal_margin_ton", value=v, prior=pv, change=v - pv,
                                      formula="吨煤毛利 = 自产商品煤综合售价 − 自产商品煤单位销售成本（同一份报告）",
                                      inputs=[pr_, uc],
                                      notes=[uc["notes"][0]] if uc["notes"] else [])
            # 单季推算：本期累计 − 中期累计（同一准则才算）
            for p in periods:
                if not p.endswith("Q3"):
                    continue
                h1 = p[:4] + "H1"
                rq, cq = self._pick(cid, p, "revenue", "PRC", need_prior=True, table="income_statement"), \
                    self._pick(cid, p, "cost", "PRC", need_prior=True)
                rh, ch = self._pick(cid, h1, "revenue", "PRC", need_prior=True), \
                    self._pick(cid, h1, "cost", "PRC", need_prior=True)
                if rq and cq and rh and ch:
                    rv, cv = rq["value"] - rh["value"], cq["value"] - ch["value"]
                    rp, cp = rq["prior"] - rh["prior"], cq["prior"] - ch["prior"]
                    v, pv = 1 - cv / rv, 1 - cp / rp
                    self._derived(rq, "gross_margin_q", value=v, prior=pv, pp=(v - pv) * 100,
                                  formula="单季毛利率 = 1 − (前三季度营业成本 − 上半年营业成本) ÷ (前三季度营业收入 − 上半年营业收入)",
                                  inputs=[rq, cq, rh, ch], estimated=True, period_type="Q",
                                  notes=["推算值：由累计数相减得到，非公司直接披露"])
                # 单季煤价推算：(累计售价×累计销量 − 中期售价×中期销量) ÷ (累计销量 − 中期销量)
                pq = self._pick(cid, p, "coal_price")
                ph = self._pick(cid, h1, "coal_price")
                vq = [f for f in self.candidates(cid, p, "coal_sales_self") if f.get("change") is not None]
                vh = [f for f in self.candidates(cid, h1, "coal_sales_self") if f.get("change") is not None]
                if pq and ph and vq and vh:
                    vq, vh = vq[0], vh[0]
                    dv, dvp = vq["value"] - vh["value"], vq["prior"] - vh["prior"]
                    if dv > 0 and dvp > 0:
                        v = (pq["value"] * vq["value"] - ph["value"] * vh["value"]) / dv
                        pv = (pq["prior"] * vq["prior"] - ph["prior"] * vh["prior"]) / dvp
                        self._derived(pq, "coal_price_q", value=v, prior=pv, change=v - pv,
                                      formula="单季售价 ≈ (前三季度售价×销量 − 上半年售价×销量) ÷ (前三季度销量 − 上半年销量)",
                                      inputs=[pq, vq, ph, vh], estimated=True, period_type="Q",
                                      notes=["推算值：由累计数相减得到，非公司直接披露；上半年数据来自 H 股中期业绩（经营数据，与会计准则无关）"])

    # ------------------------------------------------------------------
    def facts_for(self, company, period=None):
        return [f for f in self.facts if f["company"] == company and (period is None or f["period"] == period)]

    def docs_for(self, company, period=None):
        return [d for d in self.reg["docs"] if d["company"] == company and (period is None or d["period"] == period)]
