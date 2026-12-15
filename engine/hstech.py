"""恒生科技 50 家投资备忘录：读取、拆章节、校验。

原则：备忘录 Markdown 是内容标准。这里只做「拆分与标注」，不重算、不改写任何数字、
结论标签、股本口径和缺失标记。界面上的结论与计数都直接取自 Markdown 原文，并在启动时
互相校验（单家结论行 ↔ 核对表逐行 ↔ 总览表 ↔ 总览「概括」与任务给定的合计）。
"""
import glob
import os
import re
from functools import lru_cache

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HS_DIR = os.path.join(ROOT, "data", "hstech")
MEMO_DIR = os.path.join(HS_DIR, "memos")
OVERVIEW_MD = os.path.join(HS_DIR, "恒生科技_50家备忘录总览.md")

VERDICTS = ["符合预期", "不及预期", "显著不及预期", "暂无法验证"]
LABELS = ["维持", "维持，但部分假设不及预期", "不及预期", "部分假设不及预期", "显著不及预期"]

# 恒生指数公司 2026-11-20 季度检讨后的 50 只成份股（任务说明给定的名单，按指数行业）
INDEX_CONSTITUENTS = {
    "资讯科技业": ["0700", "1810", "9999", "0981", "0992", "1347", "2382", "9660", "0020", "2513", "6869", "0522",
                  "2018", "9880", "0100", "3308", "6082", "0285", "2525", "2577", "9903", "6809", "3896", "2475",
                  "1729", "9698", "3317", "9678", "2706"],
    "非必需性消费": ["9988", "3690", "1211", "9888", "9618", "9961", "1024", "9868", "0300", "2015", "6690", "9626",
                   "9863", "9866", "1698"],
    "工业": ["3750", "1888", "0148", "2476"],
    "医疗保健业": ["6618", "0241"],
}

# 「互联网平台」是本工作台的阅读分组，不是指数行业分类：以互联网平台业务（电商、本地生活、
# 搜索与广告、游戏与社交、内容与视频、在线旅游、在线医药）为主营的公司。
INTERNET_PLATFORMS = ["0700", "9999", "9988", "3690", "9888", "9618", "9961", "1024", "9626", "1698", "6618", "0241"]
INTERNET_NOTE = "本工作台的阅读分组：以电商、本地生活、搜索与广告、游戏与社交、内容与视频、在线旅游或在线医药等互联网平台业务为主营的公司，共 12 家；不是恒生指数公司的行业分类。"

# 核对表结论单元格本身就是四种结论之一。这里留空，不再用页面临时说明改计数。
VERDICT_OVERRIDES = {}

GENERIC_DISCLAIMER = re.compile(r"模拟示例[：:]\s*不代表任何真实基金观点，也不构成投资建议。\s*")
DATA_DATE = re.compile(r"^数据截至\s*2026-12-13。\s*")
SECONDARY_HINT = re.compile(r"二手|媒体报道|新闻报道|财联社|第三方|etnet|Yahoo|新浪|腾讯证券行情|gtimg|基本面")


def _cells(row):
    return [c.strip() for c in row.strip().strip("|").split("|")]


def _verdict_of(cell):
    for v in VERDICTS:
        if cell.startswith(v):
            return v
    return None


@lru_cache(maxsize=1)
def load_overview():
    text = open(OVERVIEW_MD, encoding="utf-8").read()
    rows = []
    for line in text.splitlines():
        if not re.match(r"^\|\s*\d+\s*\|", line):
            continue
        c = _cells(line)
        counts = [int(x) for x in re.findall(r"\d+", c[6])]
        rows.append({
            "idx": int(c[0]), "code": c[1], "name": c[2], "industry": c[3], "period": c[4], "label": c[5],
            "counts_raw": c[6], "counts": dict(zip(VERDICTS, counts)),
            "close": c[7], "mcap": c[8], "multiple": c[9], "summary": c[10],
            "internet": c[1] in INTERNET_PLATFORMS,
        })
    m = re.search(r"\*\*结论标签分布。\*\*(.+)", text)
    summary_para = m.group(1).strip() if m else ""
    return {"rows": rows, "header": text.split("\n| #")[0], "summary_para": summary_para,
            "notes": re.findall(r"^\*\*(.+?)\*\*\s*(.+)$", text.split("## 概括")[-1], re.M)}


def _split_sections(text):
    parts = re.split(r"^## ", text, flags=re.M)
    head = parts[0]
    secs = []
    for p in parts[1:]:
        title, _, body = p.partition("\n")
        m = re.match(r"(\d+)\.\s*(.+)", title.strip())
        num, name = (int(m.group(1)), m.group(2)) if m else (8, title.strip())
        secs.append({"num": num, "title": name, "md": body.strip("\n")})
    return head, secs


def _key(name):
    for k, pat in [("conclusion", "结论"), ("thesis", "投资逻辑"), ("check", "本期业绩"), ("check", "本季业绩核对"),
                   ("ops", "经营指标"), ("valuation", "估值"), ("catalysts", "催化剂"),
                   ("next", "下一步跟踪"), ("sources", "材料来源")]:
        if name.startswith(pat):
            return k
    return "other"


