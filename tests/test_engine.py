"""核心行为测试：python -m pytest -q"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine.facts import FactStore  # noqa: E402
from engine.llm import guard_numbers  # noqa: E402
from engine.rules import eval_condition, evaluate_hypothesis, validate_expr  # noqa: E402
from engine.service import Workspace  # noqa: E402
from engine.splitter import rule_split  # noqa: E402


@pytest.fixture(scope="module")
def ws():
    return Workspace()


def _hyp(ws, card, hid):
    return next(h for h in ws.card(card)["hypotheses"] if h["id"] == hid)


def test_extraction_has_page_and_snippet(ws):
    f, status, _ = ws.store.get("midea", "2026Q3", "ocf")
    assert status == "ok" and f["cite"]["page"] == 2
    assert "40,187,380" in f["cite"]["snippet"]
    assert abs(f["value"] - 401.8738) < 1e-6 and abs(f["yoy"] + 0.2958) < 1e-9


def test_rects_are_on_page(ws):
    f, _, _ = ws.store.get("chinacoal", "2026Q3", "coal_price")
    r = ws.cite_rects(f["cite"]["doc_id"], f["cite"]["page"], f["cite"]["start"], f["cite"]["end"])
    assert r["rects"] and all(0 <= x[0] < x[2] <= r["width"] and 0 <= x[1] < x[3] <= r["height"] for x in r["rects"])


def test_missing_is_not_unsupported(ws):
    """三季报没有分地区收入：必须判「暂无法验证（数据没提到）」，不能因为总收入单季转负就判不及预期。"""
    r = evaluate_hypothesis(ws.store, _hyp(ws, "midea", "M1"), "midea", "2026Q3", "2026H1")
    assert r["verdict"] == "暂无法验证" and r["gap_kind"] == "数据没提到"


def test_unsupported_is_weakened(ws):
    r = evaluate_hypothesis(ws.store, _hyp(ws, "midea", "M5"), "midea", "2026Q3", "2026H1")
    assert r["verdict"] == "不及预期"


def test_q3_verdicts(ws):
    expect = {"M1": "暂无法验证", "M2": "符合预期", "M3": "符合预期", "M4": "符合预期", "M5": "不及预期",
              "C1": "符合预期", "C2": "不及预期", "C3": "符合预期", "C4": "符合预期", "C5": "暂无法验证"}
    for hid, v in expect.items():
        card = "midea" if hid.startswith("M") else "chinacoal"
        r = evaluate_hypothesis(ws.store, _hyp(ws, card, hid), card, "2026Q3", "2026H1")
        assert r["verdict"] == v, (hid, r["reason"])


def test_estimated_quarter_is_flagged(ws):
    f, status, _ = ws.store.get("midea", "2026Q3", "gross_margin_q", period_type="Q")
    assert status == "ok" and f["estimated"] and abs(f["value"] - 0.2597) < 0.0001


def test_cross_standard_rejected(ws):
    c = eval_condition(ws.store, {"id": "x", "label": "x", "expr": "coal_gm.value >= prev.coal_gm.value"},
                       "chinacoal", "2026Q3", "2026H1", "any", {"missing_as_fail": False, "ignore_basis": False})
    assert c["status"] == "incompatible"


def test_unit_cost_composition_rejected(ws):
    c = eval_condition(ws.store, {"id": "x", "label": "x", "expr": "coal_unit_cost.value <= prev.coal_unit_cost.value"},
                       "chinacoal", "2026Q3", "2026H1", "any", {"missing_as_fail": False, "ignore_basis": False})
    assert c["status"] == "incompatible"


def test_cumulative_length_rejected(ws):
    c = eval_condition(ws.store, {"id": "x", "label": "x", "expr": "ocf.value >= prev.ocf.value"},
                       "midea", "2026Q3", "2026H1", "any", {"missing_as_fail": False, "ignore_basis": False})
    assert c["status"] == "incompatible"


def test_total_revenue_not_revenue(ws):
    tr, _, _ = ws.store.get("midea", "2026Q3", "total_revenue")
    rv = [f for f in ws.store.candidates("midea", "2026Q3", "revenue") if f["attrs"].get("table") == "income_statement"][0]
    assert tr["value"] > rv["value"]
    gm, _, _ = ws.store.get("midea", "2026Q3", "gross_margin", standard="PRC")
    assert abs(gm["value"] - (1 - 2738.16572 / rv["value"])) < 1e-6


def test_expression_sandbox():
    assert validate_expr("building_rev.yoy >= 0.05") is None
    assert validate_expr("__import__('os').system('ls')") is not None
    assert validate_expr("unknown_metric.yoy > 0") is not None


def test_number_guard():
    src = "楼宇科技收入同比不低于5%"
    assert guard_numbers('{"expr": "building_rev.yoy >= 0.05"}', src) == []
    assert guard_numbers('{"expr": "building_rev.yoy >= 0.08"}', src) == ["0.08"]


def test_rule_split():
    r = rule_split("海外收入增速应高于国内；合并毛利率同比降幅不超过1个百分点，销售费用率继续下降。")
    exprs = [c["expr"] for h in r["hypotheses"] for c in h["conditions"]]
    assert "overseas_rev.yoy > domestic_rev.yoy" in exprs
    assert "gross_margin.pp >= -1" in exprs and "selling_ratio.pp < 0" in exprs
