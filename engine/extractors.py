"""指标提取层：从公告中按「锚点 + 表格行 / 句式」抽取事实。

原则（沿用「溯表」的做法）：
- 每个事实都带 PDF 页码、原文片段和高亮坐标；
- 找不到就不产出这个事实（留空），绝不猜；
- 抽取只做「读数 + 单位换算」，不做任何判断；判断在 rules.py 里由规则完成；
- 表格行抽出后做算术自洽校验（本期 − 上年同期 = 增减额 等），校验不过的事实会带上警告。

提取器按「公告模板」组织：同一模板的公告（例如 A+H 公司的季度报告）可以复用。
上传新材料时，系统会用每个模板的特征句式自动识别可用的提取器。
"""
import re

from .textnorm import parse_num, to_simplified

MONEY_SCALE = {"千元": 1e-5, "元": 1e-8, "百万元": 1e-2, "亿元": 1.0}

NUMTOK = re.compile(r"^\(?-?[\d,]+(?:\.\d+)?\)?%?$")
NULLTOK = {"—", "——", "–", "-", "不适用", "☆"}


def _rx(p):
    return re.compile(to_simplified(p))


class Ctx:
    """单份文档的提取上下文。"""

    def __init__(self, meta, idx):
        self.meta = meta
        self.idx = idx
        self.facts = []

    # ---------- 基础工具 ----------
    def find(self, pattern, pages=None, nth=0, after=None):
        r = self.idx.search(_rx(pattern), pages)
        if after is not None:
            r = [x for x in r if (x.page, x.start) >= (after.page, after.end)]
        return r[nth] if len(r) > nth else None

    def find_all(self, pattern, pages=None):
        return self.idx.search(_rx(pattern), pages)

    def row(self, anchor, n, pages=None, nth=0, max_skip=0, after=None):
        """找到锚点后，读取其后 n 个数值单元格。返回 (match, [str...], end) 或 None。"""
        m = self.find(anchor, pages, nth, after=after)
        if not m:
            return None
        toks = self.idx.tokens(m.page, m.end, min(m.end + 400, len(self.idx.norm(m.page))))
        vals, end, skipped = [], m.end, 0
        for t, s, e in toks:
            if NUMTOK.match(t) or t in NULLTOK:
                vals.append(None if t in NULLTOK else t)
                end = e
                if len(vals) == n:
                    break
            else:
                if vals or skipped >= max_skip:
                    break
                skipped += 1
        if len(vals) < n:
            return None
        return m, vals, end

    def mk(self, metric, page, start, end, *, value=None, prior=None, yoy=None, change=None,
           pp=None, raw=None, period_type="YTD", standard=None, notes=None, attrs=None,
           period=None, scope="合并", text=None, checks=None):
        f = {
            "metric": metric,
            "company": self.meta["company"],
            "period": period or self.meta["period"],
            "period_type": period_type,
            "standard": standard or self.meta.get("standard"),
            "scope": scope,
            "value": value, "prior": prior, "yoy": yoy, "change": change, "pp": pp,
            "text": text,
            "raw": raw or {},
            "notes": notes or [],
            "attrs": attrs or {},
            "checks": checks or [],
            "derived": False,
            "estimated": False,
            "cite": {
                "doc_id": self.meta["id"], "page": page, "start": start, "end": end,
                "snippet": self.idx.orig_text(page, start, end),
            },
            "source_type": self.meta.get("source_type", "公司公告"),
        }
        self.facts.append(f)
        return f

    # ---------- 数值转换 ----------
    @staticmethod
    def money(s, unit):
        v = parse_num(s)
        return None if v is None else v * MONEY_SCALE[unit]

    @staticmethod
    def pct(s):
        v = parse_num(s)
        return None if v is None else v / 100.0

    @staticmethod
    def num(s):
        return parse_num(s)


def _arith_check(f, value, prior, change, tol):
    """本期 − 上年同期 应等于 增减额（容差 tol），否则记警告。"""
    if None in (value, prior, change):
        return
    ok = abs((value - prior) - change) <= tol
    f["checks"].append({"name": "本期−上年同期=增减额", "ok": ok,
                        "detail": f"{value:g} − {prior:g} = {value - prior:g}，表中增减额 {change:g}"})


def _yoy_check(f, value, prior, yoy, tol=0.0015):
    if None in (value, prior, yoy) or prior == 0:
        return
    calc = value / prior - 1
    ok = abs(calc - yoy) <= tol
    f["checks"].append({"name": "同比与金额自洽", "ok": ok,
                        "detail": f"按金额计算 {calc * 100:.2f}%，公告披露 {yoy * 100:.2f}%"})


