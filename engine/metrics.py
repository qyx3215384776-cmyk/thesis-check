"""指标目录：每个指标的中文名、单位类型、方向。

金额统一换算为「亿元」，比率统一用小数（0.2546 = 25.46%），同比用小数。
"""

METRICS = {
    # ---- 通用财务 ----
    "revenue": {"label": "营业收入", "kind": "amount"},
    "revenue_q": {"label": "营业收入（单季）", "kind": "amount"},
    "total_revenue": {"label": "营业总收入", "kind": "amount"},
    "cost": {"label": "营业成本", "kind": "amount"},
    "selling_exp": {"label": "销售费用", "kind": "amount"},
    "np_parent": {"label": "归母净利润", "kind": "amount"},
    "np_parent_q": {"label": "归母净利润（单季）", "kind": "amount"},
    "deducted_np": {"label": "扣非归母净利润", "kind": "amount"},
    "deducted_np_q": {"label": "扣非归母净利润（单季）", "kind": "amount"},
    "total_profit_q": {"label": "利润总额（单季）", "kind": "amount"},
    "total_profit": {"label": "利润总额", "kind": "amount"},
    "ocf": {"label": "经营活动现金流量净额", "kind": "amount"},
    "gross_profit": {"label": "毛利", "kind": "amount"},
    "asset_impairment": {"label": "资产减值损失", "kind": "amount"},
    "nonrecurring_total": {"label": "非经常性损益合计", "kind": "amount"},
    # ---- 衍生（由代码计算）----
    "gross_margin": {"label": "毛利率", "kind": "ratio", "derived": True},
    "gross_margin_q": {"label": "毛利率（单季）", "kind": "ratio", "derived": True},
    "selling_ratio": {"label": "销售费用率", "kind": "ratio", "derived": True},
    "ocf_to_np": {"label": "经营现金流 ÷ 归母净利润", "kind": "multiple", "derived": True},
    # ---- 美的 ----
    "domestic_rev": {"label": "中国内地收入", "kind": "amount"},
    "overseas_rev": {"label": "海外收入（其他国家或地区）", "kind": "amount"},
    "overseas_share": {"label": "海外收入占比", "kind": "ratio"},
    "smarthome_rev": {"label": "智能家居业务收入", "kind": "amount"},
    "building_rev": {"label": "楼宇科技收入", "kind": "amount"},
    "robotics_rev": {"label": "机器人与自动化收入", "kind": "amount"},
    "industrial_rev": {"label": "工业技术收入", "kind": "amount"},
    "segment_gm": {"label": "分部毛利率（智能家居）", "kind": "ratio"},
    "selling_mkt_ratio_h": {"label": "销售及营销开支费用率（H股口径）", "kind": "ratio"},
    "deducted_np_note": {"label": "扣非下降原因（公司备注）", "kind": "text"},
    "obm_growth_text": {"label": "海外 OBM 收入增速（管理层表述）", "kind": "text"},
    # ---- 中煤 ----
    "coal_output": {"label": "商品煤产量", "kind": "volume"},
    "coal_sales_self": {"label": "自产商品煤销量", "kind": "volume"},
    "coal_price": {"label": "自产商品煤综合售价", "kind": "price"},
    "coal_unit_cost": {"label": "自产商品煤单位销售成本", "kind": "price"},
    "coal_labor_cost": {"label": "吨煤人工成本", "kind": "price"},
    "coal_margin_ton": {"label": "吨煤毛利（售价 − 单位成本）", "kind": "price", "derived": True},
    "coal_price_q": {"label": "自产商品煤售价（单季）", "kind": "price", "derived": True},
    "coal_gp": {"label": "煤炭业务毛利", "kind": "amount"},
    "coal_rev": {"label": "煤炭业务收入", "kind": "amount"},
    "coal_gm": {"label": "煤炭业务毛利率", "kind": "ratio"},
    "po_sales": {"label": "聚烯烃销量", "kind": "volume"},
    "po_price": {"label": "聚烯烃售价", "kind": "price"},
    "po_cost": {"label": "聚烯烃单位销售成本", "kind": "price"},
    "plan_output": {"label": "全年自产商品煤产销量计划", "kind": "volume"},
    "div_payout": {"label": "派息比例", "kind": "ratio"},
    "mgmt_output_target": {"label": "管理层对全年产量目标的表述", "kind": "text"},
}

KIND_UNIT = {
    "amount": "亿元", "ratio": "%", "multiple": "倍", "volume": "万吨", "price": "元/吨", "text": "",
}


def label(m):
    return METRICS.get(m, {}).get("label", m)


def kind(m):
    return METRICS.get(m, {}).get("kind", "amount")


def fmt_value(m, v):
    """按指标类型格式化数值（只做展示，不做任何判断）。"""
    if v is None:
        return "—"
    k = kind(m)
    if k == "amount":
        return f"{v:,.2f} 亿元"
    if k == "ratio":
        return f"{v * 100:.2f}%"
    if k == "multiple":
        return f"{v:.2f} 倍"
    if k == "volume":
        return f"{v:,.1f} 万吨" if v != int(v) else f"{int(v):,} 万吨"
    if k == "price":
        return f"{v:,.2f} 元/吨" if v != int(v) else f"{int(v):,} 元/吨"
    return str(v)


def fmt_field(m, field, v):
    if v is None:
        return "—"
    if field == "yoy":
        return f"{v * 100:+.2f}%"
    if field == "pp":
        return f"{v:+.2f} 个百分点"
    if field == "change":
        k = kind(m)
        if k == "ratio":
            return f"{v * 100:+.2f} 个百分点"
        return ("+" if v >= 0 else "") + fmt_value(m, v)
    return fmt_value(m, v)