def _parse_check(md):
    """拆出核对表：硬假设行（编号开头、未标为旁注）计入统计；旁注行与其他内容原样保留。"""
    lines = md.splitlines()
    rows, other, in_table, done = [], [], False, False
    for ln in lines:
        if not done and ln.startswith("| 假设 |"):
            in_table = True
            continue
        if in_table and ln.startswith("|---"):
            continue
        if in_table and ln.startswith("|"):
            c = _cells(ln)
            m = re.match(r"^(要点[一二三四五]|[A-Z]{1,3}\d+)\s*(.*)$", c[0])
            hard = bool(m) and "非硬假设" not in c[0] and "不计入" not in c[0]
            rows.append({"hyp_cell": c[0], "id": m.group(1) if m else None, "name": m.group(2) if m else c[0],
                         "verdict_cell": c[1], "cond_md": c[2], "prev_md": c[3] if len(c) > 3 else "",
                         "hard": hard, "prev_verdict": _verdict_of(c[3]) if len(c) > 3 else None})
            continue
        if in_table:
            in_table, done = False, True
        other.append(ln)
    return rows, "\n".join(other).strip()


def _parse_thesis(md):
    hyps, cases, paras = [], {}, []
    for ln in md.splitlines():
        m = re.match(r"^- \*\*(要点[一二三四五]|[A-Z]{1,3}\d+)\s+(.+?)\*\*[：:]\s*(.*)$", ln)
        if m:
            hyps.append({"id": m.group(1), "name": m.group(2), "condition": m.group(3)})
            continue
        for k, pat in [("weaken", "不及预期的触发条件"), ("refute", "显著不及预期的触发条件"), ("unknown", "暂无法验证的情形")]:
            if ln.startswith("- " + pat):
                cases[k] = ln[2:].split("：", 1)[-1].strip()
    return hyps, cases


VAL_MAIN = re.compile(r"收盘价|市盈率|市销率|估值倍数|历史估值分位|历史分位|同业|缺失|加权平均近似|近似方法说明|^-\s*说明|口径")
VAL_MAIN_START = re.compile(r"^-\s*\*\*?市值|^-\s*市值")


def _parse_valuation(md):
    """估值：正文给倍数和口径；「### 计算底稿」之后的股本、汇率、利润桥默认折叠。
    只做分组，不改一个字。"""
    if "### 计算底稿" in md:
        main, _, detail = md.partition("### 计算底稿")
        main = main.strip("\n")
        detail = ("### 计算底稿\n" + detail).strip("\n")
        return {
            "main_md": main,
            "detail_md": detail,
            "n_main": len([ln for ln in main.splitlines() if ln.strip()]),
            "n_detail": len([ln for ln in detail.splitlines() if ln.startswith("- ")]),
        }
    items, cur = [], None
    for ln in md.splitlines():
        if not ln.strip():
            continue
        if ln.startswith("- "):
            cur = {"md": ln, "children": []}
            items.append(cur)
        elif cur is not None:
            cur["children"].append(ln)
        else:
            items.append({"md": ln, "children": []})
    main, detail = [], []
    for it in items:
        text = it["md"]
        head = re.sub(r"[*\s-]", "", text)[:24]
        if ("收盘价" in head[:12]) or VAL_MAIN_START.search(text) or re.search(r"市盈率|市销率", text) or \
                re.search(r"历史估值分位|历史分位|同业", head) or \
                re.search(r"加权平均近似|非期末已发行|未单独给出|缺失|缺少|未单列", text) or \
                re.match(r"(说明|注意|敏感性|口径|股本口径|市值近似方法说明|估值口径)", head):
            main.append(it)
        else:
            detail.append(it)
    flat = lambda xs: "\n".join([x["md"]] + x["children"] for x in xs) if False else "\n".join(
        "\n".join([x["md"]] + x["children"]) for x in xs)
    return {"main_md": flat(main), "detail_md": flat(detail), "n_main": len(main), "n_detail": len(detail)}


def _parse_sources(md):
    out = []
    for ln in md.splitlines():
        if not ln.startswith("- "):
            continue
        t = ln[2:].strip()
        m = re.search(r"https?://\S+", t)
        url = m.group(0).rstrip("）)。，,") if m else None
        title = t[:m.start()].strip() if m else t
        date = re.search(r"（(发布|呈交)\s*(\d{4}-\d{2}-\d{2})", t)
        out.append({"text": t, "title": title, "url": url, "date": date.group(2) if date else None,
                    "secondary": bool(re.search(r"二手|媒体报道|新闻报道|财联社", t)),
                    "market_data": bool(re.search(r"收盘价|汇率|行情|Yahoo|etnet|gtimg|新浪", t)),
                    "english": bool(re.search(r"英文|Presentation|Results Presentation", t))})
    return out


PERIOD_PATTERNS = {
    "q2": r"第二季度|第二季|Second Quarter|Q2(?!\d)|2Q|2026-06-30季度",
    "q3": r"九月三十日|9\s*月\s*30\s*日|9月30日|第三季度|三季度|Third Quarter|九個月|九个月|Q3|3Q|2026-09-30",
    "h1": r"六月三十日|6\s*月\s*30\s*日|6月30日|六月底|中期|半年度|半年|Interim|六個月|六个月|H1|2026-06-30",
    "fy": r"十二月三十一日|12\s*月\s*31\s*日|12月31日|年度|全年|Annual|年報|年报|3\s*月\s*31\s*日|三月三十一日",
}


def _period_kind(text):
    if re.search(r"第三季度|9\s*月\s*30|九个月|九個月|2027 财年第二季度|2026-09-30", text):
        return "q3"
    if re.search(r"中期|半年度|六个月|6\s*月\s*30", text):
        return "h1"
    return "q3"