# =====================================================================
# 模板一：A+H 公司季度报告（中国企业会计准则）——「主要会计数据和财务指标」表
# 适用：美的三季报、中煤三季报（中煤表格有「调整前/调整后」两列上年数）
# =====================================================================
def tpl_cn_quarterly(c: Ctx):
    meta = c.meta
    restated = bool(c.find("调整前调整后", pages=range(1, 4)))
    if restated:
        _cn_quarterly_restated(c)
    else:
        _cn_quarterly_plain(c)


def _cn_quarterly_plain(c):
    # 美的式：本报告期 | 同比 | 年初至报告期末 | 同比
    for metric, anchor in [
        ("revenue", r"营业收入\(千元\)"),
        ("np_parent", r"归属于上市公司股东的净利润\(千元\)"),
        ("deducted_np", r"归属于上市公司股东的扣除非经常性损益的净利润\(千元\)"),
    ]:
        r = c.row(anchor, 4, pages=range(1, 4))
        if not r:
            continue
        m, v, end = r
        c.mk(metric + "_q", m.page, m.start, end, value=c.money(v[0], "千元"), yoy=c.pct(v[1]),
             period_type="Q", raw={"本报告期": v[0], "同比": v[1]},
             notes=["单季数为公告直接披露（本报告期），非推算"])
        c.mk(metric, m.page, m.start, end, value=c.money(v[2], "千元"), yoy=c.pct(v[3]),
             raw={"年初至报告期末": v[2], "同比": v[3]})
    r = c.row(r"经营活动产生的现金流量净额\(千元\)", 4, pages=range(1, 4))
    if r:
        m, v, end = r
        c.mk("ocf", m.page, m.start, end, value=c.money(v[2], "千元"), yoy=c.pct(v[3]),
             raw={"年初至报告期末": v[2], "同比": v[3]})
    # 管理层对扣非下降的备注
    m = c.find(r"备注:归属于上市公司股东的扣除非经常性损益的净利润同比下降主要由于.{0,120}?所致")
    if m:
        c.mk("deducted_np_note", m.page, m.start, m.end, text=m.snippet, period_type="YTD")
    # 美的：ToB 板块收入句式
    m = c.find(r"楼宇科技、机器人与自动化、工业技术年初至报告期末收入分别为(?P<a>[\d.]+)亿元、(?P<b>[\d.]+)亿元及(?P<c>[\d.]+)亿元,分别同比(?P<da>增长|减少)(?P<ya>[\d.]+)%、(?P<db>增长|减少)(?P<yb>[\d.]+)%及(?P<dc>增长|减少)(?P<yc>[\d.]+)%")
    if m:
        sign = lambda d: 1 if d == "增长" else -1
        for metric, k in [("building_rev", "a"), ("robotics_rev", "b"), ("industrial_rev", "c")]:
            gs, ge = m.span(k)
            c.mk(metric, m.page, m.start, m.end, value=float(m.group(k)),
                 yoy=sign(m.group("d" + k)) * float(m.group("y" + k)) / 100,
                 raw={"收入(亿元)": m.group(k), "同比(%)": m.group("y" + k)},
                 notes=["公告以亿元取整、同比以整数百分比披露"])
    _cn_income_statement(c)
    _cn_nonrecurring(c)


def _cn_quarterly_restated(c):
    # 中煤式：本报告期 | 上年同期(调整前) | 上年同期(调整后) | 增减% | 年初至报告期末 | 上年同期(调整前) | 上年同期(调整后) | 增减%
    for metric, anchor in [
        ("revenue", r"营业收入"),
        ("total_profit", r"利润总额"),
        ("np_parent", r"归属于上市公司股东的净利润"),
        ("deducted_np", r"归属于上市公司股东的扣除非经常性损益的净利润"),
    ]:
        r = c.row(anchor, 8, pages=range(1, 4))
        if not r:
            continue
        m, v, end = r
        note = ["上年同期取「调整后」数（同一控制下企业合并追溯调整）"]
        fq = c.mk(metric + "_q", m.page, m.start, end, value=c.money(v[0], "千元"),
                  prior=c.money(v[2], "千元"), yoy=c.pct(v[3]), period_type="Q",
                  raw={"本报告期": v[0], "上年同期调整前": v[1], "上年同期调整后": v[2], "增减%": v[3]},
                  notes=note + ["单季数为公告直接披露"])
        _yoy_check(fq, fq["value"], fq["prior"], fq["yoy"])
        fy = c.mk(metric, m.page, m.start, end, value=c.money(v[4], "千元"), prior=c.money(v[6], "千元"),
                  yoy=c.pct(v[7]), raw={"年初至报告期末": v[4], "上年同期调整前": v[5],
                                        "上年同期调整后": v[6], "增减%": v[7]}, notes=note)
        _yoy_check(fy, fy["value"], fy["prior"], fy["yoy"])
    r = c.row(r"经营活动产生的现金流量净额", 8, pages=range(1, 4))
    if r:
        m, v, end = r
        vals = [x for x in v if x is not None]
        if len(vals) >= 4:
            f = c.mk("ocf", m.page, m.start, end, value=c.money(vals[-4], "千元"),
                     prior=c.money(vals[-2], "千元"), yoy=c.pct(vals[-1]),
                     raw={"年初至报告期末": vals[-4], "上年同期调整后": vals[-2], "增减%": vals[-1]})
            _yoy_check(f, f["value"], f["prior"], f["yoy"])
    _cn_income_statement(c)


