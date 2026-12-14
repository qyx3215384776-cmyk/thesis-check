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
    assert "LTM 未单列" in memos["0300"]["valuation"]["main_md"]
    assert "中国企业会计准则" in memos["0300"]["valuation"]["main_md"]
    for code, m in memos.items():
        v = m["valuation"]
        body = [ln for ln in hstech._split_sections(open(m["path"], encoding="utf-8").read())[1][4]["md"].splitlines() if ln.strip()]
        shown = (v["main_md"] + "\n" + v["detail_md"]).splitlines()
        assert sorted(body) == sorted(ln for ln in shown if ln.strip()), code  # 估值一节每一行都在，未增删


def test_check_sentences_are_not_rule_templates():
    banned = ("达到事前假设", "未达到事前假设", "事前门槛为", "符合事前要求", "未符合事前要求",
              "达到事前", "计算底稿", "本次不单列", "事先设定", "事先看的是", "事先已经要求",
              "故记为不及预期", "事前主门槛", "数据没提到", "数据不支持", "被数据支持",
              "证实侧", "统计上把", "所以记为")
    for code, m in hstech.load_memos().items():
        text = open(m["path"], encoding="utf-8").read()
        for phrase in banned:
            assert phrase not in text, (code, phrase)
    tencent = hstech.load_memos()["0700"]
    assert "达到 8.00% 这一水平" in tencent["check_rows"][0]["cond_md"]
    assert "没有低于" not in tencent["check_rows"][0]["cond_md"]
    assert "+8.00%" in tencent["check_rows"][0]["cond_md"]
    assert "仍为正增长" in tencent["check_rows"][1]["cond_md"]
    assert "+11.00%" in tencent["check_rows"][1]["cond_md"]
    assert "未计算" not in tencent["valuation"]["main_md"]
    assert "347.200" in tencent["valuation"]["main_md"]
    assert "补齐估值" not in open(tencent["path"], encoding="utf-8").read()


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
    # 百万美元按两位小数写，公告按千美元列示：116.57 对应 116,573，不是别的 11 万
    usd = "千美元收入116,57330,429283.1%毛利20,813"
    spans, found = hstech._locate_figures(usd, "收入 116.57 百万美元，同比 +283.1%")
    assert "116573" in found
    spans, found = hstech._locate_figures(usd, "收入 110.00 百万美元")
    assert spans == []
    # 亿元两位小数、公告为人民币千元：2.77 亿元对应 276,944
    cny = "人民币千元经营活动所得现金流量净额276,944563,475"
    spans, found = hstech._locate_figures(cny, "经营活动所得现金流量净额 2.77 亿元")
    assert "276944" in found
    spans, found = hstech._locate_figures(cny, "经营活动所得现金流量净额 9.99 亿元")
    assert spans == []
    # 上一格千分位和这一格粘在一起：30,327 后面直接是 1,265
    glued = "人民币百万元收入30,3271,265—31,592"
    spans, found = hstech._locate_figures(glued, "海外分部收入 12.65 亿元")
    assert "1265" in found
    spans, found = hstech._locate_figures("人民币百万元303,271,265", "海外分部收入 12.65 亿元")
    assert spans == []
    # 毛利率和下一格粘在一起，且不写百分号：15,216 后面的 48.2
    spans, found = hstech._locate_figures("人民币百万元毛利15,21648.219,434", "毛利率 48.2%")
    assert "48.2" in found
    spans, found = hstech._locate_figures("人民币百万元148.2", "毛利率 48.2%")
    assert spans == []
    # 千元列示、备忘录按亿元两位小数，页面用词是资产净值而不是净资产，数字本身对得上
    nav = "人民币千元资产净值35,025,89234,441,950"
    spans, found = hstech._locate_figures(nav, "净资产（期末） 350.26 亿元")
    assert "35025892" in found


def test_locate_does_not_guess():
    from engine.docindex import get_index
    idx = get_index(os.path.join(hstech.ROOT, "data", "docs", "midea_2026_q3_c.pdf"))
    spans, found, _ = hstech.locate(idx, 2, "公司楼宇科技、机器人与自动化、工业技术年初至报告期末收入分别为 309 亿元")
    assert spans and found
    spans, found, _ = hstech.locate(idx, 2, "这句话不在这一页")
    assert spans == [] and found == []