def _tag_sources(sources, cur_kind):
    filings = [s for s in sources if s["url"] and not s["market_data"]]
    for s in sources:
        s["role"] = None
    pres = r"Presentation|演示|簡報|简报"
    def pick(kind, avoid=None, allow_presentation=True):
        cands = [s for s in filings if re.search(PERIOD_PATTERNS[kind], s["title"]) and s is not avoid
                 and not re.search(r"月报表|翌日披露|股本变动|證券變動|每月证券", s["title"])]
        # 演示材料（Presentation、演示）降权：有业绩公告／报告时不选演示材料
        if not allow_presentation:
            cands = [s for s in cands if not re.search(pres, s["title"], re.I)]
        # 业绩公告优先于纯财务报表／附注册
        primary = [s for s in cands if re.search(r"業績|业绩|业绩公告|業績公告", s["title"]) and not re.search(r"財務報表|财务报表|附注|附註", s["title"])]
        if primary:
            cands = primary
        # 业绩公告优先；演示材料排在最后；英文版排在中文版之后
        cands.sort(key=lambda s: (1 if re.search(pres, s["title"], re.I) else 0,
                                  0 if re.search(r"業績公告|业绩公告|業績公佈|业绩公布|業績公布|财务业绩公告|財務業績公告", s["title"]) else 1,
                                  s["english"],
                                  0 if re.search(r"業績|业绩|報告|报告", s["title"]) else 1))
        return cands[0] if cands else None
    cur = pick(cur_kind) or (filings[0] if filings else None)
    if cur:
        cur["role"] = "current"
    # 三季报公司的「上期」优先上一季（Q2），否则退回中期／半年
    if cur_kind == "q3":
        # 先在非演示材料里找上一季／中期业绩公告，都没有时才退回演示材料
        prev = (pick("q2", avoid=cur, allow_presentation=False) or pick("h1", avoid=cur, allow_presentation=False)
                or pick("q2", avoid=cur) or pick("h1", avoid=cur))
    else:
        prev = pick("fy", avoid=cur)
    if prev:
        prev["role"] = "previous"
    annual = pick("fy", avoid=cur)
    if annual and not annual["role"]:
        annual["role"] = "annual"
    return sources


@lru_cache(maxsize=1)
def load_memos():
    ov = {r["code"]: r for r in load_overview()["rows"]}
    memos = {}
    for path in sorted(glob.glob(os.path.join(MEMO_DIR, "*_投资备忘录.md"))):
        fn = os.path.basename(path)
        code = fn.split("_")[0]
        raw = open(path, encoding="utf-8").read()
        head, secs = _split_sections(raw)
        title = re.search(r"^# (.+)$", head, re.M).group(1).strip()
        period_line = ""
        quote = ""
        for ln in head.splitlines():
            if ln.startswith("数据截至"):
                period_line = ln.strip()
            elif ln.startswith(">"):
                quote += ln.lstrip("> ").strip()
        sections = {}
        for s in secs:
            s["key"] = _key(s["title"])
            sections[s["key"]] = s
        concl = sections["conclusion"]["md"]
        bold = re.search(r"\*\*(.+?)\*\*", concl, re.S)
        conclusion = bold.group(1).strip() if bold else ""
        label_m = re.match(r"投资逻辑(.+?)[：:]", conclusion)
        label = label_m.group(1).strip() if label_m else None
        cnt_m = re.search(r"(?:对照结果|逐条核对)(?:（[^）]*）)?[：:]\s*符合预期\s*(\d+)\s*条[，,]\s*不及预期\s*(\d+)\s*条[，,]\s*显著不及预期\s*(\d+)\s*条[，,]\s*暂无法验证\s*(\d+)\s*条", concl)
        stated = dict(zip(VERDICTS, [int(x) for x in cnt_m.groups()])) if cnt_m else None
        rows, check_other = _parse_check(sections["check"]["md"])
        for r in rows:
            r["verdict"] = _verdict_of(r["verdict_cell"])
            r["verdict_source"] = "核对表结论单元格"
            ov_key = (code, r["id"])
            if r["hard"] and ov_key in VERDICT_OVERRIDES:
                o = VERDICT_OVERRIDES[ov_key]
                r["verdict"] = o["verdict"]
                r["verdict_source"] = "同一备忘录的统计说明：" + o["evidence"]
                r["override_ok"] = o["evidence"] in raw
            r["gap_kind"] = "数据没提到" if r["verdict"] == "暂无法验证" and "没提到" in r["verdict_cell"] else None
        hard = [r for r in rows if r["hard"]]
        counted = {v: sum(1 for r in hard if r["verdict"] == v) for v in VERDICTS}
        hyps, cases = _parse_thesis(sections["thesis"]["md"])
        cur_kind = _period_kind(period_line.split("上期")[0])
        sources = _tag_sources(_parse_sources(sections["sources"]["md"]), cur_kind)
        o = ov.get(code, {})
        memos[code] = {
            "code": code, "file": fn, "path": path, "title": title,
            "name": o.get("name"), "industry": o.get("industry"), "period": o.get("period"),
            "overview_label": o.get("label"), "overview_counts": o.get("counts"),
            "close": o.get("close"), "mcap": o.get("mcap"), "multiple": o.get("multiple"), "summary": o.get("summary"),
            "internet": code in INTERNET_PLATFORMS,
            "period_line": DATA_DATE.sub("", period_line), "period_line_raw": period_line,
            "context_note": GENERIC_DISCLAIMER.sub("", quote).strip(), "context_note_raw": quote,
            "conclusion": conclusion, "label": label, "stated_counts": stated, "counted": counted,
            "check_rows": rows, "check_other_md": check_other,
            "hypotheses": hyps, "cases": cases, "period_kind": cur_kind,
            "sections": [{"key": s["key"], "num": s["num"], "title": s["title"], "md": s["md"]} for s in secs],
            "valuation": _parse_valuation(sections["valuation"]["md"]),
            "sources": sources,
        }
    return memos


