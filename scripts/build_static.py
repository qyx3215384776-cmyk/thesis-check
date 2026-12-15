"""构建在线静态版（GitHub Pages）。

做法：在本进程里启动工作台服务，按界面会发出的请求逐一取回结果，存成 JSON 文件；
被引用到的 PDF 页面渲染成图片；再把前端文件和数据垫片（web/static.js）放在一起。
静态版不重算任何东西，看到的结果与本地运行完全相同。

运行：python scripts/build_static.py [输出目录，默认 site]
"""
import hashlib
import json
import os
import shutil
import socket
import sys
import threading
import time
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "site"))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def start_server(port):
    import uvicorn
    from app.server import app
    cfg = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    srv = uvicorn.Server(cfg)
    threading.Thread(target=srv.run, daemon=True).start()
    for _ in range(100):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/meta", timeout=2)
            return srv
        except Exception:
            time.sleep(0.2)
    raise RuntimeError("服务没有启动")


def main():
    state = os.path.join(ROOT, "data", "state")
    dirty = any(os.path.exists(os.path.join(state, f)) for f in ("reviews.json", "registry_user.json"))
    dirty = dirty or any(os.listdir(os.path.join(state, d)) for d in ("cards", "uploads") if os.path.isdir(os.path.join(state, d)))
    if dirty:
        print("提示：data/state 里有本地复核记录、上传材料或自建卡片，它们会被写进静态版。如不需要，请先清空 data/state。")
    port = free_port()
    start_server(port)
    base = f"http://127.0.0.1:{port}"
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "data", "api"))
    os.makedirs(os.path.join(OUT, "data", "pages"))
    api = {}

    def get(key):
        """key 是界面发出的、解码后的请求路径。"""
        if key in api:
            return json.load(open(os.path.join(OUT, "data", "api", api[key]), encoding="utf-8"))
        path, _, q = key.partition("?")
        url = base + urllib.parse.quote(path) + ("?" + urllib.parse.urlencode(urllib.parse.parse_qsl(q, keep_blank_values=True)) if q else "")
        with urllib.request.urlopen(url, timeout=120) as r:
            body = r.read()
        fn = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16] + ".json"
        with open(os.path.join(OUT, "data", "api", fn), "wb") as f:
            f.write(body)
        api[key] = fn
        return json.loads(body)

    meta = get("/api/meta")
    for c in meta["cards"]:
        cid = c["id"]
        get(f"/api/cards/{cid}")
        cl = get(f"/api/checklist/{cid}")
        get(f"/api/timeline/{cid}")
        for p in [x["id"] for x in cl["periods"]]:
            ck = get(f"/api/checklist/{cid}?period={p}")
            get(f"/api/changes/{cid}?period={p}")
            get(f"/api/export/{cid}?period={p}&fmt=json")
            for row in ck["rows"]:
                get(f"/api/evidence/{cid}/{row['hyp']['id']}?period={p}")
    docs = get("/api/docs")
    for d in docs:
        get(f"/api/docs/{d['id']}/facts")
    get("/api/eval")
    ov = get("/api/hstech/overview")
    memo_files = {}
    for r in ov["rows"]:
        m = get(f"/api/hstech/memo/{r['code']}")
        memo_files[r["code"]] = m["file"]

    # 有收录 PDF 的备忘录：用浏览器按前端真实 around/页码点开全部出处（含多页翻页），
    # 记下 locate 请求。不能只靠 Python iter_cites：裸出处前缀曾与前端不一致时，键对不上。
    locate_keys = []
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            launch_kwargs = {}
            for cand in ("/usr/bin/google-chrome", "/usr/bin/chromium", "/usr/bin/chromium-browser"):
                if os.path.exists(cand):
                    launch_kwargs = {"executable_path": cand}
                    break
            b = pw.chromium.launch(**launch_kwargs)
            pg = b.new_page(viewport={"width": 1600, "height": 900})

            def on_req(rq):
                if "/api/hstech/locate" in rq.url:
                    locate_keys.append(urllib.parse.unquote(rq.url[len(base):]))

            pg.on("request", on_req)
            for code in ov["rows"]:
                m = get(f"/api/hstech/memo/{code['code']}")
                if not any(s.get("local_doc_id") for s in m["sources"]):
                    continue
                pg.goto(f"{base}/#/memo/{code['code']}")
                pg.wait_for_selector(".hs-memo .cit")
                # 展开估值等折叠区，否则有的环境里点击行为不稳定
                pg.evaluate("document.querySelectorAll('details').forEach(d => d.open = true)")
                n = pg.evaluate("document.querySelectorAll('.hs-memo .cit').length")
                for i in range(n):
                    pg.evaluate(
                        """async (i) => {
                          document.querySelectorAll('details').forEach(d => d.open = true);
                          const btn = document.querySelectorAll('.hs-memo .cit')[i];
                          if (!btn) return;
                          btn.click();
                          // 等查看器出现图片或错误卡
                          for (let t = 0; t < 50; t++) {
                            if (document.querySelector('#vscroll img, #vscroll .srccard')) break;
                            await new Promise(r => setTimeout(r, 100));
                          }
                          // 多页出处：点「下一页」直到尽头，确保每一页的 locate 都发出
                          for (let k = 0; k < 20; k++) {
                            const next = document.querySelector('#vnext');
                            if (!next || next.disabled) break;
                            next.click();
                            for (let t = 0; t < 50; t++) {
                              if (document.querySelector('#vscroll img, #vscroll .srccard')) break;
                              await new Promise(r => setTimeout(r, 100));
                            }
                          }
                        }""",
                        i,
                    )
            # 等尾部请求发完再关
            pg.wait_for_timeout(1500)
            b.close()
        print(f"Playwright 捕获 locate 请求 {len(locate_keys)} 次（去重前）")
    except Exception as e:
        print(f"Playwright 未能跑完出处点击（{type(e).__name__}: {e}）。将主要依赖下方按备忘录解析预生成的 locate。")
    for k in dict.fromkeys(locate_keys):
        get(k)

    # 收集所有引用位置，预先生成高亮坐标与页面图
    cites = set()

    def walk(x):
        if isinstance(x, dict):
            if {"doc_id", "page"} <= set(x) and isinstance(x.get("page"), int):
                cites.add((x["doc_id"], x["page"], int(x.get("start") or 0), int(x.get("end") or 0)))
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    for k, fn in list(api.items()):
        if k.startswith("/api/hstech/memo/") or k.startswith("/api/hstech/overview"):
            continue
        walk(json.load(open(os.path.join(OUT, "data", "api", fn), encoding="utf-8")))
    pages = set()
    for doc_id, page, s, e in sorted(cites):
        if doc_id.startswith(("up_", "f_")):
            continue
        get(f"/api/cite?doc_id={doc_id}&page={page}&start={s}&end={e}")
        pages.add((doc_id, page))
    for k in locate_keys:
        d = get(k)
        if d.get("page"):
            pages.add((d["doc_id"], d["page"]))

    import pymupdf
    from engine import filings, hstech
    from engine.facts import load_registry
    reg = load_registry()
    by_id = {d["id"]: d for d in reg["docs"] if d.get("builtin")}
    # 备忘录引用：用和界面相同的解析预先取回定位结果，这样静态版不依赖现场点击
    hstech.load_memos.cache_clear()
    for code, memo in hstech.load_memos().items():
        view = get(f"/api/hstech/memo/{code}")
        view_src = {(s.get("url"), s.get("title")): s for s in view["sources"]}
        for cit in hstech.iter_cites(memo):
            src, _reason = hstech.resolve_cite(memo, cit["raw"], cit.get("ctx") or "")
            if not src:
                continue
            vs = view_src.get((src.get("url"), src.get("title")))
            if not vs or not vs.get("local_doc_id"):
                continue
            if not cit.get("page") and not cit.get("snippet"):
                continue
            q = cit.get("snippet") or ""
            around = cit.get("around") or ""
            page_list = cit.get("pages") or ([cit["page"]] if cit.get("page") else [0])
            for pg in page_list:
                get(f"/api/hstech/locate?doc_id={vs['local_doc_id']}&page={pg or 0}&q={q}&around={around}")
    for k in list(api):
        if k.startswith("/api/hstech/locate"):
            d = get(k)
            if d.get("page") and d.get("doc_id"):
                pages.add((d["doc_id"], d["page"]))
    for doc_id, page in sorted(pages):
        dest = os.path.join(OUT, "data", "pages", f"{doc_id}_{page}.png")
        if str(doc_id).startswith("f_"):
            img = filings.ensure_image(doc_id, page)
            if img:
                shutil.copy(img, dest)
            continue
        if doc_id not in by_id:
            continue
        doc = pymupdf.open(by_id[doc_id]["path"])
        pix = doc[page - 1].get_pixmap(matrix=pymupdf.Matrix(1.7, 1.7))
        pix.save(dest)

    # 原始 PDF、备忘录 Markdown、前端文件
    os.makedirs(os.path.join(OUT, "files"))
    for d in by_id.values():
        shutil.copy(d["path"], os.path.join(OUT, "files", f"{d['id']}.pdf"))
    os.makedirs(os.path.join(OUT, "memos"))
    for f in memo_files.values():
        shutil.copy(os.path.join(ROOT, "data", "hstech", "memos", f), os.path.join(OUT, "memos", f))
    web = os.path.join(ROOT, "web")
    for f in ("style.css", "app.js", "hs.js", "static.js"):
        shutil.copy(os.path.join(web, f), os.path.join(OUT, f))
    html = open(os.path.join(web, "index.html"), encoding="utf-8").read()
    html = html.replace('href="/static/style.css"', 'href="style.css"')
    html = html.replace('<script src="/static/hs.js"></script>', '<script src="static.js"></script>\n<script src="hs.js"></script>')
    html = html.replace('<script src="/static/app.js"></script>', '<script src="app.js"></script>')
    html = html.replace("<title>投资逻辑核对工作台</title>", "<title>投资逻辑核对工作台</title>\n<meta name=\"description\" content=\"财报季投资逻辑核对工作台：恒生科技指数 50 家成份股投资备忘录（模拟示例），以及逐条对照公告原文、带页码与高亮的规则核对。\">")
    open(os.path.join(OUT, "index.html"), "w", encoding="utf-8").write(html)
    open(os.path.join(OUT, ".nojekyll"), "w").close()
    docs_meta = {d["id"]: {"title": d["title"], "n_pages": d["pages"], "source_type": d.get("source_type"),
                           "page_note": d.get("page_note"),
                           "page_label_offset": by_id.get(d["id"], {}).get("page_label_offset")} for d in docs}
    json.dump({"api": api, "docs": docs_meta, "memo_files": memo_files},
              open(os.path.join(OUT, "data", "manifest.json"), "w", encoding="utf-8"), ensure_ascii=False)
    size = sum(os.path.getsize(os.path.join(dp, f)) for dp, _, fs in os.walk(OUT) for f in fs)
    print(f"已生成 {OUT}：{len(api)} 份数据、{len(pages)} 张页面图，共 {size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
