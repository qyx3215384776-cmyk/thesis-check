"""把分析师的一段自然语言逻辑拆成几条「可核对的假设」草稿，再由分析师确认。

两条路径：
1. 规则拆分（默认，无需密钥）：按句切分 → 识别指标关键词 → 识别比较方向和阈值 → 生成条件表达式；
2. 大模型拆分（配置了密钥时可选）：模型只能使用指标目录里的指标名，输出后经过
   - 表达式校验（只允许受限语法和已知指标）；
   - 数字校验（输出中不能出现原文没有的数字）；
   不通过的条目会被丢弃并说明原因；模型调用失败时自动退回规则拆分。
"""
import json
import re

from . import llm
from .metrics import METRICS, label
from .rules import validate_expr

# (关键词正则, 指标, 默认字段)
KEYWORDS = [
    (r"海外(收入)?占比|海外.*比重", "overseas_share", "value"),
    (r"海外|外销|其他国家或地区|境外", "overseas_rev", "yoy"),
    (r"国内|内销|中国内地", "domestic_rev", "yoy"),
    (r"楼宇", "building_rev", "yoy"),
    (r"机器人|自动化|库卡", "robotics_rev", "yoy"),
    (r"工业技术", "industrial_rev", "yoy"),
    (r"智能家居", "smarthome_rev", "yoy"),
    (r"单季毛利率", "gross_margin_q", "pp"),
    (r"毛利率", "gross_margin", "pp"),
    (r"(销售|营销)?费用率", "selling_ratio", "pp"),
    (r"扣非", "deducted_np", "yoy"),
    (r"现金含量|现金流.{0,3}(÷|/|除以|比)?.{0,3}(归母)?净利润", "ocf_to_np", "value"),
    (r"经营(活动)?现金流|现金流", "ocf", "yoy"),
    (r"归母净利润|净利润|利润", "np_parent", "yoy"),
    (r"吨煤毛利", "coal_margin_ton", "change"),
    (r"产量", "coal_output", "value"),
    (r"聚烯烃.{0,4}销量", "po_sales", "yoy"),
    (r"聚烯烃.{0,4}(售价|价格)", "po_price", "yoy"),
    (r"聚烯烃.{0,4}成本", "po_cost", "change"),
    (r"单位(销售)?成本|吨煤成本", "coal_unit_cost", "change"),
    (r"(煤价|售价|销售价格)", "coal_price", "change"),
    (r"全年计划|年度计划|全年目标", "plan_output", "value"),
    (r"分红|派息|股息", "div_payout", "value"),
    (r"营业收入|收入", "revenue", "yoy"),
]

PCT = r"(-?\d+(?:\.\d+)?)\s*%"
NUM = r"(-?\d+(?:\.\d+)?)"


def _clauses(text):
    parts = re.split(r"[。；;\n]+", text)
    out = []
    for p in parts:
        p = p.strip(" ，,")
        if len(p) >= 4:
            out.append(p)
    return out


_TAIL = re.compile(r"(科技)?(业务)?(收入|营收)?(增速|增幅)?")


def _metrics_in(clause):
    """返回 [(指标, 默认字段, 起点, 终点)]，按出现位置排序。关键词后的「收入/增速」并入同一指标。"""
    found, taken = [], []
    for rx, m, field in KEYWORDS:
        for mm in re.finditer(rx, clause):
            a, b = mm.span()
            t = _TAIL.match(clause, b)
            if t:
                b = t.end()
            if any(not (b <= x or a >= y) for x, y in taken):
                continue
            taken.append((a, b))
            found.append((a, b, m, field))
            break
    found.sort()
    return [(m, f, a, b) for a, b, m, f in found]