def _cn_income_statement(c):
    """合并利润表：营业总收入、营业收入、营业成本、销售费用（年初至今，合并口径）。"""
    m0 = c.find(r"合并及公司利润表|合并利润表")
    if not m0:
        return
    pages = range(m0.page, m0.page + 2)
    out = {}
    for metric, anchor in [("total_revenue", r"一、营业总收入"), ("revenue", r"其中:营业收入"),
                           ("cost", r"其中:营业成本"), ("selling_exp", r"销售费用")]:
        r = c.row(anchor, 2, pages=pages)
        if not r:
            continue
        m, v, end = r
        val, pri = c.money(v[0], "千元"), c.money(v[1], "千元")
        if metric in ("cost", "selling_exp"):
            val, pri = abs(val), abs(pri)
        notes = ["合并利润表，年初至报告期末，合并口径"]
        if metric == "total_revenue":
            notes.append("营业总收入含利息收入、手续费及佣金收入，不等于营业收入")
        out[metric] = c.mk(metric if metric != "revenue" else "revenue", m.page, m.start, end,
                           value=val, prior=pri, raw={"本期": v[0], "上年同期": v[1]}, notes=notes,
                           attrs={"table": "income_statement"})


def _cn_nonrecurring(c):
    m = c.find(r"非经常性损益项目和金额")
    if not m:
        return
    r = c.row(r"合计", 2, pages=range(m.page, m.page + 1))
    if r:
        mm, v, end = r
        c.mk("nonrecurring_total", mm.page, mm.start, end, value=c.money(v[1], "千元"),
             raw={"年初至报告期末": v[1]})
    r = c.row(r"资产减值损失", 3, pages=range(m.page, m.page + 4))
    if r:
        mm, v, end = r
        f = c.mk("asset_impairment", mm.page, mm.start, end, value=c.money(v[0], "千元"),
                 prior=c.money(v[1], "千元"), raw={"本期": v[0], "上年同期": v[1], "变动": v[2]})
        reason = c.find(r"主要系商誉减值损失增加所致", pages=range(mm.page, mm.page + 1))
        if reason:
            f["notes"].append("变动原因：主要系商誉减值损失增加所致")


# =====================================================================
# 模板二：A 股半年度报告（中国企业会计准则）
# =====================================================================
def tpl_cn_semiannual(c: Ctx):
    m0 = c.find(r"主要会计数据和财务指标")
    pages = range(m0.page, m0.page + 2) if m0 else range(1, 15)
    for metric, anchor in [
        ("revenue", r"营业收入\(千元\)"),
        ("np_parent", r"归属于上市公司股东的净利润\(千元\)"),
        ("deducted_np", r"归属于上市公司股东的扣除非经常性损益的净利润\(千元\)"),
        ("ocf", r"经营活动产生的现金流量净额\(千元\)"),
    ]:
        r = c.row(anchor, 3, pages=pages)
        if not r:
            continue
        m, v, end = r
        f = c.mk(metric, m.page, m.start, end, value=c.money(v[0], "千元"), prior=c.money(v[1], "千元"),
                 yoy=c.pct(v[2]), raw={"本报告期": v[0], "上年同期": v[1], "增减": v[2]})
        _yoy_check(f, f["value"], f["prior"], f["yoy"])
    # 主要财务数据同比变动情况：营业收入/营业成本/销售费用
    m1 = c.find(r"主要财务数据同比变动情况")
    if m1:
        pg = range(m1.page, m1.page + 1)
        for metric, anchor in [("cost", r"营业成本"), ("selling_exp", r"销售费用")]:
            r = c.row(anchor, 3, pages=pg)
            if r:
                m, v, end = r
                f = c.mk(metric, m.page, m.start, end, value=c.money(v[0], "千元"),
                         prior=c.money(v[1], "千元"), yoy=c.pct(v[2]),
                         raw={"本报告期": v[0], "上年同期": v[1], "同比增减": v[2]},
                         notes=["「主要财务数据同比变动情况」表，合并口径"])
                _yoy_check(f, f["value"], f["prior"], f["yoy"])
        r = c.row(r"资产减值损失", 3, pages=pg)
        if r:
            m, v, end = r
            c.mk("asset_impairment", m.page, m.start, end, value=c.money(v[0], "千元"),
                 prior=c.money(v[1], "千元"), raw={"本报告期": v[0], "上年同期": v[1]})