def validate():
    """内容一致性校验。返回 (ok, problems, summary)。任何不一致都只报告，不改数据。"""
    ov = load_overview()
    memos = load_memos()
    problems = []
    codes = [r["code"] for r in ov["rows"]]
    expected = [c for cs in INDEX_CONSTITUENTS.values() for c in cs]
    if sorted(codes) != sorted(expected):
        problems.append(f"总览代码与成份股名单不一致：多 {sorted(set(codes) - set(expected))}，缺 {sorted(set(expected) - set(codes))}")
    for r in ov["rows"]:
        exp_ind = next(k for k, v in INDEX_CONSTITUENTS.items() if r["code"] in v) if r["code"] in expected else None
        if exp_ind and r["industry"] != exp_ind:
            problems.append(f"{r['code']} 指数行业：总览写「{r['industry']}」，名单为「{exp_ind}」")
    if set(memos) != set(codes):
        problems.append(f"备忘录文件与总览不一致：{sorted(set(codes) ^ set(memos))}")
    for code, m in memos.items():
        secs = [s["key"] for s in m["sections"]]
        need = ["conclusion", "thesis", "check", "ops", "valuation", "catalysts", "next", "sources"]
        if secs != need:
            problems.append(f"{code} 章节不齐或顺序不同：{secs}")
        if m["label"] != m["overview_label"]:
            problems.append(f"{code} 结论标签：备忘录「{m['label']}」，总览「{m['overview_label']}」")
        if m["stated_counts"] != m["counted"]:
            problems.append(f"{code} 结论行计数 {m['stated_counts']} ≠ 核对表逐行计数 {m['counted']}")
        if m["overview_counts"] != m["stated_counts"]:
            problems.append(f"{code} 总览计数 {m['overview_counts']} ≠ 备忘录结论行 {m['stated_counts']}")
        hard = [r for r in m["check_rows"] if r["hard"]]
        if len(hard) != 5:
            problems.append(f"{code} 硬假设行数为 {len(hard)}")
        for r in hard:
            if r["verdict"] is None:
                problems.append(f"{code} {r['id']} 结论单元格「{r['verdict_cell'][:20]}」无法归入四种结论")
            if r.get("override_ok") is False:
                problems.append(f"{code} {r['id']} 计数口径说明在备忘录中找不到")
    totals = {v: sum(m["counted"][v] for m in memos.values()) for v in VERDICTS}
    labels = {}
    for r in ov["rows"]:
        labels[r["label"]] = labels.get(r["label"], 0) + 1
    exp_totals = {"符合预期": 184, "不及预期": 53, "显著不及预期": 2, "暂无法验证": 11}
    exp_labels = {"维持": 24, "维持，但部分假设不及预期": 20, "不及预期": 4, "部分假设不及预期": 1, "显著不及预期": 1}
    if totals != exp_totals:
        problems.append(f"五条硬假设合计 {totals} ≠ 预期 {exp_totals}")
    if labels != exp_labels:
        problems.append(f"结论标签分布 {labels} ≠ 预期 {exp_labels}")
    para = ov["summary_para"]
    for v, n in totals.items():
        if f"{v} {n} 条" not in para:
            problems.append(f"总览「概括」中找不到「{v} {n} 条」")
    summary = {"n_companies": len(memos), "totals": totals, "n_hypotheses": sum(totals.values()),
               "labels": {k: labels.get(k, 0) for k in LABELS}}
    return (not problems), problems, summary


# 同一公司在工作台原有核对卡中有不同结论时，在备忘录页面并列说明，两边都不改。
CROSS_REFS = {
    ("0300", "要点三"): {
        "card": "midea", "hyp": "M3",
        "text": "工作台「逻辑库 → 美的集团」核对卡对同一条假设的规则核对结果为「符合预期」：依据是三季报 PDF 第 12 页合并利润表中的「销售费用」，按营业收入计算的费用率同比下降。本备忘录这里是「暂无法验证」。两处结论并列展示、没有合并；计数按本备忘录原文。",
    },
}


def _url_key(url):
    if not url:
        return None
    m = re.search(r"/listedco/listconews/sehk/(.+?\.pdf)", url, re.I)
    return m.group(1).lower() if m else url.lower().split("://")[-1]


def memo_view(code, registry_docs):
    """返回给前端的备忘录数据：附上本地已收录 PDF 的对应关系，以及跨处差异说明。"""
    m = load_memos().get(code)
    if not m:
        return None
    local = {_url_key(d.get("url")): d["id"] for d in registry_docs if d.get("url")}
    from . import filings
    out = {k: v for k, v in m.items() if k != "path"}
    out["sources"] = [filings.annotate(s, local.get(_url_key(s["url"]))) for s in m["sources"]]
    out["cross_refs"] = {hid: v for (c, hid), v in CROSS_REFS.items() if c == code}
    codes = [r["code"] for r in load_overview()["rows"]]
    i = codes.index(code)
    out["prev_code"] = codes[i - 1] if i > 0 else None
    out["next_code"] = codes[i + 1] if i + 1 < len(codes) else None
    return out


def overview_view():
    ov = load_overview()
    ok, problems, summary = validate()
    head = ov["header"]
    intro = [ln.strip() for ln in head.splitlines() if ln.strip() and not ln.startswith(("#", ">", "数据截至"))]
    notes = [{"title": t.rstrip("。"), "text": x} for t, x in ov["notes"] if not t.startswith("结论标签分布")]
    return {"rows": ov["rows"], "summary": summary, "valid": ok, "problems": problems,
            "industries": list(INDEX_CONSTITUENTS), "internet_note": INTERNET_NOTE,
            "intro": intro, "notes": notes}


_CITE_BRACKET = re.compile(r"［([^［］]*?(?:PDF|页|頁)[^［］]*)］")
_CITE_BARE = re.compile(
    r"((?:本期|上期|中期|年度|年报|年報|经营更新|經營更新|公告|九个月|九個月|第二季度|第三季度|六月底)?\s?PDF(?:\s?(?:摘要|分部表|毛利节))?\s?(?:约)?第\s?\d+(?:\s?[–\-、,，]\s?\d+)*\s?页)"
)



