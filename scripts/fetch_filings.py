#!/usr/bin/env python3
"""Download source PDFs named in the 50 memos. Idempotent."""
import hashlib
import json
import os
import re
import ssl
import urllib.request
from pathlib import Path

ROOT = Path("/workspace")
OUT = ROOT / "data" / "cache" / "filings"
OUT.mkdir(parents=True, exist_ok=True)
UA = "Mozilla/5.0 (compatible; thesis-check/1.0; research memo archive)"

urls = []
for p in sorted((ROOT / "data/hstech/memos").glob("*.md")):
    src = p.read_text(encoding="utf-8").split("## 材料来源", 1)[-1]
    for m in re.finditer(r"https?://\S+", src):
        u = m.group(0).rstrip("）)。，,")
        if u not in urls:
            urls.append(u)

# already-vendored sample PDFs, keyed by URL
reg = json.loads((ROOT / "data/samples/registry.json").read_text(encoding="utf-8"))
vendored = {}
for d in reg["docs"]:
    if d.get("url") and d.get("file"):
        vendored[d["url"]] = str(ROOT / "data/docs" / d["file"])

ctx = ssl.create_default_context()
manifest = {"docs": []}
ok = fail = 0
for i, url in enumerate(urls, 1):
    doc_id = "f_" + hashlib.sha1(url.encode()).hexdigest()[:12]
    dest = OUT / f"{doc_id}.pdf"
    rec = {"id": doc_id, "url": url, "bytes": 0, "status": "", "error": ""}
    if url in vendored and Path(vendored[url]).exists():
        # hardlink/copy pointer; keep a copy so the cache is self-contained
        if not dest.exists() or dest.stat().st_size < 1000:
            data = Path(vendored[url]).read_bytes()
            dest.write_bytes(data)
        rec["status"] = "vendored"
        rec["bytes"] = dest.stat().st_size
        rec["vendored_from"] = vendored[url]
        ok += 1
        print(f"[{i}/{len(urls)}] VENDORED {rec['bytes']/1e6:.1f}MB {url[-48:]}", flush=True)
        manifest["docs"].append(rec)
        continue
    if dest.exists() and dest.stat().st_size > 1000:
        rec["status"] = "cached"
        rec["bytes"] = dest.stat().st_size
        ok += 1
        print(f"[{i}/{len(urls)}] CACHED {rec['bytes']/1e6:.1f}MB {url[-48:]}", flush=True)
        manifest["docs"].append(rec)
        continue
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=90, context=ctx) as r:
            data = r.read()
            ctype = r.headers.get("Content-Type", "")
        if data[:5] != b"%PDF-" and b"%PDF" not in data[:1024]:
            rec["status"] = "not_pdf"
            rec["error"] = f"content-type={ctype} bytes={len(data)} head={data[:40]!r}"
            fail += 1
            print(f"[{i}/{len(urls)}] NOT_PDF {url[-60:]} {rec['error']}", flush=True)
        else:
            dest.write_bytes(data)
            rec["status"] = "ok"
            rec["bytes"] = len(data)
            ok += 1
            print(f"[{i}/{len(urls)}] OK {len(data)/1e6:.1f}MB {url[-48:]}", flush=True)
    except Exception as e:
        rec["status"] = "failed"
        rec["error"] = f"{type(e).__name__}: {e}"
        fail += 1
        print(f"[{i}/{len(urls)}] FAIL {url[-60:]} {rec['error']}", flush=True)
    manifest["docs"].append(rec)

manifest["ok"] = ok
manifest["fail"] = fail
manifest["bytes"] = sum(d["bytes"] for d in manifest["docs"])
(OUT / "download_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"DONE ok={ok} fail={fail} bytes={manifest['bytes']/1e6:.1f}MB", flush=True)