# =====================================================================
# 模板三：美的 H 股中期/年度业绩（国际财务报告准则）——「财务回顾」
# =====================================================================
def tpl_midea_h(c: Ctx):
    is_fy = c.meta["period"].endswith("FY")
    note_rev = "H 股「收入」口径含利息收入等，对应 A 股「营业总收入」，不等于营业收入"
    # 分业务收入（百万元）
    m0 = c.find(r"(按业务划分的收入的绝对金额|收入分业务的绝对金额)")
    if m0:
        pg = range(m0.page, m0.page + 1)
        for metric, anchor in [("smarthome_rev", r"智能家居业务"), ("industrial_rev", r"工业技术"),
                               ("building_rev", r"楼宇科技"), ("robotics_rev", r"机器人与自动化")]:
            r = c.row(anchor, 5, pages=pg, after=m0)
            if r:
                m, v, end = r
                f = c.mk(metric, m.page, m.start, end, value=c.money(v[0], "百万元"),
                         prior=c.money(v[2], "百万元"), yoy=c.pct(v[4]),
                         raw={"本期(百万元)": v[0], "上年同期(百万元)": v[2], "变动": v[4]})
                _yoy_check(f, f["value"], f["prior"], f["yoy"], tol=0.0006)
    # 分地区收入
    m0 = c.find(r"(占收入总额比重)")
    if m0:
        pg = range(m0.page, m0.page + 1)
        for metric, anchor in [("domestic_rev", r"中国内地(?=\d)"), ("overseas_rev", r"其他国家或地区(?=\d)")]:
            r = c.row(anchor, 5, pages=pg)
            if r:
                m, v, end = r
                f = c.mk(metric, m.page, m.start, end, value=c.money(v[0], "百万元"),
                         prior=c.money(v[2], "百万元"), yoy=c.pct(v[4]),
                         raw={"本期(百万元)": v[0], "占比": v[1], "上年同期(百万元)": v[2],
                              "上年占比": v[3], "变动": v[4]}, notes=[note_rev])
                _yoy_check(f, f["value"], f["prior"], f["yoy"], tol=0.0006)
                if metric == "overseas_rev":
                    c.mk("overseas_share", m.page, m.start, end, value=c.pct(v[1]), prior=c.pct(v[3]),
                         pp=(c.num(v[1]) - c.num(v[3])), raw={"占比": v[1], "上年占比": v[3]},
                         notes=["公告披露的占收入总额比重"])
    # 分业务毛利率（智能家居），用于「上期提过本期没再提」
    m0 = c.find(r"按业务划分的毛利绝对金额和毛利率")
    if m0:
        r = c.row(r"智能家居业务", 4, pages=range(m0.page, m0.page + 1), after=m0)
        if r:
            m, v, end = r
            c.mk("segment_gm", m.page, m.start, end, value=c.pct(v[1]), prior=c.pct(v[3]),
                 pp=c.num(v[1]) - c.num(v[3]), raw={"毛利率": v[1], "上年毛利率": v[3]})
        r = c.row(r"总计", 4, pages=range(m0.page, m0.page + 1), after=m0)
        if r:
            m, v, end = r
            c.mk("gross_margin", m.page, m.start, end, value=c.pct(v[1]), prior=c.pct(v[3]),
                 pp=c.num(v[1]) - c.num(v[3]), raw={"毛利率": v[1], "上年毛利率": v[3]},
                 notes=["H 股（国际财务报告准则）口径毛利率，分母为 H 股「收入」", note_rev])
    # 销售及营销开支费用率
    m = c.find(r"销售及营销开支费用率(?P<v>[\d.]+)%,同比(?P<d>降低|提高|增加|上升)(?P<pp>[\d.]+)%")
    if m:
        sign = -1 if m.group("d") == "降低" else 1
        v = float(m.group("v")) / 100
        pp = sign * float(m.group("pp"))
        c.mk("selling_mkt_ratio_h", m.page, m.start, m.end, value=v, pp=pp,
             raw={"费用率": m.group("v"), "同比": m.group("d") + m.group("pp") + "%"},
             notes=["H 股「销售及营销开支」口径（国际财务报告准则），与 A 股「销售费用」口径不同",
                    "公告原文写作「同比降低0.9%」，含义为下降 0.9 个百分点"])
    # 经营活动现金净额（百万元）
    r = c.row(r"经营活动产生的现金净额", 2, pages=range(1, c.idx.n_pages + 1))
    for mm in c.find_all(r"经营活动产生的现金净额(?=[\d,]+[\d,]+)"):
        toks = c.idx.tokens(mm.page, mm.end, mm.end + 40)
        nums = [t for t, s, e in toks[:2] if NUMTOK.match(t)]
        if len(nums) == 2 and "," in nums[0] and len(nums[0].replace(",", "")) <= 6:
            f = c.mk("ocf", mm.page, mm.start, toks[1][2], value=c.money(nums[0], "百万元"),
                     prior=c.money(nums[1], "百万元"), raw={"本期(百万元)": nums[0], "上年同期(百万元)": nums[1]},
                     notes=["财务回顾·现金流"])
            f["yoy"] = f["value"] / f["prior"] - 1 if f["prior"] else None
            f["notes"].append("同比由代码按金额计算")
            break
    # 年度：归属于本公司拥有人的利润（财务摘要）
    if is_fy:
        r = c.row(r"归属于本公司拥有人的利润", 3, pages=range(1, 3))
        if r:
            m, v, end = r
            c.mk("np_parent", m.page, m.start, end, value=c.money(v[0], "百万元"),
                 prior=c.money(v[1], "百万元"), yoy=c.pct(v[2]),
                 raw={"本年(百万元)": v[0], "上年(百万元)": v[1], "变动": v[2]})