def parse_cite_pages(raw):
    """解析「第 2–3 页」「第 1、6 页」为页码列表（含闭区间展开）。"""
    pm = re.search(r"第\s?(\d+(?:\s?[–\-、,，]\s?\d+)*)\s?页", raw or "")
    if not pm:
        return []
    pages = []
    for part in re.split(r"[、,，]", pm.group(1)):
        m = re.match(r"\s*(\d+)\s*[–\-]\s*(\d+)\s*$", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            lo, hi = min(a, b), max(a, b)
            pages.extend(range(lo, hi + 1))
        else:
            n = re.search(r"\d+", part)
            if n:
                pages.append(int(n.group(0)))
    out = []
    for x in pages:
        if x not in out:
            out.append(x)
    return out

def _cites_in(text, ctx, before=""):
    """与前端 hs.js 同一套括号／裸页码识别。before 是同一行里排在这格前面的文字。"""
    if not text:
        return []
    spans = []
    for m in _CITE_BRACKET.finditer(text):
        inner = m.group(1)
        pages = parse_cite_pages(inner)
        page = pages[0] if pages else None
        snippet = None
        colon = re.search(r"[：:]", inner)
        if colon:
            snippet = inner[colon.end():].strip().strip("「」\" ")
            if not snippet:
                snippet = None
        spans.append({"raw": inner, "page": page, "pages": pages, "snippet": snippet,
                      "ctx": ctx, "around": citation_around((before + " " + text[:m.start()]).strip()),
                      "start": m.start(), "end": m.end()})
    for m in _CITE_BARE.finditer(text):
        if any(s["start"] <= m.start() < s["end"] for s in spans):
            continue
        pages = parse_cite_pages(m.group(1))
        page = pages[0] if pages else None
        spans.append({"raw": m.group(1), "page": page, "pages": pages, "snippet": None,
                      "ctx": ctx, "around": citation_around((before + " " + text[:m.start()]).strip()),
                      "start": m.start(), "end": m.end()})
    return spans


def _walk_md_cites(md, base_ctx):
    """段落、列表、表格的上下文与 hs.js 的 hsMd 对齐。"""
    if not md:
        return []
    out, lines, i = [], md.splitlines(), 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("|") and i + 1 < len(lines) and re.match(r"^\|\s*-", lines[i + 1]):
            i += 2
            while i < len(lines) and lines[i].startswith("|"):
                cells = _cells(lines[i])
                head = cells[0] if cells else ""
                prev = ""
                for c in cells:
                    out.extend(_cites_in(c, base_ctx + " " + head, prev))
                    prev = (prev + " " + c).strip()
                i += 1
            continue
        m = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", ln)
        if m:
            out.extend(_cites_in(m.group(3), base_ctx + " " + m.group(3)))
        elif ln.strip():
            out.extend(_cites_in(ln, base_ctx + " " + ln))
        i += 1
    return out


def iter_cites(memo):
    """备忘录里可点击的引用。核对表两列的上下文与界面一致。"""
    out = []
    for r in memo.get("check_rows") or []:
        # 行名里的指标（毛利率、收入）用来对页面上的格子，不把行名里的门槛数字再拿去搜索
        row_label = re.sub(r"[\d.%％+\-−≥≤<>]", " ", r.get("name") or "")
        out.extend(_cites_in(r.get("cond_md") or "", "本期 " + (r.get("cond_md") or ""), row_label))
        out.extend(_cites_in(r.get("prev_md") or "", "上期 " + (r.get("prev_md") or ""), row_label))
    out.extend(_walk_md_cites(memo.get("check_other_md") or "", "本期"))
    ctx_of = {"conclusion": "结论", "thesis": "投资逻辑", "ops": "本期", "catalysts": "本期", "next": "本期"}
    for sec in memo.get("sections") or []:
        key = sec.get("key")
        if key == "check":
            continue
        if key == "valuation":
            v = memo.get("valuation") or {}
            out.extend(_walk_md_cites(v.get("main_md") or "", "估值"))
            out.extend(_walk_md_cites(v.get("detail_md") or "", "估值"))
            continue
        if key == "sources":
            for s in memo.get("sources") or []:
                out.extend(_cites_in(s.get("text") or "", ""))
            continue
        out.extend(_walk_md_cites(sec.get("md") or "", ctx_of.get(key, key or "")))
    return out


def resolve_cite(memo, raw, ctx=""):
    """把一处引用对应到材料来源。规则与 web/hs.js 的 hsResolve 一致。对不上就返回 None，不猜文件。"""
    sources = memo.get("sources") or []

    def by(role):
        return next((s for s in sources if s.get("role") == role), None)

    raw, ctx = raw or "", ctx or ""
    blob = raw + " " + ctx[:200]
    src, reason = None, ""
    for pat, title_pat, why in (
        (r"经营更新|經營更新", r"经营更新|經營更新", "引用文字点名了这份文件"),
        (r"月报表|月報表|證券變動|股本变动|股本變動", r"月报表|月報表|證券變動|股本", "引用文字点名了这份文件"),
        (r"翌日披露", r"翌日披露", "引用文字点名了这份文件"),
        (r"中期財務報表|中期财务报表", r"中期財務報表|中期财务报表", "引用文字点名了这份文件"),
        (r"中期報告|中期报告", r"中期報告|中期报告", "引用文字点名了这份文件"),
        (r"演示|Presentation", r"Presentation|演示", "引用文字点名了这份文件"),
    ):
        if re.search(pat, raw):
            hit = next((x for x in sources if re.search(title_pat, x.get("title") or "")), None)
            # 同一家同时有「月报表」和「股本变动」时，按引用点名的那一种选文件
            if title_pat == r"月报表|月報表|證券變動|股本":
                if re.search(r"月报表|月報表", raw):
                    hit = next((x for x in sources if re.search(r"月报表|月報表", x.get("title") or "")), hit)
                elif re.search(r"股本变动|股本變動", raw):
                    hit = next((x for x in sources if re.search(r"股本变动|股本變動", x.get("title") or "")), hit)
            if hit:
                src, reason = hit, why
                break
    if src is None and re.search(r"本期", raw):
        src, reason = by("current"), "引用写明「本期」"
    if src is None and re.search(r"上期", raw):
        src, reason = by("previous"), "引用写明「上期」"
    if src is None and re.search(r"中期", raw):
        src = by("current") if memo.get("period_kind") == "h1" else by("previous")
        reason = "引用写明「中期」"
    if src is None and re.search(r"年度|年报|年報|全年", raw):
        src, reason = by("annual") or by("previous"), "引用写明年度文件"
    if src is None:
        for x in sources:
            key = re.sub(r"（.*$", "", x.get("title") or "")
            key = re.sub(r"^\S+\s", "", key)[:10]
            if len(key) >= 6 and key in blob:
                src, reason = x, "上下文写明了文件名"
                break
    if src is None and re.match(r"^上期", ctx):
        src, reason = by("previous"), "出现在「上期」一列"
    if src is None:
        cur = by("current") or (sources[0] if sources else None)
        if cur is not None:
            src, reason = cur, "未写明文件，按本期公告对应"
    if src is None:
        return None, "引用无法对应到具体文件"
    return src, reason


def locate(idx, page, q):
    """在一页 PDF 里找备忘录给出的原文短句（繁简、空白、标点都先规范化）。找不到就返回空，不猜位置。"""
    text = idx.norm(page)
    spans, found, segs = _locate_in_text(text, q)
    return spans, found, segs


def locate_with_context(idx, page, q, around=""):
    """先找原文短句；没有短句或对不上时，再用这句话里的数字在同一页查找。对不上就不标。"""
    text = idx.norm(page)
    spans, found, segs = _locate_in_text(text, q) if (q or "").strip() else ([], [], [])
    if not spans and (around or q):
        extra, labels = _locate_figures(text, (around or "") + " " + (q or ""))
        if extra:
            spans, found = extra, labels
    return spans, found, segs


_FIG_STOP = {
    "事前", "假设", "达到", "未达到", "符合预期", "不及预期", "显著不及预期", "暂无法验证",
    "显著", "门槛", "本期", "上期", "业绩公告", "业绩", "公告", "单季", "同比", "环比",
    "提示", "根据", "其中", "以及", "低于", "高于", "不少于", "不超过", "个百分点",
    "人民币", "港元", "美元", "亿元", "百万元", "千元", "万元", "收入占比", "维持",
    "部分假设", "投资逻辑", "计算底稿", "材料来源",
}


def _locate_in_text(text, q):
    from .textnorm import normalize
    q = (q or "").strip()
    segs = []
    whole = normalize(re.sub(r"[「」“”\"]", "", q))
    if len(whole) >= 4:
        segs.append(whole)
    for part in re.split(r"……|…|\.\.\.|；|;|「|」|“|”|\s{1,}", q):
        p = normalize(part)
        if len(p) >= 3 and p not in segs and (re.search(r"[一-鿿]", p) or len(p) >= 5):
            segs.append(p)
    found, spans = [], []
    for sgm in segs:
        i = text.find(sgm)
        if i >= 0 and not any(a <= i < b for a, b in spans):
            spans.append((i, i + len(sgm)))
            found.append(sgm)
            if sgm == whole:
                break
        if len(spans) >= 8:
            break
    return spans, found, segs


def citation_around(before):
    """引用前面的句子，供和页面上的数字对照。空白压成一格，最多 300 字。"""
    s = re.sub(r"\*\*|`", "", before or "")
    s = re.sub(r"<br\s*/?>", " ", s, flags=re.I)
    s = re.sub(r"\s+", " ", s).strip()
    return s[-300:]


def _page_scale(text):
    """公告表头写明的金额单位，换成「每 1 亿元对应多少个页面单位」。没有写明就不换算。"""
    head = text[:2500]
    if "百万美元" in head or "百萬美元" in head:
        return 100
    if "百万元" in head or "百萬元" in head:
        return 100
    if "人民币千元" in head or "人民幣千元" in head or "千美元" in head or "千港元" in head:
        return 100000
    if "万元" in head and "百万" not in head[:1200]:
        return 10000
    return None


def _to_yi(value, unit):
    return {
        "亿元": value, "亿港元": value, "亿美元": value,
        "百万元": value / 100, "百万美元": value / 100, "百万港元": value / 100,
        "千元": value / 100000, "万元": value / 10000, "元": value / 1e8,
    }.get(unit, value)


def _figures(ctx):
    src = re.sub(r"［[^［］]*］", " ", ctx or "")
    pcts, amts = [], []
    for m in re.finditer(r"[+\-−]?\d+(?:\.\d+)?\s*%", src):
        pcts.append(float(m.group().replace("%", "").replace("−", "-").replace("+", "").replace(",", "")))
    unit = r"亿港元|亿美元|亿元|百万美元|百万港元|百万元|千元|万元|元"
    for m in re.finditer(rf"(\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)\s*({unit})", src):
        amts.append((float(m.group(1).replace(",", "")), m.group(2), m.group(1)))
    # 去重，保留出现顺序
    def uniq(xs, key):
        out, seen = [], set()
        for x in xs:
            k = key(x)
            if k in seen:
                continue
            seen.add(k)
            out.append(x)
        return out
    return uniq(pcts, lambda v: round(v, 4)), uniq(amts, lambda a: (round(a[0], 4), a[1], a[2]))


def _labels(ctx, page):
    src = re.sub(r"［[^［］]*］", " ", ctx or "")
    src = re.sub(r"\*\*|`", "", src)
    words = re.findall(r"[\u4e00-\u9fff]{2,8}", src)
    out = []
    for w in words:
        if w in _FIG_STOP:
            continue
        out.append(w)
        for suf in ("收入", "利润", "盈利", "毛利", "毛利率", "现金流", "净利润", "净额"):
            if suf in w and w != suf:
                out.append(suf)
    seen, labels = set(), []
    for w in out:
        if w in seen or w not in page:
            continue
        seen.add(w)
        labels.append(w)
    return labels


def _find_digits(text, digits):
    """找这串数字。表格经常写成 31,592，并且和下一个格子粘在一起。"""
    if len(digits) < 3:
        return []
    grouped = digits
    if len(digits) > 3:
        parts = []
        rest = digits
        while rest:
            parts.append(rest[-3:])
            rest = rest[:-3]
        grouped = ",".join(reversed(parts))
    hits = []
    prefixes = [r"(?<!\d)"]
    # 30,3271,265：上一格的千分位和这一格粘在一起，逗号前是数字
    if grouped != digits:
        prefixes.append(r"(?<=\d,\d{3})")
    for prefix in prefixes:
        for m in re.finditer(prefix + re.escape(grouped), text):
            hits.append((m.start(), m.end()))
    if grouped != digits:
        for m in re.finditer(r"(?<!\d)" + re.escape(digits), text):
            hits.append((m.start(), m.end()))
    return hits


def _near_label(text, start, labels, window=80):
    if not labels:
        return False
    prev = text[max(0, start - window):start]
    return any(lb in prev for lb in labels)


def _percent_hits(text, target, labels):
    """在本页找出等于这个百分比的位置。表格把数字粘在一起时，只接受长数字末尾、且旁边有指标名的那段。"""
    hits = []
    i = 0
    while True:
        j = text.find("%", i)
        if j < 0:
            break
        i = j + 1
        k = j
        while k > 0 and (text[k - 1].isdigit() or text[k - 1] == "."):
            k -= 1
        chunk = text[k:j]
        if not re.fullmatch(r"\d+(?:\.\d+)?", chunk or ""):
            continue
        cands = [(k, chunk)]
        try:
            full = float(chunk)
        except ValueError:
            continue
        if "." not in chunk and full > 200:
            # 2073361928698% 这种粘连：同比是末尾的短数字
            for n in (1, 2, 3, 4):
                if n < len(chunk):
                    cands.append((j - n, chunk[-n:]))
            if "." in chunk[-4:]:
                pass
        best = None
        for start, s in cands:
            if not re.fullmatch(r"\d+(?:\.\d+)?", s):
                continue
            try:
                val = float(s)
            except ValueError:
                continue
            if abs(val - abs(target)) > 0.051:
                continue
            glued = start > 0 and text[start - 1].isdigit()
            if glued and not _near_label(text, start, labels):
                continue
            if best is None or start < best[0]:
                best = (start, j + 1, s + "%")
        if best:
            hits.append(best)
    # 百分比列有时不写 %，例如毛利 15,216 后面直接是 48.2。全页只有这一处才标，避免从 148.2 里抠出 48.2。
    if not hits and abs(target) >= 1 and abs(abs(target) - round(abs(target))) > 0.05:
        literal = f"{abs(target):.2f}".rstrip("0").rstrip(".")
        if "." in literal and len(literal) >= 4:
            cands = []
            for m in re.finditer(r"(?<!\d)" + re.escape(literal) + r"(?!\d)", text):
                cands.append((m.start(), m.end(), literal))
            if not cands:
                # 15,21648.219,434：48.2 和下一个千分位粘在一起
                for m in re.finditer(r"(?<=\d,\d{3})" + re.escape(literal) + r"(?=\d{1,3},|\D|$)", text):
                    cands.append((m.start(), m.end(), literal))
            if len(cands) == 1:
                hits.append(cands[0])
            elif labels:
                near = [c for c in cands if _near_label(text, c[0], labels)]
                if 1 <= len(near) <= 2:
                    hits.extend(near)
    if not hits:
        return []
    # 多个位置时只留指标名旁边的；仍然多处就放弃
    if len(hits) > 1 and labels:
        near = [h for h in hits if _near_label(text, h[0], labels)]
        if 1 <= len(near) <= 2:
            hits = near
        elif len(near) == 0:
            return []
        else:
            return []
    elif len(hits) > 1:
        return []
    return hits


def _amount_hits(text, value, unit, scale, labels, raw=""):
    forms = []
    shown = f"{value:.4f}".rstrip("0").rstrip(".")
    digits = re.sub(r"\D", "", f"{value:.4f}".split(".")[0] if value >= 1000 and abs(value - round(value)) < 0.01 else "")
    if unit == "元" and value >= 1000:
        forms.append(re.sub(r"\D", "", f"{value:.0f}"))
    yi = _to_yi(value, unit)
    decimals = len(raw.split(".")[1]) if raw and "." in raw else 0
    wide = []
    if scale and value:
        center = yi * scale
        ratio = center / value
        tol = (0.5 * ratio / (10 ** decimals)) if decimals else 0.51
        if decimals and tol > 15:
            # 亿元写成两位小数、公告按千元列示时，只接受能四舍五入回这个数的那一个。多个就只留指标名旁边的。
            cands = []
            for m in re.finditer(r"(?<!\d)\d{1,3}(?:,\d{3})+", text):
                n = int(m.group().replace(",", ""))
                if abs(n - center) <= tol + 1e-6:
                    cands.append((m.start(), m.end(), str(n)))
            if len(cands) == 1:
                wide.extend(cands)
            elif labels:
                wide.extend(c for c in cands if _near_label(text, c[0], labels))
        else:
            lo = int(round(center - tol))
            hi = int(round(center + tol))
            for n in range(max(lo, 100), hi + 1):
                forms.append(str(n))
    if unit in ("百万元", "百万美元", "百万港元") and value >= 100:
        forms.append(str(int(round(value))) if abs(value - round(value)) < 0.51 else "")
    hits_dec = []
    # 「13 亿港元」在叙述里就写成 13亿，不必先换成百万元
    if unit in ("亿元", "亿港元", "亿美元") and 1 <= value < 1000:
        token = (raw or shown).replace(",", "").lstrip("+")
        if token and not token.startswith("0"):
            yi_hits = list(re.finditer(r"(?<!\d)" + re.escape(token) + r"\s*亿", text))
            if len(yi_hits) == 1 or (labels and 1 <= len([m for m in yi_hits if _near_label(text, m.start(), labels)]) <= 2):
                chosen = yi_hits if len(yi_hits) == 1 else [m for m in yi_hits if _near_label(text, m.start(), labels)]
                for m in chosen[:2]:
                    hits_dec.append((m.start(), m.end(), token))
    # 公告若已按百万书写小数，直接找原文里的 116.57，不再换算
    if "." in shown and len(shown) >= 4:
        for m in re.finditer(r"(?<!\d)" + re.escape(shown) + r"(?!\d)", text):
            hits_dec.append((m.start(), m.end(), shown))
    # 备忘录多写一位小数（4,353.92）而公告只印到一位（4,353.9）时，尝试一位小数形式
    if decimals >= 2 and unit in ("百万元", "百万美元", "百万港元", "千元", "万元"):
        one = f"{value:.1f}"
        if one != shown and "." in one:
            forms_one = [one]
            # 页面常带千分位：4,353.9
            if abs(value) >= 1000:
                intpart, frac = one.split(".")
                grouped = ",".join([intpart[max(0, i-3):i] for i in range(len(intpart), 0, -3)][::-1])
                forms_one.append(f"{grouped}.{frac}")
            cands = []
            for form in forms_one:
                cands.extend(re.finditer(r"(?<!\d)" + re.escape(form) + r"(?!\d)", text))
            if len(cands) == 1 or (labels and 1 <= len([m for m in cands if _near_label(text, m.start(), labels)]) <= 2):
                chosen = cands if len(cands) == 1 else [m for m in cands if _near_label(text, m.start(), labels)]
                for m in chosen[:2]:
                    hits_dec.append((m.start(), m.end(), text[m.start():m.end()]))
    # 页面上按原文写出的数字（含千分位会被 _find_digits 吃掉逗号）
    raw_digits = re.sub(r"\D", "", shown if "." in shown and value < 1000 else (str(int(round(value))) if abs(value - round(value)) < 0.051 else shown.replace(".", "")))
    if value >= 1000 and abs(value - round(value)) < 0.051:
        forms.append(str(int(round(value))))
    forms = [f for f in forms if f and len(f) >= 3]
    hits = []
    for form in dict.fromkeys(forms):
        for a, b in _find_digits(text, form):
            hits.append((a, b, form))
    hits.extend(hits_dec)
    hits.extend(wide)
    if not hits:
        return []
    kept = []
    for h in hits:
        followed = h[1] < len(text) and text[h[1]].isdigit()
        comma_group = "," in text[h[0]:h[1]]
        # 31,592 这种千分位本身就是完整数字，后面粘着下一格也不算另一个数
        if followed and not comma_group and not _near_label(text, h[0], labels):
            continue
        kept.append(h)
    hits = kept
    if len(hits) > 1 and labels:
        near = [h for h in hits if _near_label(text, h[0], labels)]
        if 1 <= len(near) <= 2:
            hits = near
        elif len(hits) > 2:
            return []
    elif len(hits) > 2:
        return []
    return hits[:2]


def _locate_figures(text, ctx):
    """用备忘录这句话里的金额和百分比，在已经打开的这一页上找同一数字。找不到就空。"""
    labels = _labels(ctx, text)
    scale = _page_scale(text)
    pcts, amts = _figures(ctx)
    spans, found = [], []
    for pct in pcts:
        for a, b, disp in _percent_hits(text, pct, labels):
            if any(x <= a < y or x < b <= y for x, y in spans):
                continue
            spans.append((a, b))
            found.append(disp)
            if len(spans) >= 4:
                return spans, found
    for val, unit, raw in amts:
        for a, b, disp in _amount_hits(text, val, unit, scale, labels, raw):
            if any(x <= a < y or x < b <= y for x, y in spans):
                continue
            spans.append((a, b))
            found.append(disp)
            if len(spans) >= 4:
                break
    return spans, found


def locate_in_doc(idx, q):
    """备忘录没写页码时：在整份文件里找同时含有全部短句片段的页面（找不到就返回 None，不猜）。"""
    best = None
    for pg in range(1, idx.n_pages + 1):
        spans, found, segs = locate(idx, pg, q)
        parts = [s for s in segs if s != segs[0]] or segs
        if spans and (len(found) >= len(parts) or (segs and found and found[0] == segs[0])):
            return pg, spans, found
        if spans and (best is None or len(found) > len(best[2])):
            best = (pg, spans, found)
    return (None, [], []) if best is None or len(best[2]) < 2 else best
