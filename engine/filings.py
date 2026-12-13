"""备忘录引用的公告 PDF。

全文 PDF 放在 data/cache/filings/（不进 git，大约一百八十兆）。仓库里保留被引用到的页面图像和
高亮坐标，这样没有缓存 PDF 的检出、以及在线静态版，点开引用仍然能看到那一页。
"""
import hashlib
import json
import os
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_DIR = os.path.join(ROOT, "data", "cache", "filings")
CACHE_PAGES = os.path.join(CACHE_DIR, "pages")
PUB_DIR = os.path.join(ROOT, "data", "hstech", "filings")
PUB_PAGES = os.path.join(PUB_DIR, "pages")
DOWNLOAD_MANIFEST = os.path.join(CACHE_DIR, "download_manifest.json")
PUB_MANIFEST = os.path.join(PUB_DIR, "manifest.json")
LOCATE_PATH = os.path.join(PUB_DIR, "locate.json")

_LOCK = threading.RLock()
_RECORDS = None
_LOCATE = None


def doc_id_for_url(url):
    return "f_" + hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]


def _read(path):
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def records_by_url():
    global _RECORDS
    with _LOCK:
        if _RECORDS is None:
            merged = {}
            for path in (DOWNLOAD_MANIFEST, PUB_MANIFEST):
                data = _read(path) or {}
                for d in data.get("docs") or []:
                    if d.get("url"):
                        merged[d["url"]] = {**merged.get(d["url"], {}), **d}
            _RECORDS = merged
        return _RECORDS


def reload():
    global _RECORDS, _LOCATE
    with _LOCK:
        _RECORDS = None
        _LOCATE = None


def record_for_url(url):
    if not url:
        return None
    return records_by_url().get(url)


def pdf_path(doc_id):
    p = os.path.join(CACHE_DIR, f"{doc_id}.pdf")
    return p if os.path.exists(p) and os.path.getsize(p) > 1000 else None


def annotate(source, registry_id):
    """给一条材料来源加上 local_doc_id 和 fetch_status。已在样本库里的公告沿用原 id。"""
    url = source.get("url")
    if registry_id:
        return {**source, "local_doc_id": registry_id, "fetch_status": "ok", "fetch_error": ""}
    if not url:
        return {**source, "local_doc_id": None, "fetch_status": "no_link",
                "fetch_error": "备忘录列出了这份材料，但没有给出链接"}
    rec = record_for_url(url)
    if not rec:
        return {**source, "local_doc_id": None, "fetch_status": "missing",
                "fetch_error": "没有下载记录"}
    status = rec.get("status")
    if status in ("ok", "cached", "vendored"):
        return {**source, "local_doc_id": rec["id"], "fetch_status": "ok", "fetch_error": ""}
    err = rec.get("error") or status or "下载失败"
    return {**source, "local_doc_id": None, "fetch_status": "failed", "fetch_error": err}


def _image_file(doc_id, page):
    name = f"{doc_id}_{page}.png"
    for folder in (PUB_PAGES, CACHE_PAGES):
        p = os.path.join(folder, name)
        if os.path.exists(p):
            return p
    return None


def ensure_image(doc_id, page, dest_dir=None):
    """返回这一页的 PNG 路径。已有则直接用；否则从缓存 PDF 渲染。"""
    existing = _image_file(doc_id, page)
    if existing and dest_dir is None:
        return existing
    pdf = pdf_path(doc_id)
    if not pdf:
        return existing
    import pymupdf
    doc = pymupdf.open(pdf)
    if page < 1 or page > doc.page_count:
        return None
    folder = dest_dir or CACHE_PAGES
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, f"{doc_id}_{page}.png")
    if not os.path.exists(out):
        pix = doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(1.45, 1.45), alpha=False)
        pix.save(out)
    return out


def _locate_store():
    global _LOCATE
    with _LOCK:
        if _LOCATE is None:
            _LOCATE = _read(LOCATE_PATH) or {}
        return _LOCATE


def _qkey(doc_id, page, q, around=""):
    h = hashlib.sha1(((q or "") + "\n" + (around or "")).encode("utf-8")).hexdigest()[:16]
    return f"{doc_id}|{page}|{h}"


def remember_locate(doc_id, page, q, result, around=""):
    """把一次定位写进仓库里的坐标缓存（构建页面时调用）。"""
    store = _locate_store()
    store[_qkey(doc_id, page, q, around)] = {
        "doc_id": doc_id, "page": result.get("page"), "rects": result.get("rects") or [],
        "width": result.get("width"), "height": result.get("height"),
        "found": result.get("found") or [], "n_pages": result.get("n_pages"),
        "searched": result.get("searched") or False,
    }


def save_locate():
    os.makedirs(PUB_DIR, exist_ok=True)
    with _LOCK:
        data = _locate_store()
        tmp = LOCATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, LOCATE_PATH)


def locate(doc_id, page, q, doc_title="", around=""):
    """在缓存 PDF 上定位；没有 PDF 时用已提交的坐标，不另猜页码。"""
    from .docindex import get_index
    from . import hstech

    pdf = pdf_path(doc_id)
    q = q or ""
    around = around or ""
    if pdf:
        idx = get_index(pdf)
        searched = False
        if page == 0:
            searched = True
            page, spans, found = hstech.locate_in_doc(idx, q)
            if page is None:
                return {"doc_id": doc_id, "page": None, "rects": [], "found": [], "searched": True,
                        "n_pages": idx.n_pages, "doc_title": doc_title, "width": None, "height": None}
        elif page < 1 or page > idx.n_pages:
            return {"doc_id": doc_id, "page": None, "rects": [], "found": [], "searched": False,
                    "n_pages": idx.n_pages, "doc_title": doc_title, "width": None, "height": None,
                    "error": "页码超出该文件范围"}
        else:
            spans, found, _ = hstech.locate_with_context(idx, page, q, around)
        rects = []
        for a, b in spans:
            rects += idx.bboxes(page, a, b)
        w, h = idx.page_size(page)
        return {"doc_id": doc_id, "page": page, "rects": rects, "width": w, "height": h,
                "found": found, "searched": searched, "n_pages": idx.n_pages, "doc_title": doc_title}
    hit = _locate_store().get(_qkey(doc_id, page, q, around))
    if hit:
        return {**hit, "doc_title": doc_title, "tried": []}
    # 没有短句、只按页码打开：有页面图就可以显示，不做高亮
    if page and _image_file(doc_id, page) and not q:
        return {"doc_id": doc_id, "page": page, "rects": [], "found": [], "searched": False,
                "width": 1, "height": 1, "n_pages": page, "doc_title": doc_title}
    return {"doc_id": doc_id, "page": None, "rects": [], "found": [], "searched": bool(page == 0),
            "n_pages": None, "doc_title": doc_title, "width": None, "height": None}
