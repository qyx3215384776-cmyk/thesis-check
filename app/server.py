"""投资逻辑核对工作台 · Web 服务。

运行：python -m app.server  （默认 http://127.0.0.1:8000）
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from engine import llm  # noqa: E402
from engine.metrics import METRICS  # noqa: E402
from engine.service import ENGINE_VERSION, Workspace  # noqa: E402
from engine.splitter import split  # noqa: E402
from engine import filings, hstech  # noqa: E402
from engine.docindex import get_index  # noqa: E402

app = FastAPI(title="投资逻辑核对工作台")
WS = Workspace()
WEB = os.path.join(ROOT, "web")
EVAL_JSON = os.path.join(ROOT, "eval", "results", "eval_results.json")


def _card_or_404(cid):
    try:
        return WS.card(cid)
    except KeyError:
        raise HTTPException(404, "没有这张卡片")


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB, "index.html"))


app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/api/meta")
def meta():
    cards = [{"id": c["id"], "title": c["title"], "company": c["company"], "simulated": c.get("simulated", False),
              "builtin": c.get("builtin", False), "edited": c.get("edited", False)} for c in WS.cards().values()]
    return {"companies": WS.companies(), "cards": cards, "llm": llm.provider(), "engine_version": ENGINE_VERSION,
            "metrics": {k: {"label": v["label"], "kind": v["kind"]} for k, v in METRICS.items()},
            "period_labels": WS.reg["period_labels"]}


@app.get("/api/cards/{cid}")
def get_card(cid: str):
    return _card_or_404(cid)


@app.post("/api/cards")
def save_card(card: dict = Body(...)):
    r = WS.save_card(card)
    if not r["ok"]:
        return JSONResponse(r, status_code=400)
    return r


@app.delete("/api/cards/{cid}")
def reset_card(cid: str):
    WS.reset_card(cid)
    return {"ok": True}


@app.post("/api/split")
def do_split(payload: dict = Body(...)):
    text = (payload.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "请先输入一段投资逻辑")
    return split(text, use_llm=payload.get("use_llm", True))


@app.get("/api/checklist/{cid}")
def checklist(cid: str, period: str = None):
    _card_or_404(cid)
    return WS.checklist(cid, period)


@app.get("/api/timeline/{cid}")
def timeline(cid: str):
    _card_or_404(cid)
    return WS.timeline(cid)


@app.get("/api/evidence/{cid}/{hid}")
def evidence(cid: str, hid: str, period: str = None):
    _card_or_404(cid)
    return WS.evidence(cid, hid, period)


@app.get("/api/changes/{cid}")
def changes(cid: str, period: str = None):
    _card_or_404(cid)
    return WS.changes(cid, period)


@app.get("/api/fact")
def fact(id: str):
    f = WS.facts_by_id.get(id)
    if not f:
        raise HTTPException(404, "没有这个事实")
    return WS.fact_view(f)


@app.get("/api/cite")
def cite(doc_id: str, page: int, start: int = 0, end: int = 0):
    if not WS.doc(doc_id):
        raise HTTPException(404, "没有这份材料")
    r = WS.cite_rects(doc_id, page, start, end) if end > start else {**WS.cite_rects(doc_id, page, 0, 0)}
    d = WS.doc(doc_id)
    return {**r, "doc_id": doc_id, "page": page, "page_label": WS.page_label(doc_id, page), "doc_title": d["title"],
            "n_pages": WS._doc_view(d)["pages"], "source_type": d.get("source_type"), "page_note": d.get("page_note")}


@app.get("/api/page/{doc_id}/{page}.png")
def page_png(doc_id: str, page: int):
    if doc_id.startswith("f_"):
        path = filings.ensure_image(doc_id, page)
        if not path:
            raise HTTPException(404, "没有这一页的图像")
        return FileResponse(path, media_type="image/png", headers={"Cache-Control": "max-age=86400"})
    if not WS.doc(doc_id):
        raise HTTPException(404, "没有这份材料")
    return FileResponse(WS.render_page(doc_id, page), media_type="image/png",
                        headers={"Cache-Control": "max-age=86400"})


@app.get("/api/docs")
def docs(company: str = None):
    return WS.docs(company)


@app.get("/api/docs/{doc_id}/facts")
def doc_facts(doc_id: str):
    return WS.doc_facts(doc_id)


@app.get("/api/docs/{doc_id}/search")
def doc_search(doc_id: str, q: str):
    return WS.search(doc_id, q)


@app.delete("/api/docs/{doc_id}")
def delete_doc(doc_id: str):
    d = WS.doc(doc_id)
    if not d or d.get("builtin"):
        raise HTTPException(400, "内置样本不能删除")
    return WS.delete_upload(doc_id)


@app.get("/files/{doc_id}")
def file(doc_id: str):
    d = WS.doc(doc_id)
    if not d:
        raise HTTPException(404, "没有这份材料")
    return FileResponse(d["path"], media_type="application/pdf")


@app.post("/api/upload")
async def upload(file: UploadFile = File(...), company: str = Form(...), period: str = Form(...),
                 doc_type: str = Form("上传材料"), company_name: str = Form(None), company_code: str = Form(None)):
    content = await file.read()
    if len(content) > 60 * 1024 * 1024:
        raise HTTPException(400, "文件超过 60MB")
    r = WS.upload(file.filename, content, company, period, doc_type, company_name, company_code)
    if not r["ok"]:
        return JSONResponse(r, status_code=400)
    return r


@app.post("/api/review/{cid}/{period}/{hid}")
def review(cid: str, period: str, hid: str, payload: dict = Body(...)):
    _card_or_404(cid)
    r = WS.set_review(cid, period, hid, payload)
    if not r["ok"]:
        return JSONResponse(r, status_code=400)
    return r


@app.get("/api/export/{cid}")
def export(cid: str, period: str = None, fmt: str = "md"):
    _card_or_404(cid)
    body = WS.export(cid, period, fmt)
    name = f"复核记录_{cid}_{period or 'current'}.{ 'json' if fmt == 'json' else 'md'}"
    from urllib.parse import quote
    return Response(body, media_type="application/json" if fmt == "json" else "text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@app.get("/api/eval")
def eval_results():
    if not os.path.exists(EVAL_JSON):
        return {"available": False}
    with open(EVAL_JSON, encoding="utf-8") as f:
        return {"available": True, **json.load(f)}


# ---------------------------------------------------------------- 恒生科技 50 家备忘录
@app.get("/api/hstech/overview")
def hs_overview():
    return hstech.overview_view()


@app.get("/api/hstech/memo/{code}")
def hs_memo(code: str):
    m = hstech.memo_view(code, WS.reg["docs"])
    if not m:
        raise HTTPException(404, "没有这家公司的备忘录")
    return m


@app.get("/api/hstech/memo/{code}/export")
def hs_export(code: str):
    m = hstech.load_memos().get(code)
    if not m:
        raise HTTPException(404, "没有这家公司的备忘录")
    from urllib.parse import quote
    with open(m["path"], "rb") as f:
        body = f.read()
    return Response(body, media_type="text/markdown; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(m['file'])}"})


@app.get("/api/hstech/locate")
def hs_locate(doc_id: str, page: int, q: str = "", around: str = ""):
    if doc_id.startswith("f_"):
        try:
            return filings.locate(doc_id, page, q, around=around)
        except ValueError as e:
            raise HTTPException(400, str(e))
    d = WS.doc(doc_id)
    if not d:
        raise HTTPException(404, "没有这份材料")
    idx = get_index(d["path"])
    searched = False
    if page == 0:
        searched = True
        page, spans, found = hstech.locate_in_doc(idx, q)
        tried = []
        if page is None:
            return {"doc_id": doc_id, "page": None, "rects": [], "found": [], "searched": True, "n_pages": idx.n_pages,
                    "doc_title": d["title"]}
    elif page < 1 or page > idx.n_pages:
        raise HTTPException(400, "页码超出范围")
    else:
        spans, found, tried = hstech.locate_with_context(idx, page, q, around)
    rects = []
    for a, b in spans:
        rects += idx.bboxes(page, a, b)
    w, h = idx.page_size(page)
    return {"doc_id": doc_id, "page": page, "rects": rects, "width": w, "height": h, "found": found,
            "tried": tried, "searched": searched, "n_pages": idx.n_pages, "doc_title": d["title"], "page_label": WS.page_label(doc_id, page),
            "source_type": d.get("source_type"), "page_note": d.get("page_note")}


def main():
    import uvicorn
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
