"""核对引擎：用规则把假设与事实逐条对照，给出四种结论之一。

- 符合预期：所有可评估条件都满足；
- 不及预期：至少一个条件有数据且不满足（数据不支持）；
- 显著不及预期：命中卡片写明的显著不及预期条件；
- 暂无法验证：需要的数据本期没有披露（数据没提到），或只有口径不可比的数据。

数字比较全部在这里由代码完成。条件写成受限表达式，例如
    building_rev.yoy >= 0.05 and robotics_rev.yoy >= 0.05
    coal_output.value >= plan_output.value * PROGRESS
    deducted_np.yoy >= prev.deducted_np.yoy
解释文本由代码按实际数值生成，不经过模型。
"""
import ast
import operator

from .facts import STD_LABEL, period_progress
from .metrics import fmt_field, kind, label

VERDICTS = ["符合预期", "不及预期", "显著不及预期", "暂无法验证"]
FIELDS = {"value", "prior", "yoy", "change", "pp"}
FIELD_LABEL = {"value": "", "prior": "（上年同期）", "yoy": "同比", "change": "同比增减额", "pp": "同比变动"}

DEFAULT_OPTS = {
    "missing_as_fail": False,       # 朴素基线：把「没提到」当成「不支持」
    "ignore_basis": False,          # 朴素基线：不检查会计准则 / 单位成本构成
}


class Missing:
    def __init__(self, reason, kind="missing"):
        self.reason, self.kind = reason, kind

    def __repr__(self):
        return f"Missing({self.reason})"


class Operand:
    """表达式求值结果：数值 + 展示文本 + 引用的事实。"""

    def __init__(self, value, desc, metric=None, field=None, facts=None):
        self.value, self.desc, self.metric, self.field = value, desc, metric, field
        self.facts = facts or []


_CMP = {ast.Gt: (operator.gt, ">"), ast.GtE: (operator.ge, "≥"), ast.Lt: (operator.lt, "<"),
        ast.LtE: (operator.le, "≤"), ast.Eq: (operator.eq, "="), ast.NotEq: (operator.ne, "≠")}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_BIN_SYM = {ast.Add: "+", ast.Sub: "−", ast.Mult: "×", ast.Div: "÷"}


