"""恒生科技 50 家备忘录：内容一致性测试。python -m pytest -q tests"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import hstech  # noqa: E402

SPEC = {  # 任务说明给定的名单（代码 → 指数行业）
    "资讯科技业": "0700 1810 9999 0981 0992 1347 2382 9660 0020 2513 6869 0522 2018 9880 0100 3308 6082 0285 2525 2577 9903 6809 3896 2475 1729 9698 3317 9678 2706",
    "非必需性消费": "9988 3690 1211 9888 9618 9961 1024 9868 0300 2015 6690 9626 9863 9866 1698",
    "工业": "3750 1888 0148 2476",
    "医疗保健业": "6618 0241",
}


def test_fifty_codes_match_index_list():
    rows = hstech.load_overview()["rows"]
    assert len(rows) == 50
    for ind, codes in SPEC.items():
        assert [r["code"] for r in rows if r["industry"] == ind] == codes.split()


def test_validation_passes():
    ok, problems, summary = hstech.validate()
    assert ok, problems
    assert summary["totals"] == {"符合预期": 184, "不及预期": 53, "显著不及预期": 2, "暂无法验证": 11}
    assert summary["labels"] == {"维持": 24, "维持，但部分假设不及预期": 20, "不及预期": 4, "部分假设不及预期": 1, "显著不及预期": 1}


def test_weakened_and_refuted_companies():
    rows = {r["code"]: r["label"] for r in hstech.load_overview()["rows"]}
    assert sorted(c for c, l in rows.items() if l == "不及预期") == ["0241", "0285", "1810", "6690"]
    assert [c for c, l in rows.items() if l == "部分假设不及预期"] == ["9868"]
    assert [c for c, l in rows.items() if l == "显著不及预期"] == ["1024"]


def test_kuaishou_not_all_refuted():
    m = hstech.load_memos()["1024"]
    v = {r["id"]: r["verdict"] for r in m["check_rows"] if r["hard"]}
    assert v == {"要点一": "显著不及预期", "要点二": "显著不及预期", "要点三": "不及预期", "要点四": "符合预期", "要点五": "不及预期"}
    assert "−11.1%" in m["conclusion"] and "7.90 亿元" in m["conclusion"] and "4.17 亿" in m["conclusion"]


def test_every_memo_has_eight_sections_and_five_hard_rows():
    for code, m in hstech.load_memos().items():
        assert [s["key"] for s in m["sections"]] == ["conclusion", "thesis", "check", "ops", "valuation",
                                                     "catalysts", "next", "sources"], code
        assert sum(r["hard"] for r in m["check_rows"]) == 5, code


def test_side_notes_not_counted():
    memos = hstech.load_memos()
    for code in ("3750", "6690"):
        side = [r for r in memos[code]["check_rows"] if not r["hard"]]
        assert len(side) == 1 and "不计入" in side[0]["hyp_cell"]


def test_periods_are_not_all_q3():
    periods = {r["period"] for r in hstech.load_overview()["rows"]}
    assert "2026 年第三季度" in periods and len(periods) > 5
    assert hstech.load_memos()["0241"]["period"].startswith("截至 2026-09-30 止六个月")


def test_valuation_keeps_caliber_notes_visible():
    memos = hstech.load_memos()
    for code in ("9961", "1698", "9618"):
        assert "加权平均近似，非期末已发行股份" in memos[code]["valuation"]["main_md"], code
    assert "加权平均股数" in memos["9660"]["valuation"]["main_md"]
    assert "LTM：缺失" in memos["0300"]["valuation"]["main_md"]
    for code, m in memos.items():
        v = m["valuation"]
        body = [ln for ln in hstech._split_sections(open(m["path"], encoding="utf-8").read())[1][4]["md"].splitlines() if ln.strip()]
        shown = (v["main_md"] + "\n" + v["detail_md"]).splitlines()
        assert sorted(body) == sorted(ln for ln in shown if ln.strip()), code  # 估值一节每一行都在，未增删


def test_export_is_byte_identical():
    for code, m in hstech.load_memos().items():
        assert open(m["path"], "rb").read() == open(os.path.join(hstech.MEMO_DIR, m["file"]), "rb").read()


def test_legacy_judgment_term_is_gone():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    term = "削" + "弱"  # 旧判定用语，源文件里不再连写
    bad = []
    for dirpath, _, files in os.walk(root):
        if "/.git" in dirpath or "data/cache" in dirpath or "data/hstech/filings" in dirpath:
            continue
        for fn in files:
            if os.path.splitext(fn)[1].lower() not in (".md", ".py", ".js", ".css", ".json", ".html"):
                continue
            if fn == "t2s.json":
                continue
            path = os.path.join(dirpath, fn)
            if term in open(path, encoding="utf-8", errors="ignore").read():
                bad.append(os.path.relpath(path, root))
    assert bad == []


def test_page_numbers_highlight_only_when_the_same_figure_is_there():
    page = "人民币百万元,另有指明者除外)收入207,336192,8698%204,7851%毛利115,911108,7987%"
    spans, found = hstech._locate_figures(page, "营业收入（单季）同比 +8.00%，2,073.36 亿元")
    assert "8%" in found and "207336" in found
    assert any(page[a:b] == "8%" for a, b in spans)
    # 18% 不是 8%，不能把末位 8 标出来
    spans, found = hstech._locate_figures("人民币百万元收入18%", "同比 +8.00%")
    assert spans == []
    # 这句话里的数字这页没有
    spans, found = hstech._locate_figures(page, "经营活动现金流 401.87 亿元，同比 −29.58%")
    assert spans == []


def test_locate_does_not_guess():
    from engine.docindex import get_index
    idx = get_index(os.path.join(hstech.ROOT, "data", "docs", "midea_2026_q3_c.pdf"))
    spans, found, _ = hstech.locate(idx, 2, "公司楼宇科技、机器人与自动化、工业技术年初至报告期末收入分别为 309 亿元")
    assert spans and found
    spans, found, _ = hstech.locate(idx, 2, "这句话不在这一页")
    assert spans == [] and found == []