# =====================================================================
# 模板四：美的投资者关系活动记录表
# =====================================================================
def tpl_midea_ir(c: Ctx):
    m = c.find(r"(?P<q>\d{4}年第[一二三四]季度),公司海外OBM业务收入同比增长(?P<t>超过\d+%)")
    if m:
        c.mk("obm_growth_text", m.page, m.start, m.end, text=m.snippet, period_type="Q",
             notes=["仅为海外 OBM（自有品牌）口径，不能替代海外总收入"], attrs={"qualitative": True})


# =====================================================================
# 模板五：中煤季度报告（中国企业会计准则）——生产经营数据与分部表
# =====================================================================
def tpl_chinacoal_q(c: Ctx):
    tpl_cn_quarterly(c)
    m0 = c.find(r"主要生产经营数据")
    if m0:
        pg = range(m0.page, m0.page + 1)
        r = c.row(r"\(一\)商品煤产量万吨", 3, pages=pg)
        if r:
            m, v, end = r
            f = c.mk("coal_output", m.page, m.start, end, value=c.num(v[0]), prior=c.num(v[1]),
                     yoy=c.pct(v[2]), raw={"本期": v[0], "上年同期": v[1], "变化%": v[2]})
            _yoy_check(f, f["value"], f["prior"], f["yoy"], tol=0.0006)
        r = c.row(r"其中:自产商品煤万吨", 3, pages=pg)
        if r:
            m, v, end = r
            c.mk("coal_sales_self", m.page, m.start, end, value=c.num(v[0]), prior=c.num(v[1]),
                 yoy=c.pct(v[2]), raw={"本期": v[0], "上年同期": v[1], "变化%": v[2]})
    _chinacoal_price_cost(c, quarterly=True)
    # 煤炭业务毛利（亿元，句式）
    m = c.find(r"煤炭业务实现毛利(?P<v>[\d.]+)亿元,比上年同期(?P<p>[\d.]+)亿元增加(?P<c>[\d.]+)亿元,增长(?P<y>[\d.]+)%")
    if m:
        c.mk("coal_gp", m.page, m.start, m.end, value=float(m.group("v")), prior=float(m.group("p")),
             yoy=float(m.group("y")) / 100, raw={k: m.group(k) for k in "vpcy"})
    m = c.find(r"煤炭业务实现营业收入(?P<v>[\d.]+)亿元,比上年同期(?P<p>[\d.]+)亿元")
    if m:
        c.mk("coal_rev", m.page, m.start, m.end, value=float(m.group("v")), prior=float(m.group("p")),
             raw={k: m.group(k) for k in "vp"})
    # 准则差异调节：国际会计准则口径归母净利润
    m0 = c.find(r"不同会计准则编制财务报表的主要差异")
    if m0:
        r = c.row(r"按国际会计准则(?=\d)", 4, pages=range(m0.page, m0.page + 1))
        if r:
            m, v, end = r
            c.mk("np_parent", m.page, m.start, end, value=c.money(v[0], "千元"), prior=c.money(v[1], "千元"),
                 standard="IFRS", raw={"2026年1-9月": v[0], "上年同期(经重述)": v[1]},
                 notes=["来自三季报「不同会计准则编制财务报表的主要差异」调节表"])