def _condition(clause, metrics):
    """从一句话里识别比较关系，返回 (表达式, 说明) 或 (None, 原因)。所有数字都直接取自原句。"""
    if not metrics:
        return None, "未识别到可核对的指标"
    m, field, a, b = metrics[0]
    # 产量 vs 全年计划
    names = [x[0] for x in metrics]
    if "plan_output" in names and m != "plan_output" and re.search(r"(不低于|不少于|达到|匹配|跟上)", clause):
        return f"{m}.value >= plan_output.value * PROGRESS", f"{label(m)}不低于全年计划 × 期间进度"
    # 两个指标比较：A 高于/快于/覆盖 B
    if len(metrics) >= 2 and re.search(r"(高于|快于|超过|大于|覆盖)", clause) and not re.search(PCT, clause):
        m2, f2 = metrics[1][0], metrics[1][1]
        return f"{m}.{field} > {m2}.{f2}", f"{label(m)}{'同比' if field == 'yoy' else '同比变动'}高于{label(m2)}"
    # 降幅不超过 X 个百分点
    mm = re.search(r"降幅?不超过\s*" + NUM + r"\s*个百分点", clause)
    if mm:
        return f"{m}.pp >= -{mm.group(1)}", f"{label(m)}同比降幅不超过 {mm.group(1)} 个百分点"
    # 降幅不超过 X%
    mm = re.search(r"(降幅|下降|下滑)\s*不超过\s*" + PCT, clause)
    if mm:
        v = float(mm.group(2)) / 100
        return f"{m}.yoy >= -{v:g}", f"{label(m)}同比降幅不超过 {mm.group(2)}%"
    # X% 分红 / 派息
    mm = re.search(PCT + r".{0,4}(分红|派息)", clause)
    if mm and "div_payout" in names:
        return f"div_payout.value >= {float(mm.group(1)) / 100:g}", f"派息比例 ≥ {mm.group(1)}%"
    # 不低于 / 至少 / ≥ X%
    mm = re.search(r"(不低于|至少|不少于|≥|>=|大于等于)\s*" + PCT, clause)
    if mm:
        v = float(mm.group(2)) / 100
        return f"{m}.{field} >= {v:g}", f"{label(m)}{'同比' if field == 'yoy' else ''} ≥ {mm.group(2)}%"
    mm = re.search(r"(高于|超过|大于|>)\s*" + PCT, clause)
    if mm:
        v = float(mm.group(2)) / 100
        return f"{m}.{field} > {v:g}", f"{label(m)}{'同比' if field == 'yoy' else ''} > {mm.group(2)}%"
    mm = re.search(r"(低于|不超过|不高于|≤|<=)\s*" + PCT, clause)
    if mm:
        v = float(mm.group(2)) / 100
        return f"{m}.{field} <= {v:g}", f"{label(m)}{'同比' if field == 'yoy' else ''} ≤ {mm.group(2)}%"
    # 倍数：≥ 1.0
    mm = re.search(r"(不低于|≥|>=|大于等于|至少)\s*" + NUM + r"(?!\s*%)", clause)
    if mm and METRICS[m]["kind"] in ("multiple", "volume", "price"):
        return f"{m}.value >= {mm.group(2)}", f"{label(m)} ≥ {mm.group(2)}"
    # 方向词：必须紧跟在指标后面（8 字以内），避免把「增长要靠海外」误读成「海外增长」
    tail = clause[b:b + 8]
    if re.search(r"不(下降|回落|减少|下滑)", tail):
        return f"{m}.{field} >= 0", f"{label(m)}同比不下降"
    if re.search(r"(下降|回落|压降|降低)", tail):
        return f"{m}.{'pp' if METRICS[m]['kind'] == 'ratio' else field} < 0", f"{label(m)}同比下降"
    if re.search(r"(增长|上升|提升|上涨|回升|正增长)", tail):
        return f"{m}.{field} > 0", f"{label(m)}同比增长"
    return None, f"识别到「{label(m)}」，但没有识别出比较方向或阈值，请补充"


def _strength(expr_why):
    """显式比较（阈值 / 高于）记 2，只有方向词记 1。"""
    expr, _ = expr_why
    if expr is None:
        return 0
    return 1 if re.search(r"(> 0|< 0|>= 0)$", expr) else 2