class Evaluator:
    def __init__(self, store, company, period, prev_period, standard, opts, doc_id=None, period_type=None):
        self.store, self.company, self.period, self.prev = store, company, period, prev_period
        self.standard, self.opts, self.doc_id = standard, opts, doc_id
        self.period_type = period_type
        self.used = []          # 引用到的事实
        self.steps = []         # 每个比较的解释
        self.issues = []        # 缺失 / 口径问题
        self.fields = {}        # 每个指标用到的字段

    # ---- 取数 ----
    def _fact(self, metric, period):
        std = None if self.opts.get("ignore_basis") else self.standard
        pt = "Q" if metric.endswith("_q") else (self.period_type or "YTD")
        if metric in ("mgmt_output_target", "obm_growth_text", "plan_output"):
            pt = None
        f, status, reason = self.store.get(self.company, period, metric, standard=std,
                                           period_type=pt, doc_id=self.doc_id,
                                           prefer=self.opts.get("_prefer"))
        if f is None and std and status == "missing":
            # 不限准则再找一次，仅用于区分「没提到」与「口径不同」
            pass
        return f, status, reason

    def operand(self, node):
        # prev.metric.field
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) \
                and isinstance(node.value.value, ast.Name) and node.value.value.id == "prev":
            metric, field, period = node.value.attr, node.attr, self.prev
            if not period:
                return Missing("没有上一期可比较")
            prefix = f"{period}·"
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            metric, field, period, prefix = node.value.id, node.attr, self.period, ""
        else:
            raise ValueError("不支持的表达式")
        if field not in FIELDS:
            raise ValueError(f"未知字段 {field}")
        f, status, reason = self._fact(metric, period)
        if f is None:
            m = Missing(reason, "incompatible" if status == "incompatible" else "missing")
            self.issues.append(m)
            return m
        v = f.get(field)
        if v is None:
            m = Missing(f"{period} 的「{label(metric)}」没有披露{FIELD_LABEL[field] or '数值'}", "missing")
            self.issues.append(m)
            return m
        self.used.append(f)
        self.fields.setdefault(metric, set()).add(field)
        desc = f"{prefix}{label(metric)}{FIELD_LABEL[field]} {fmt_field(metric, field, v)}"
        if f.get("estimated"):
            desc += "（推算）"
        return Operand(v, desc, metric, field, [f])

    def ev(self, node):
        if isinstance(node, ast.Expression):
            return self.ev(node.body)
        if isinstance(node, ast.BoolOp):
            vals = [self.ev(v) for v in node.values]
            if isinstance(node.op, ast.And):
                if any(v is False for v in vals):
                    return False
                miss = [v for v in vals if isinstance(v, Missing)]
                return miss[0] if miss else True
            if any(v is True for v in vals):
                return True
            miss = [v for v in vals if isinstance(v, Missing)]
            return miss[0] if miss else False
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            v = self.ev(node.operand)
            return v if isinstance(v, Missing) else (not v)
        if isinstance(node, ast.Compare):
            left = self.num(node.left)
            result = True
            for op, comp in zip(node.ops, node.comparators):
                right = self.num(comp)
                if isinstance(left, Missing):
                    return left
                if isinstance(right, Missing):
                    return right
                fn, sym = _CMP[type(op)]
                ok = fn(left.value, right.value)
                rdesc = right.desc if right.desc else self._fmt_const(right.value, left)
                self.steps.append({"text": f"{left.desc} {sym} {rdesc}", "ok": ok,
                                   "facts": [f["id"] for f in left.facts + right.facts]})
                result = result and ok
                left = right
            return result
        raise ValueError("条件必须是比较表达式")

    def _fmt_const(self, v, other):
        if other.metric and other.field:
            return fmt_field(other.metric, other.field, v)
        return f"{v:g}"

    def num(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return Operand(float(node.value), "")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            o = self.num(node.operand)
            return o if isinstance(o, Missing) else Operand(-o.value, f"−{o.desc}" if o.desc else "",
                                                            o.metric, o.field, o.facts)
        if isinstance(node, ast.Name) and node.id == "PROGRESS":
            p = period_progress(self.period)
            return Operand(p, f"期间进度 {p:.2f}")
        if isinstance(node, ast.BinOp):
            a, b = self.num(node.left), self.num(node.right)
            if isinstance(a, Missing):
                return a
            if isinstance(b, Missing):
                return b
            v = _BIN[type(node.op)](a.value, b.value)
            base = a if a.metric else b
            ad = a.desc or f"{a.value:g}"
            bd = b.desc or f"{b.value:g}"
            shown = fmt_field(base.metric, base.field, v) if base.metric else f"{v:g}"
            return Operand(v, f"（{ad} {_BIN_SYM[type(node.op)]} {bd} = {shown}）", base.metric, base.field,
                           a.facts + b.facts)
        return self.operand(node)


def _parse(expr):
    tree = ast.parse(expr, mode="eval")
    for n in ast.walk(tree):
        if not isinstance(n, (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.Compare, ast.Name, ast.Load,
                              ast.Attribute, ast.Constant, ast.BinOp, ast.UnaryOp, ast.USub, ast.Not,
                              ast.Add, ast.Sub, ast.Mult, ast.Div, *_CMP.keys())):
            raise ValueError(f"条件表达式中不允许 {type(n).__name__}")
    return tree


def validate_expr(expr):
    """供编辑器调用：检查表达式语法与指标名。返回错误信息或 None。"""
    from .metrics import METRICS
    try:
        tree = _parse(expr)
    except (SyntaxError, ValueError) as e:
        return f"表达式无法解析：{e}"
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id != "prev":
            if n.value.id not in METRICS:
                return f"未知指标：{n.value.id}"
            if n.attr not in FIELDS:
                return f"未知字段：{n.attr}（可用 value / prior / yoy / change / pp）"
    return None


def _basis_check(used, opts, fields_by_metric=None):
    """跨期 / 跨报告比较时的口径检查：准则一致、单位成本构成一致、累计期间长度一致。"""
    if opts.get("ignore_basis"):
        return None
    from .facts import period_progress
    by_metric = {}
    for f in used:
        by_metric.setdefault(f["metric"], []).append(f)
    for m, fs in by_metric.items():
        flds = (fields_by_metric or {}).get(m, set())
        months = {period_progress(f["period"]) for f in fs if f["period_type"] == "YTD" and not f["period"].endswith("PLAN")}
        if len(months) > 1 and kind(m) in ("amount", "volume") and flds & {"value", "prior"}:
            return (f"「{label(m)}」比较的两期累计期间长度不同（例如前三季度 vs 上半年），"
                    "直接比较累计金额会得出错误结论；请改用同比或单季数")
    for m, fs in by_metric.items():
        periods = {f["period"] for f in fs}
        if len(periods) < 2:
            continue
        stds = {f["standard"] for f in fs if f["standard"]}
        if len(stds) > 1:
            return (f"「{label(m)}」跨期比较的两期分别为"
                    f"{'、'.join(STD_LABEL[s] for s in sorted(stds))}口径，不能直接比较")
        tax = {f["attrs"].get("includes_sales_tax") for f in fs if "includes_sales_tax" in f["attrs"]}
        if len(tax) > 1:
            return f"「{label(m)}」两期报告的单位成本构成不同（一期含销售税金及附加，一期不含），不能跨报告比较"
    return None


def eval_condition(store, cond, company, period, prev_period, standard, opts):
    applies = cond.get("applies_to")
    if applies and period[4:] not in applies:
        return {"id": cond["id"], "label": cond["label"], "status": "na",
                "explain": f"本条只适用于 {'/'.join(applies)} 报告", "steps": [], "facts": []}
    std = cond.get("standard", standard)
    if cond.get("type") == "text":
        f, status, _ = store.get(company, period, cond["metric"])
        if f and f["attrs"].get("direction") == cond.get("direction", "negative"):
            return {"id": cond["id"], "label": cond["label"], "status": "fail",
                    "explain": f"材料中出现相反表态：「{f['text']}」", "steps": [], "facts": [f["id"]],
                    "source_type": store.docs[f["cite"]["doc_id"]].get("source_type")}
        return {"id": cond["id"], "label": cond["label"], "status": "neutral",
                "explain": "本期材料未见相关表态（不影响结论）", "steps": [], "facts": []}
    doc_id = None
    if cond.get("same_doc"):
        first_metric = cond.get("anchor_metric")
        if first_metric:
            f, _, _ = store.get(company, period, first_metric, standard=None if opts.get("ignore_basis") else std)
            doc_id = f["cite"]["doc_id"] if f else None
    ev = Evaluator(store, company, period, prev_period, std, opts, doc_id=doc_id)
    try:
        res = ev.ev(_parse(cond["expr"]))
    except (ValueError, SyntaxError) as e:
        return {"id": cond["id"], "label": cond["label"], "status": "error", "explain": str(e),
                "steps": [], "facts": []}
    used_ids = list(dict.fromkeys(f["id"] for f in ev.used))
    if not isinstance(res, Missing):
        problem = _basis_check(ev.used, opts, ev.fields)
        if problem:
            res = Missing(problem, "incompatible")
    if isinstance(res, Missing):
        status = "fail" if opts.get("missing_as_fail") else res.kind
        return {"id": cond["id"], "label": cond["label"], "status": status,
                "explain": res.reason + ("（基线模式：缺失按不支持处理）" if opts.get("missing_as_fail") else ""),
                "steps": ev.steps, "facts": used_ids}
    return {"id": cond["id"], "label": cond["label"], "status": "pass" if res else "fail",
            "explain": "；".join(("达到：" if s["ok"] else "未达到：") + s["text"] for s in ev.steps),
            "steps": ev.steps, "facts": used_ids}


def evaluate_hypothesis(store, hyp, company, period, prev_period, opts=None):
    opts = {**DEFAULT_OPTS, **(opts or {}), "_prefer": hyp.get("basis", {}).get("prefer")}
    std = hyp.get("basis", {}).get("standard", "any")
    conds = [eval_condition(store, c, company, period, prev_period, std, opts) for c in hyp.get("conditions", [])]
    active = [c for c in conds if c["status"] not in ("na", "neutral")]
    refute = None
    if hyp.get("refute"):
        r = eval_condition(store, {"id": "refute", **hyp["refute"]}, company, period, prev_period, std,
                           {**opts, "missing_as_fail": False})
        refute = r
    signals = []
    for s in hyp.get("signals", []):
        r = eval_condition(store, {"id": "signal", **s}, company, period, prev_period, std,
                           {**opts, "missing_as_fail": False})
        if r["status"] == "pass":
            signals.append({"label": s["label"], "explain": r["explain"], "facts": r["facts"]})

    passes = [c for c in active if c["status"] == "pass"]
    fails = [c for c in active if c["status"] == "fail"]
    gaps = [c for c in active if c["status"] in ("missing", "incompatible", "error")]
    if refute and refute["status"] == "pass":
        verdict, reason = "显著不及预期", "命中显著不及预期条件：" + hyp["refute"]["label"]
    elif fails:
        verdict, reason = "不及预期", "数据不支持：" + "；".join(c["label"] for c in fails)
    elif gaps:
        verdict = "暂无法验证"
        kinds = {c["status"] for c in gaps}
        why = "口径不可比" if kinds == {"incompatible"} else "数据没提到"
        reason = f"{why}：" + "；".join(c["label"] for c in gaps)
        if passes:
            reason += f"（其余 {len(passes)} 个条件已满足，属部分可判断）"
    elif not active:
        verdict, reason = "暂无法验证", "数据没提到：本期报告类型不涉及本条假设所需的披露"
    else:
        verdict, reason = "符合预期", "所有条件均满足"
    facts = []
    for c in conds + ([refute] if refute else []):
        for fid in c.get("facts", []):
            if fid not in facts:
                facts.append(fid)
    for s in signals:
        for fid in s["facts"]:
            if fid not in facts:
                facts.append(fid)
    gap_kind = None
    if verdict == "暂无法验证":
        gap_kind = "口径不可比" if gaps and {c["status"] for c in gaps} == {"incompatible"} else "数据没提到"
    return {
        "hyp_id": hyp["id"], "period": period, "verdict": verdict, "reason": reason,
        "gap_kind": gap_kind, "partial": bool(verdict == "暂无法验证" and passes),
        "conditions": conds, "refute": refute, "signals": signals, "facts": facts,
    }


def prev_period_of(periods, period):
    if period not in periods:
        return None
    i = periods.index(period)
    return periods[i - 1] if i > 0 else None