def _chinacoal_price_cost(c, quarterly):
    # 价格表：自产商品煤合计 销量 | 价格 | 上年销量 | 上年价格 | 销量增减 | 价格增减 | 销量% | 价格%
    m = c.find(r"一、自产商品煤合计")
    if m:
        r = c.row(r"一、自产商品煤合计", 8, pages=range(m.page, m.page + 1))
        if r:
            mm, v, end = r
            f = c.mk("coal_price", mm.page, mm.start, end, value=c.num(v[1]), prior=c.num(v[3]),
                     change=c.num(v[5]), yoy=c.pct(v[7]),
                     raw={"售价": v[1], "上年售价": v[3], "增减额": v[5], "增减幅%": v[7]},
                     notes=["扣除分部间交易前（抵销分部间销售前）"])
            _arith_check(f, f["value"], f["prior"], f["change"], 0.5)
            f2 = c.mk("coal_sales_self", mm.page, mm.start, end, value=c.num(v[0]), prior=c.num(v[2]),
                      change=c.num(v[4]), yoy=c.pct(v[6]), raw={"销量": v[0], "上年销量": v[2]},
                      notes=["价格表中的销量（扣除分部间交易前）"])
            _arith_check(f2, f2["value"], f2["prior"], f2["change"], 0.5)
    # 单位成本表
    anchor = r"自产商品煤单位销售成本(合计)?(?=\d)"
    hits = [h for h in c.find_all(anchor)]
    for h in hits:
        r = c.row(anchor, 4, pages=range(h.page, h.page + 1))
        if not r:
            continue
        mm, v, end = r
        # 有些表带「占比」列：343.22 100.0 ...；按自洽校验挑选列
        nums = [c.num(x) for x in v]
        toks = c.idx.tokens(mm.page, mm.end, mm.end + 80)
        allnums = [c.num(t) for t, s, e in toks[:8] if NUMTOK.match(t)]
        val = pri = chg = None
        for cand in ([0, 1, 2], [0, 2, 4]):
            if len(allnums) > max(cand):
                a, b, d = (allnums[i] for i in cand)
                if a is not None and b is not None and d is not None and abs((a - b) - d) < 0.05:
                    val, pri, chg = a, b, d
                    break
        if val is None:
            continue
        tbl = c.idx.norm(mm.page)[max(0, mm.start - 700):mm.start]
        includes_tax = "销售税金及附加" in tbl
        f = c.mk("coal_unit_cost", mm.page, mm.start, end, value=val, prior=pri, change=chg,
                 raw={"单位成本": str(val), "上年": str(pri), "增减额": str(chg)},
                 attrs={"includes_sales_tax": includes_tax},
                 notes=["本表单位成本构成含「销售税金及附加」" if includes_tax
                        else "本表单位成本构成不含「销售税金及附加」"])
        _arith_check(f, val, pri, chg, 0.05)
        lab = c.find(r"(人工成本|员工成本)(?P<v>[\d.]+)(?P<p>[\d.]+)", pages=range(mm.page, mm.page + 1))
        if lab:
            t2 = c.idx.tokens(lab.page, lab.start, lab.start + 60)
            ns = [c.num(t) for t, s, e in t2 if NUMTOK.match(t)][:4]
            if len(ns) >= 4 and abs((ns[0] - ns[1]) - ns[2]) < 0.05:
                c.mk("coal_labor_cost", lab.page, lab.start, t2[4][2] if len(t2) > 4 else lab.end,
                     value=ns[0], prior=ns[1], change=ns[2], yoy=ns[3] / 100,
                     raw={"本期": str(ns[0]), "上年": str(ns[1]), "增减额": str(ns[2]), "增减幅%": str(ns[3])})
        break
    # 聚烯烃：价格表 + 单位成本表
    hits = c.find_all(r"一、聚烯烃(?=\d)")
    for h in hits:
        toks = c.idx.tokens(h.page, h.end, h.end + 80)
        ns = [t for t, s, e in toks[:8] if NUMTOK.match(t)]
        if len(ns) >= 8:
            v = [c.num(x) for x in ns[:8]]
            if abs((v[0] - v[2]) - v[4]) < 0.15 and abs((v[1] - v[3]) - v[5]) < 1:
                end = toks[7][2]
                f = c.mk("po_sales", h.page, h.start, end, value=v[0], prior=v[2], change=v[4], yoy=v[6] / 100,
                         raw={"销量": ns[0], "上年销量": ns[2], "增减幅%": ns[6]})
                _arith_check(f, v[0], v[2], v[4], 0.15)
                f = c.mk("po_price", h.page, h.start, end, value=v[1], prior=v[3], change=v[5], yoy=v[7] / 100,
                         raw={"售价": ns[1], "上年售价": ns[3], "增减幅%": ns[7]})
                _arith_check(f, v[1], v[3], v[5], 1)
                continue
        if len(ns) >= 4:
            v = [c.num(x) for x in ns[:4]]
            if abs((v[0] - v[1]) - v[2]) < 1 and v[0] > 1000:
                f = c.mk("po_cost", h.page, h.start, toks[3][2], value=v[0], prior=v[1], change=v[2],
                         yoy=v[3] / 100, raw={"单位成本": ns[0], "上年": ns[1], "增减额": ns[2], "增减幅%": ns[3]})
                _arith_check(f, v[0], v[1], v[2], 1)


