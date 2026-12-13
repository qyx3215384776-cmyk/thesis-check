"""PDF 索引：逐页抽取字符，生成规范化文本，并能把规范化文本上的区间换算成 PDF 坐标高亮框。

关键约束：规范化文本由 rawdict 的字符逐个生成（跳过空白），所以第 i 个规范化字符
就是 PDF 上第 i 个非空白字符。缓存只存文本；坐标在需要时按同样顺序重新计算。
"""
import hashlib
import json
import os
import re
from functools import lru_cache

import pymupdf

from .textnorm import WS, norm_char

INDEX_VERSION = 4
_HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(os.path.dirname(_HERE), "data", "cache")


def _iter_chars(page):
    """逐个产出 (字符, bbox, 前面是否有分隔)。分隔 = 空白、换行或新的文字片段，用来切表格单元格。"""
    raw = page.get_text("rawdict")
    for b in raw["blocks"]:
        if b.get("type") != 0:
            continue
        for line in b["lines"]:
            brk = True
            for span in line["spans"]:
                for ch in span["chars"]:
                    c = ch["c"]
                    if c in WS or c == "":
                        brk = True
                        continue
                    yield c, ch["bbox"], brk
                    brk = False


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _is_cjk(ch):
    return "\u3000" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef"


class Match:
    __slots__ = ("doc", "page", "start", "end", "m")

    def __init__(self, doc, page, m):
        self.doc, self.page, self.m = doc, page, m
        self.start, self.end = m.start(), m.end()

    def group(self, name):
        return self.m.group(name)

    def span(self, name):
        return self.m.span(name)

    @property
    def snippet(self):
        return self.doc.orig_text(self.page, self.start, self.end)


class DocIndex:
    def __init__(self, path):
        self.path = path
        self.sha = _sha1(path)
        os.makedirs(CACHE_DIR, exist_ok=True)
        cache = os.path.join(CACHE_DIR, f"{self.sha}_v{INDEX_VERSION}.json")
        if os.path.exists(cache):
            with open(cache, encoding="utf-8") as f:
                data = json.load(f)
        else:
            data = self._build()
            with open(cache, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        self.pages = data["pages"]  # [{"norm","orig","w","h"}]

    def _build(self):
        doc = pymupdf.open(self.path)
        pages = []
        for p in doc:
            orig, brks = [], []
            for i, (c, _, brk) in enumerate(_iter_chars(p)):
                orig.append(c)
                if brk:
                    brks.append(i)
            o = "".join(orig)
            pages.append({
                "orig": o,
                "brk": brks,
                "norm": "".join(norm_char(c) for c in o),
                "w": p.rect.width,
                "h": p.rect.height,
            })
        return {"pages": pages}

    @property
    def n_pages(self):
        return len(self.pages)

    def norm(self, page):
        return self.pages[page - 1]["norm"]

    def orig_text(self, page, start, end):
        """原文片段（展示用）：在 PDF 的单元格边界处补一个空格，避免表格数字粘连；两侧都是汉字时不补。"""
        import bisect
        p = self.pages[page - 1]
        o, brk = p["orig"], p["brk"]
        i0 = bisect.bisect_right(brk, start)
        out, last = [], start
        for b in brk[i0:]:
            if b >= end:
                break
            out.append(o[last:b])
            if not (_is_cjk(o[b - 1]) and _is_cjk(o[b])):
                out.append(" ")
            last = b
        out.append(o[last:end])
        return "".join(out)

    def search(self, pattern, pages=None, flags=0):
        rx = re.compile(pattern, flags) if isinstance(pattern, str) else pattern
        rng = pages or range(1, self.n_pages + 1)
        out = []
        for pg in rng:
            if pg < 1 or pg > self.n_pages:
                continue
            for m in rx.finditer(self.norm(pg)):
                out.append(Match(self, pg, m))
        return out

    def first(self, pattern, pages=None):
        r = self.search(pattern, pages)
        return r[0] if r else None

    def context(self, page, start, end, before=40, after=40):
        o = self.pages[page - 1]["orig"]
        return o[max(0, start - before):start], o[start:end], o[end:end + after]

    def tokens(self, page, start, end=None):
        """把 [start,end) 按 PDF 中的空白/片段边界切成 token：[(文本, s, e)]。"""
        import bisect
        p = self.pages[page - 1]
        norm, brk = p["norm"], p.get("_brkset")
        if brk is None:
            p["_brkset"] = brk = p["brk"]
        end = len(norm) if end is None else end
        i0 = bisect.bisect_right(brk, start)
        cuts = [start] + [b for b in brk[i0:] if b < end] + [end]
        out = []
        for a, b in zip(cuts, cuts[1:]):
            if b > a:
                out.append((norm[a:b], a, b))
        return out

    def bboxes(self, page, start, end):
        return _bboxes(self.path, page, start, end)

    def page_size(self, page):
        p = self.pages[page - 1]
        return p["w"], p["h"]


@lru_cache(maxsize=64)
def _page_chars(path, page):
    doc = pymupdf.open(path)
    return [bb for _, bb, _ in _iter_chars(doc[page - 1])]


def _bboxes(path, page, start, end):
    """把字符区间合并成按行的矩形列表 [[x0,y0,x1,y1], ...]（PDF 坐标）。"""
    chars = _page_chars(path, page)[start:end]
    rects = []
    for x0, y0, x1, y1 in chars:
        if rects:
            r = rects[-1]
            same_line = abs(r[1] - y0) < 3 and abs(r[3] - y1) < 3 and x0 >= r[0] - 2 and x0 - r[2] < 40
            if same_line:
                r[0], r[1], r[2], r[3] = min(r[0], x0), min(r[1], y0), max(r[2], x1), max(r[3], y1)
                continue
        rects.append([x0, y0, x1, y1])
    return [[round(v, 1) for v in r] for r in rects]


_INDEX = {}


def get_index(path):
    if path not in _INDEX:
        _INDEX[path] = DocIndex(path)
    return _INDEX[path]
