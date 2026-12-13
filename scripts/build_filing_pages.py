#!/usr/bin/env python3
"""把备忘录引用到的公告页渲染成 PNG，并记下高亮坐标。

全文 PDF 留在 data/cache/filings/，不提交。本脚本写入 data/hstech/filings/。
"""
import json
import os
import sys

import pymupdf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from engine import filings, hstech  # noqa: E402
from engine.docindex import get_index  # noqa: E402
from engine.facts import load_registry  # noqa: E402


def main():
    filings.reload()
    hstech.load_memos.cache_clear()
    memos = hstech.load_memos()
    reg = {_url_key(d.get("url")): d["id"] for d in load_registry()["docs"] if d.get("url")}
    by_url = filings.records_by_url()
    # 每条可点击引用 → (doc_id, page, snippet)，样本库里已有的公告不重复渲染
    jobs = {}  # doc_id -> {page: set(snippets)}
    skipped_registry = failed = no_page = 0
    for memo in memos.values():
        for cit in hstech.iter_cites(memo):
            src, _reason = hstech.resolve_cite(memo, cit["raw"], cit.get("ctx") or "")
            if not src or not src.get("url"):
                continue
            if reg.get(_url_key(src["url"])):
                skipped_registry += 1
                continue
            rec = by_url.get(src["url"])
            if not rec or rec.get("status") not in ("ok", "cached", "vendored"):
                failed += 1
                continue
            page = cit.get("page")
            if not page:
                no_page += 1
                continue
            jobs.setdefault(rec["id"], {}).setdefault(page, set())
            if cit.get("snippet"):
                jobs[rec["id"]][page].add(cit["snippet"])
    os.makedirs(filings.PUB_PAGES, exist_ok=True)
    n_img = n_hit = n_miss = 0
    for doc_id, pages in jobs.items():
        pdf = filings.pdf_path(doc_id)
        if not pdf:
            print("NO PDF", doc_id, file=sys.stderr)
            continue
        doc = pymupdf.open(pdf)
        idx = get_index(pdf)
        for page, snippets in pages.items():
            if page < 1 or page > doc.page_count:
                print(f"PAGE OUT {doc_id} p{page}/{doc.page_count}", file=sys.stderr)
                continue
            out = os.path.join(filings.PUB_PAGES, f"{doc_id}_{page}.png")
            if not os.path.exists(out):
                pix = doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(1.45, 1.45), alpha=False)
                pix.save(out)
            n_img += 1
            w, h = idx.page_size(page)
            # 无短句也记一条，静态版只开页、不高亮
            queries = snippets or {""}
            for q in queries:
                spans, found, _ = hstech.locate(idx, page, q) if q else ([], [], [])
                rects = []
                for a, b in spans:
                    rects += idx.bboxes(page, a, b)
                filings.remember_locate(doc_id, page, q, {
                    "page": page, "rects": rects, "width": w, "height": h, "found": found,
                    "n_pages": idx.n_pages, "searched": False,
                })
                if q and found:
                    n_hit += 1
                elif q:
                    n_miss += 1
        print(f"{doc_id} pages {len(pages)} pdf_pages {doc.page_count}", flush=True)
    filings.save_locate()
    docs = []
    for url, rec in by_url.items():
        docs.append({k: rec.get(k) for k in ("id", "url", "status", "error", "bytes")})
    manifest = {"docs": docs, "images": n_img, "highlight_hit": n_hit, "highlight_miss": n_miss,
                "skipped_registry_cites": skipped_registry, "failed_cites": failed, "no_page_cites": no_page}
    with open(filings.PUB_MANIFEST, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    size = sum(os.path.getsize(os.path.join(filings.PUB_PAGES, n)) for n in os.listdir(filings.PUB_PAGES))
    loc = os.path.getsize(filings.LOCATE_PATH) if os.path.exists(filings.LOCATE_PATH) else 0
    print(f"images {n_img} highlight {n_hit}/{n_hit+n_miss} png {size/1e6:.1f}MB locate {loc/1e6:.1f}MB")
    print(f"skipped_registry_cites {skipped_registry} failed_cites {failed} no_page {no_page}")


def _url_key(url):
    return hstech._url_key(url)


if __name__ == "__main__":
    main()