# =====================================================================
# 模板六：中煤 H 股中期/年度业绩（国际财务报告准则）
# =====================================================================
def tpl_chinacoal_h(c: Ctx):
    is_fy = c.meta["period"].endswith("FY")
    m = c.find(r"本集团的收入为人民币(?P<v>[\d,.]+)亿元,较\d{4}年(同期)?(?P<d>减少|增加)人民币(?P<c>[\d,.]+)亿元\(即(?P<y>-?[\d.]+)%\)")
    if m:
        c.mk("revenue", m.page, m.start, m.end, value=c.num(m.group("v")), yoy=float(m.group("y")) / 100,
             raw={"收入(亿元)": m.group("v"), "同比": m.group("y")},
             notes=["H 股（国际财务报告准则）「收入」"])
    m = c.find(r"本公司股东应占利润为人民币(?P<v>[\d,.]+)亿元,较\d{4}年(同期)?(?P<d>减少|增加)人民币(?P<c>[\d,.]+)亿元\(即(?P<y>-?[\d.]+)%\)")
    if m:
        c.mk("np_parent", m.page, m.start, m.end, value=c.num(m.group("v")), yoy=float(m.group("y")) / 100,
             raw={"股东应占利润(亿元)": m.group("v"), "同比": m.group("y")})
    r = c.row(r"商品煤产量情况表单位:万吨项目.{0,40}?变化比率\(%\)商品煤产量", 3)
    if r:
        m, v, end = r
        f = c.mk("coal_output", m.page, m.start, end, value=c.num(v[0]), prior=c.num(v[1]), yoy=c.pct(v[2]),
                 raw={"本期": v[0], "上年同期": v[1], "变化%": v[2]})
        _yoy_check(f, f["value"], f["prior"], f["yoy"], tol=0.0006)
    _chinacoal_price_cost(c, quarterly=False)
    m = c.find(r"煤炭业务分部毛利从.{0,30}?的(?P<p>[\d.]+)亿元(增长|下降)(?P<y>[\d.]+)%至(?P<v>[\d.]+)亿元,毛利率从.{0,30}?的(?P<gp>[\d.]+)%(提高|下降)(?P<pp>[\d.]+)个百分点至(?P<g>[\d.]+)%")
    if m:
        sgn = 1 if "增长" in m.group(0)[:60] else -1
        c.mk("coal_gp", m.page, m.start, m.end, value=float(m.group("v")), prior=float(m.group("p")),
             yoy=sgn * float(m.group("y")) / 100, raw={"毛利": m.group("v"), "上年": m.group("p")})
        c.mk("coal_gm", m.page, m.start, m.end, value=float(m.group("g")) / 100, prior=float(m.group("gp")) / 100,
             pp=float(m.group("g")) - float(m.group("gp")),
             raw={"毛利率": m.group("g"), "上年毛利率": m.group("gp")},
             notes=["H 股分部毛利率（国际财务报告准则，抵销分部间销售前）"])
    # 派息（只取本期的分配方案；年度公告里会顺带回顾上一年度的方案，需按年份排除）
    year = c.meta["period"][:4]
    for m in c.find_all(r"按照(截至(?P<y2>\d{4})年12月31日止年度)?(?P<std>国际财务报告(会计)?准则|中国企业会计准则)"
                        r"合并财务报表(截至(?P<y3>\d{4})年12月31日止年度)?(本公司股东应占利润|归属于上市公司股东的净利润)"
                        r"(?P<base>[\d,]+)元的(?P<r>\d+)%计(?P<amt>[\d,]+)元"):
        yrs = {m.group("y2"), m.group("y3")} - {None}
        if yrs and yrs != {year}:
            continue
        before = c.idx.norm(m.page)[max(0, m.start - 30):m.start]
        if not yrs and f"{year}年上半年" not in before:
            continue
        std = "IFRS" if "国际" in m.group("std") else "PRC"
        c.mk("div_payout", m.page, m.start, m.end, value=int(m.group("r")) / 100, standard=std,
             raw={"基数准则": m.group("std"), "基数(元)": m.group("base"), "比例": m.group("r") + "%"},
             notes=[f"派息基数：{'国际财务报告准则' if std == 'IFRS' else '中国企业会计准则'}口径归母净利润"],
             attrs={"base_standard": std})
        break
    # 年度：次年计划
    if is_fy:
        m = c.find(r"全年计划自产商品煤产销量(?P<v>[\d,]+)万吨以上")
        if m:
            year = int(c.meta["period"][:4]) + 1
            c.mk("plan_output", m.page, m.start, m.end, value=c.num(m.group("v")), period=f"{year}PLAN",
                 raw={"计划(万吨)": m.group("v")}, notes=[f"{year} 年全年计划，来自 {c.meta['period'][:4]} 年度业绩公告"])


