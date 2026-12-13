"""把非 PDF 材料（HTML 网页、纯文本纪要）转存为 PDF，使其也能按页码引用和高亮。

转存后的页码是「转存 PDF 的页码」，在材料信息里会注明。
"""
import html
import re
from html.parser import HTMLParser

import pymupdf


class _ArticleParser(HTMLParser):
    """尽量只取正文段落：<title>、<p>、<h1-3>；跳过 script/style。"""

    def __init__(self):
        super().__init__()
        self.title = ""
        self.paras = []
        self._buf = None
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in ("p", "h1", "h2", "h3", "li") and not self._skip:
            self._buf = []
        elif tag == "br" and self._buf is not None:
            self._buf.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in ("p", "h1", "h2", "h3", "li") and self._buf is not None:
            t = "".join(self._buf).strip()
            if t:
                self.paras.append(t)
            self._buf = None

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        if self._buf is not None:
            self._buf.append(data)


def html_to_paragraphs(raw: str):
    p = _ArticleParser()
    p.feed(raw)
    title = html.unescape(p.title).strip()
    paras = [html.unescape(x) for x in p.paras]
    # 去掉重复段落（有些页面会把正文渲染两次）
    seen, out = set(), []
    for x in paras:
        if x not in seen:
            seen.add(x)
            out.append(x)
    meta = {}
    m = re.search(r"(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", raw)
    if m:
        meta["time"] = m.group(1)
    m = re.search(r'class="[^"]*author[^"]*">([^<]+)<', raw)
    if m:
        meta["author"] = m.group(1).strip()
    return title, out, meta


def text_to_pdf(out_path, title, paragraphs, header_note=""):
    """用内置中文字体排版成 A4 PDF。"""
    font = pymupdf.Font("cjk")
    doc = pymupdf.open()
    W, H = pymupdf.paper_size("a4")
    margin = 56
    body_size, title_size = 11, 16
    blocks = []
    if header_note:
        blocks.append((header_note, 9, (0.4, 0.4, 0.4)))
    if title:
        blocks.append((title, title_size, (0, 0, 0)))
    for p in paragraphs:
        blocks.append((p, body_size, (0, 0, 0)))

    page = doc.new_page(width=W, height=H)
    y = margin
    for text, size, color in blocks:
        lines = _wrap(text, font, size, W - 2 * margin)
        lh = size * 1.6
        for ln in lines:
            if y + lh > H - margin:
                page = doc.new_page(width=W, height=H)
                y = margin
            tw = pymupdf.TextWriter(page.rect, color=color)
            tw.append((margin, y + size), ln, font=font, fontsize=size)
            tw.write_text(page)
            y += lh
        y += size * 0.8
    doc.save(out_path)
    return doc.page_count


def _wrap(text, font, size, width):
    lines = []
    for raw_line in text.split("\n"):
        cur = ""
        for ch in raw_line:
            if font.text_length(cur + ch, fontsize=size) > width:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        lines.append(cur)
    return lines


def convert_html_file(src, dst, source_note=""):
    with open(src, encoding="utf-8", errors="ignore") as f:
        raw = f.read()
    title, paras, meta = html_to_paragraphs(raw)
    head = source_note
    if meta:
        head += ("　" if head else "") + "　".join(v for v in meta.values())
    n = text_to_pdf(dst, title, paras, head)
    return {"title": title, "pages": n, "meta": meta}


def convert_text_file(src, dst, title="", source_note=""):
    with open(src, encoding="utf-8", errors="ignore") as f:
        raw = f.read()
    paras = [p.strip() for p in re.split(r"\n\s*\n|\r\n\s*\r\n", raw) if p.strip()]
    if len(paras) <= 1:
        paras = [p.strip() for p in raw.splitlines() if p.strip()]
    n = text_to_pdf(dst, title, paras, source_note)
    return {"title": title, "pages": n}