def rule_split(text):
    drafts, background = [], []
    for sent in _clauses(text):
        subs = [x.strip() for x in re.split(r"[，,：:]", sent) if x.strip()]
        found = []
        for sub in subs:
            metrics = _metrics_in(sub)
            if not metrics:
                continue
            ew = _condition(sub, metrics)
            found.append((sub, metrics, ew, _strength(ew)))
        if not found:
            background.append(sent)
            continue
        conds, notes, display = [], [], []
        for sub, metrics, (expr, why), st in found:
            display += [x[0] for x in metrics]
            if expr and expr not in [c["expr"] for c in conds]:
                conds.append({"id": "abcdefg"[len(conds)], "label": why, "expr": expr})
            elif not expr:
                notes.append(why)
        hid = f"H{len(drafts) + 1}"
        first = next((x for x in found if x[2][0]), found[0])
        display = [d for d in display if d != "plan_output"] + (["plan_output"] if "plan_output" in display else [])
        drafts.append({
            "id": hid,
            "title": label(first[1][0][0]),
            "statement": sent,
            "caliber": "年初至今累计、合并口径（请确认会计准则和取数报表）",
            "where": "",
            "basis": {"standard": "any", "period_type": "YTD"},
            "conditions": conds,
            "needs_review": not conds,
            "note": ("；".join(notes) if notes and not conds else None),
            "display": list(dict.fromkeys(display))[:4],
            "topics": list(dict.fromkeys(label(m) for m in display))[:6],
            "neg_cues": ["下降", "减少", "下滑", "承压", "困难"],
            "pos_cues": ["增长", "提升", "上涨", "改善"],
        })
        if len(drafts) >= 5:
            break
    return {"method": "规则拆分", "hypotheses": drafts, "background": background, "warnings": []}


SYSTEM = """你是买方研究助理。把分析师的投资逻辑拆成 3–5 条可核对的假设。
只输出 JSON：{"hypotheses":[{"title":..., "statement":..., "caliber":..., "conditions":[{"label":..., "expr":...}]}]}
规则：
1. expr 只能使用下列指标名与字段（value/prior/yoy/change/pp），用 Python 比较语法，例如 building_rev.yoy >= 0.05；
2. 百分比写成小数（5% → 0.05）；百分点变化用 pp 字段（降幅不超过 1 个百分点 → gross_margin.pp >= -1）；
3. 绝对不能写出原文没有的数字，也不要自己计算任何数字；全年计划乘进度写成 plan_output.value * PROGRESS；
4. 无法写成条件的内容放进 statement，不要编造条件。
可用指标："""


def llm_split(text):
    catalog = "\n".join(f"- {k}: {v['label']}" for k, v in METRICS.items() if v.get("kind") != "text")
    raw = llm.complete(SYSTEM + "\n" + catalog, text)
    m = re.search(r"\{.*\}", raw, re.S)
    data = json.loads(m.group(0)) if m else {"hypotheses": []}
    out, warnings = [], []
    for i, h in enumerate(data.get("hypotheses", [])[:5]):
        blob = json.dumps(h, ensure_ascii=False)
        bad = llm.guard_numbers(blob, text)
        if bad:
            warnings.append(f"第 {i + 1} 条含原文没有的数字 {bad}，已丢弃")
            continue
        conds = []
        for j, c in enumerate(h.get("conditions", [])):
            err = validate_expr(c.get("expr", ""))
            if err:
                warnings.append(f"第 {i + 1} 条的条件「{c.get('label')}」不合法（{err}），已移除")
                continue
            conds.append({"id": "abcdefg"[j], "label": c.get("label", c["expr"]), "expr": c["expr"]})
        out.append({
            "id": f"H{len(out) + 1}", "title": h.get("title", f"假设 {len(out) + 1}"),
            "statement": h.get("statement", ""), "caliber": h.get("caliber", ""), "where": "",
            "basis": {"standard": "any", "period_type": "YTD"}, "conditions": conds,
            "needs_review": not conds, "display": [], "topics": [],
            "neg_cues": ["下降", "减少", "下滑", "承压", "困难"], "pos_cues": ["增长", "提升", "上涨", "改善"],
        })
    return {"method": "大模型拆分（已做数字与表达式校验）", "hypotheses": out, "background": [], "warnings": warnings}


def split(text, use_llm=True):
    if use_llm and llm.available():
        try:
            r = llm_split(text)
            if r["hypotheses"]:
                return r
            r2 = rule_split(text)
            r2["warnings"] = r["warnings"] + ["大模型未给出可用假设，已改用规则拆分"]
            return r2
        except Exception as e:  # 网络或解析失败：退回规则方案
            r = rule_split(text)
            r["warnings"].append(f"大模型调用失败（{type(e).__name__}），已改用规则拆分")
            return r
    return rule_split(text)
