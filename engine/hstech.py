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

VERDICTS = ["被证实", "被削弱", "被推翻", "无法判断"]
LABELS = ["维持", "维持，但被部分削弱", "被削弱", "被部分削弱", "被推翻"]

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

# 核对表中结论单元格不是四种标准结论之一时，按同一份备忘录原文里的统计说明确定计数口径。
# 每条都必须能在对应 Markdown 中找到 evidence 原文，否则校验失败。
VERDICT_OVERRIDES = {
    ("0300", "M3"): {"verdict": "无法判断",
                     "evidence": "统计说明：为避免双条件假设造成歧义，结论统计采用：被证实 **M2、M4**（2）；被削弱 **M5**（1）；无法判断 **M1、M3**（2）。"},
}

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
    for k, pat in [("conclusion", "结论"), ("thesis", "投资逻辑"), ("check", "本季业绩核对"), ("ops", "经营指标"),
                   ("valuation", "估值"), ("catalysts", "催化剂"), ("next", "下一步跟踪"), ("sources", "材料来源")]:
        if name.startswith(pat):
            return k
    return "other"


def _parse_check(md):
    """拆出核对表：硬假设行（编号开头、未标为旁注）计入统计；旁注行与其他内容原样保留。"""
    lines = md.splitlines()
    rows, other, in_table, done = [], [], False, False
    for ln in lines:
        if not done and ln.startswith("| 假设 | 结论"):
            in_table = True
            continue
        if in_table and ln.startswith("|---"):
            continue
        if in_table and ln.startswith("|"):
            c = _cells(ln)
            hard = bool(re.match(r"^[A-Z]{1,3}\d", c[0])) and "非硬假设" not in c[0] and "不计入" not in c[0]
            m = re.match(r"^([A-Z]{1,3}\d+)\s*(.*)$", c[0])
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
        m = re.match(r"^- \*\*([A-Z]{1,3}\d+)\s*(.+?)\*\*[：:]\s*(.*)$", ln)
        if m:
            hyps.append({"id": m.group(1), "name": m.group(2), "condition": m.group(3)})
            continue
        for k, pat in [("weaken", "事前设定的削弱情形"), ("refute", "事前设定的推翻情形"), ("unknown", "无法判断的情形")]:
            if ln.startswith("- " + pat):
                cases[k] = ln[2:].split("：", 1)[-1].strip()
    return hyps, cases


VAL_MAIN = re.compile(r"收盘价|市盈率|市销率|估值倍数|历史估值分位|历史分位|同业|缺失|加权平均近似|近似方法说明|^-\s*说明|口径")
VAL_MAIN_START = re.compile(r"^-\s*\*\*?市值|^-\s*市值")


def _parse_valuation(md):
    """估值：收盘价、市值、估值倍数、口径说明与缺失项默认展示；股本、汇率、利润桥等输入放进折叠明细。
    只做分组，不改一个字；每一行都会出现在两组之一。"""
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
                re.search(r"加权平均近似|非期末已发行|未单独给出|缺失|缺少", text) or \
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
    "q3": r"九月三十日|9\s*月\s*30\s*日|9月30日|第三季度|三季度|Third Quarter|九個月|九个月|Q3|3Q|2026-09-30",
    "h1": r"六月三十日|6\s*月\s*30\s*日|6月30日|中期|半年度|半年|Interim|六個月|六个月|H1|2026-06-30",
    "fy": r"十二月三十一日|12\s*月\s*31\s*日|12月31日|年度|全年|Annual|年報|年报|3\s*月\s*31\s*日|三月三十一日",
}


def _period_kind(text):
    if re.search(r"第三季度|9\s*月\s*30|九个月|九個月|2027 财年第二季度|2026-09-30", text):
        return "q3"
    if re.search(r"中期|半年度|六个月|6\s*月\s*30", text):
        return "h1"
    return "q3"


def _tag_sources(sources, cur_kind):
    prev_kind = {"q3": "h1", "h1": "fy"}[cur_kind]
    filings = [s for s in sources if s["url"] and not s["market_data"]]
    for s in sources:
        s["role"] = None
    def pick(kind, avoid=None):
        cands = [s for s in filings if re.search(PERIOD_PATTERNS[kind], s["title"]) and s is not avoid
                 and not re.search(r"月报表|翌日披露|股本变动|證券變動|每月证券", s["title"])]
        cands.sort(key=lambda s: (s["english"], 0 if re.search(r"業績|业绩|報告|报告", s["title"]) else 1))
        return cands[0] if cands else None
    cur = pick(cur_kind) or (filings[0] if filings else None)
    if cur:
        cur["role"] = "current"
    prev = pick(prev_kind, avoid=cur)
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
        cnt_m = re.search(r"逐条核对(?:（[^）]*）)?[：:]\s*被证实\s*(\d+)\s*条[，,]\s*被削弱\s*(\d+)\s*条[，,]\s*被推翻\s*(\d+)\s*条[，,]\s*无法判断\s*(\d+)\s*条", concl)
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
            r["gap_kind"] = "数据没提到" if r["verdict"] == "无法判断" and "没提到" in r["verdict_cell"] else None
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
    exp_totals = {"被证实": 184, "被削弱": 53, "被推翻": 2, "无法判断": 11}
    exp_labels = {"维持": 24, "维持，但被部分削弱": 20, "被削弱": 4, "被部分削弱": 1, "被推翻": 1}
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
    ("0300", "M3"): {
        "card": "midea", "hyp": "M3",
        "text": "工作台「逻辑库 → 美的集团」核对卡对同一条假设的规则核对结果为「被证实」：依据是三季报 PDF 第 12 页合并利润表中的「销售费用」，按营业收入计算的费用率同比下降。本备忘录原文记为「无法判断」。两处结论并列展示、未合并；计数按本备忘录原文。",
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
    out = {k: v for k, v in m.items() if k != "path"}
    out["sources"] = [{**s, "local_doc_id": local.get(_url_key(s["url"]))} for s in m["sources"]]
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


def locate(idx, page, q):
    """在一页 PDF 里找备忘录给出的原文短句（繁简、空白、标点都先规范化）。找不到就返回空，不猜位置。"""
    from .textnorm import normalize
    text = idx.norm(page)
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