# =====================================================================
# 模板七：业绩会报道 / 纪要（文本）
# =====================================================================
def tpl_call_notes(c: Ctx):
    hits = c.find_all(r"(?P<s>(但)?完成全年(煤炭)?(产量|生产|产销)(预算)?目标[^。\"”]{0,12}(困难|难度|压力|挑战))")
    # 优先取管理层直接引语（前文有「表示」「称」），而不是记者写的标题
    def _quoted(h):
        before = c.idx.norm(h.page)[max(0, h.start - 300):h.start]
        return ("表示" in before or "称" in before) and "“" in before
    hits.sort(key=lambda h: (not _quoted(h), -(h.end - h.start)))
    m = hits[0] if hits else None
    if m:
        c.mk("mgmt_output_target", m.page, m.start, m.end, text=m.snippet, period_type="YTD",
             attrs={"direction": "negative"}, notes=["管理层表态（业绩会）"])


TEMPLATES = {
    "cn_quarterly": tpl_cn_quarterly,
    "cn_semiannual": tpl_cn_semiannual,
    "midea_h": tpl_midea_h,
    "midea_ir": tpl_midea_ir,
    "chinacoal_q": tpl_chinacoal_q,
    "chinacoal_h": tpl_chinacoal_h,
    "call_notes": tpl_call_notes,
}

# 上传材料时的自动识别：特征句式 → 模板
SIGNATURES = [
    ("chinacoal_q", [r"主要生产经营数据", r"自产商品煤单位销售成本"]),
    ("cn_quarterly", [r"第三季度报告|第一季度报告", r"年初至报告期末"]),
    ("cn_semiannual", [r"半年度报告", r"主要会计数据和财务指标"]),
    ("chinacoal_h", [r"商品煤产量情况表", r"本公司股东应占利润"]),
    ("midea_h", [r"销售及营销开支", r"其他国家或地区"]),
    ("midea_ir", [r"投资者关系活动记录表"]),
    ("call_notes", [r"业绩说明会|业绩会|电话会"]),
]


def detect_templates(idx):
    found = []
    head = "".join(idx.norm(p) for p in range(1, min(idx.n_pages, 60) + 1))
    for name, pats in SIGNATURES:
        if all(re.search(to_simplified(p), head) for p in pats):
            found.append(name)
    if "chinacoal_q" in found and "cn_quarterly" in found:
        found.remove("cn_quarterly")
    return found


def extract(meta, idx):
    c = Ctx(meta, idx)
    for t in meta.get("templates") or detect_templates(idx):
        TEMPLATES[t](c)
    # 文本类模板对所有材料都跑一遍（业绩会表态可能出现在任何纪要里）
    if "call_notes" not in (meta.get("templates") or []):
        tpl_call_notes(c)
    return c.facts
