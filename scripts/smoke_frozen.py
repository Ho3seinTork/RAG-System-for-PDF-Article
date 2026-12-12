"""Smoke test of the packaged app (the PyInstaller folder), optionally with the real local models.

    python scripts/smoke_frozen.py dist/PDFArticleRAG/PDFArticleRAG.exe --out smoke [--real-models]

Starts the frozen app headless, checks the UI is served and the bundled llama-server starts, imports a
paper whose third page is a scanned image, and checks how each page was read. With --real-models it
downloads the default OCR model, BGE-M3 and the BGE reranker through the app itself, then checks that the scanned page
was OCR'd into the right words and that hybrid retrieval used dense search and the reranker.
Writes a Markdown report to <out>/smoke-report.md; exits non-zero on failure.
"""
from __future__ import annotations

import argparse
import re
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pymupdf

RETRIEVAL_MODELS = ["bge-m3-q8", "bge-reranker-v2-m3-q8"]
OCR_WORDS = ["methods", "chunks", "bm25", "dense", "reciprocal", "fusion", "results", "recall", "reranking"]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def make_paper(path: Path) -> Path:
    """Two born-digital pages, then page 2 again as a 200 dpi picture with no text layer."""
    doc = pymupdf.open()

    def page(lines):
        p = doc.new_page()
        y = 72
        for size, text in lines:
            p.insert_textbox(pymupdf.Rect(72, y, 540, y + 400), text, fontsize=size)
            y += 30 + 15 * (len(text) // 80 + 1) if size < 14 else 40

    page([(20, "Hybrid Retrieval for Scientific Papers"), (16, "Abstract"),
          (11, "We study retrieval augmented generation for scientific papers. Hybrid search that fuses BM25 with dense "
               "embeddings, followed by a cross-encoder reranker, improves recall by twelve points over dense search alone."),
          (16, "1 Introduction"),
          (11, "Large language models answer questions about documents better when given the right passages. "
               "Keyword search captures exact terms such as dataset names, while embeddings capture paraphrases.")])
    page([(16, "2 Methods"),
          (11, "We split each paper into section-aware chunks of about two hundred words. BM25 uses k1 1.5 and b 0.75. "
               "Dense vectors come from the BGE-M3 model. Reciprocal rank fusion with k equal to 60 merges both lists."),
          (16, "3 Results"),
          (11, "On the held-out set the hybrid retriever reaches recall at five of 0.82 while dense search reaches 0.59. "
               "Reranking with a cross-encoder adds a further four points of precision.")])
    pix = doc[1].get_pixmap(dpi=200)
    scan = doc.new_page()
    scan.insert_image(scan.rect, pixmap=pix)
    doc.save(path)
    return path


class Report:
    def __init__(self) -> None:
        self.lines: list[str] = ["# Packaged app smoke test", ""]
        self.failed = False

    def check(self, ok: bool, what: str, detail: str = "") -> bool:
        self.lines.append(f"- {'PASS' if ok else 'FAIL'}: {what}" + (f" ({detail})" if detail else ""))
        print(("PASS " if ok else "FAIL ") + what + (f" ({detail})" if detail else ""), flush=True)
        if not ok:
            self.failed = True
            print(f"::error::smoke: {what} {detail}"[:900], flush=True)
        return ok

    def block(self, title: str, text: str) -> None:
        self.lines += ["", f"## {title}", "", "```", text.strip(), "```"]


def wait(pred, timeout: float, every: float = 1.0, label: str = ""):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = pred()
        if last:
            return last
        time.sleep(every)
    raise TimeoutError(f"timed out after {timeout:.0f}s waiting for {label}")


def window_check(exe: str, env: dict, rep: Report, out: Path) -> None:
    """Open the app the way a user does (window, no flags) and check the page inside it calls the API."""
    port = free_port()
    env = dict(env, PDFRAG_PORT=str(port))
    env.pop("PDFRAG_NO_WINDOW", None)
    proc = subprocess.Popen([exe], env=env)
    c = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10)
    try:
        def ui_calls():
            if proc.poll() is not None:
                return "exited"
            try:
                return c.get("/api/health").json()["requests"] >= 3
            except httpx.HTTPError:
                return False
        res = wait(ui_calls, 90, 1, "the window to load the UI")
        n = c.get("/api/health").json()["requests"] if res is True else 0
        rep.check(res is True, "window opens and the UI inside it loads and calls the API", f"{n} requests from the window")
        time.sleep(5)
        rep.check(proc.poll() is None, "window is still running after the UI loaded")
    except Exception as e:  # noqa: BLE001
        rep.check(False, "window opens and the UI inside it loads and calls the API", f"{type(e).__name__}: {e}")
    finally:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True) if sys.platform == "win32" else proc.kill()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("exe")
    ap.add_argument("--out", default="smoke")
    ap.add_argument("--real-models", action="store_true")
    ap.add_argument("--window", action="store_true", help="first open the real window (WebView2) and check the UI loads")
    ap.add_argument("--hf-endpoint", help="download models from this address instead of huggingface.co")
    ap.add_argument("--llama-server", help="use this llama-server instead of the bundled one (for trying the script)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    rep = Report()
    data = Path(tempfile.mkdtemp(prefix="pdfrag-smoke-"))
    port = free_port()
    env = dict(os.environ, PDFRAG_DATA_DIR=str(data), PDFRAG_PORT=str(port), PDFRAG_NO_WINDOW="1", PDFRAG_SECRETS="file")
    if a.window:
        window_check(a.exe, env, rep, out)
    log = open(out / "app.log", "w", encoding="utf-8")
    t0 = time.time()
    proc = subprocess.Popen([a.exe, "--no-window"], env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    c = httpx.Client(base_url=base, timeout=60)
    try:
        def health():
            try:
                return c.get("/api/health").status_code == 200
            except httpx.HTTPError:
                return proc.poll() is not None and "exited"
        wait(health, 120, 0.5, "the app to start")
        rep.check(proc.poll() is None, "packaged app starts and answers /api/health", f"{time.time() - t0:.1f}s")
        home = c.get("/")
        rep.check(home.status_code == 200 and "<div id=\"root\"" in home.text, "user interface is served")

        runtime_cfg = {k: v for k, v in (("hf_endpoint", a.hf_endpoint), ("llama_server_path", a.llama_server)) if v}
        if runtime_cfg:
            c.put("/api/settings", json={"runtime": runtime_cfg})
        status = c.get("/api/local-models").json()
        exe = status["runtime"].get("llama_server")
        rep.check(bool(exe), "bundled llama-server is found", str(exe))
        if exe and not a.llama_server:
            v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=60)
            text = (v.stdout + v.stderr).strip()
            rep.check(v.returncode == 0 and "version" in text.lower(), "bundled llama-server runs", text.splitlines()[0] if text else "")

        ocr_model = next(m for m in status["models"] if m["purpose"] == "ocr" and m["default"])
        real_models = [ocr_model["id"], *RETRIEVAL_MODELS]
        if a.real_models:
            for mid in real_models:
                c.post(f"/api/local-models/{mid}/download")
            t1 = time.time()

            def downloaded():
                ms = {m["id"]: m for m in c.get("/api/local-models").json()["models"]}
                if any(not ms[m]["downloaded"] and not ms[m]["downloading"] for m in real_models):
                    return "stopped"
                return all(ms[m]["downloaded"] for m in real_models)
            res = wait(downloaded, 1800, 3, "model downloads")
            rep.check(res is True, "models download through the app", f"{', '.join(real_models)} in {time.time() - t1:.0f}s")

        pdf = make_paper(out / "paper.pdf")
        with open(pdf, "rb") as f:
            up = c.post("/api/documents", files={"file": ("paper.pdf", f, "application/pdf")}).json()
        doc_id = up["doc_id"]
        t2 = time.time()

        def jobs_done():
            js = c.get("/api/jobs").json()
            return js and all(j["status"] in ("done", "failed", "cancelled") for j in js) and js
        js = wait(jobs_done, 2400 if a.real_models else 180, 2, "processing")
        rep.check(all(j["status"] == "done" for j in js), "paper is processed", f"{time.time() - t2:.0f}s; " + ", ".join(f"{j['kind']}={j['status']}" for j in js))

        pages = c.get(f"/api/documents/{doc_id}/pages").json()
        methods = [p["method"] for p in pages]
        rep.check(methods[:2] == ["text", "text"], "born-digital pages are read from the text layer", str(methods))
        rep.block("Page 2 (text layer)", pages[1]["markdown"])
        if a.real_models:
            md = pages[2]["markdown"] or ""
            found = [w for w in OCR_WORDS if w in md.lower()]
            rep.check(methods[2] == f"ocr:{ocr_model['id']}", f"scanned page is OCR'd by {ocr_model['name']}", methods[2])
            rep.check(len(found) >= len(OCR_WORDS) - 2, "OCR text has the page's words", f"{len(found)}/{len(OCR_WORDS)}: {found}")
            if ocr_model["id"].startswith("dots"):
                rep.check(bool(pages[2].get("boxes")), "OCR'd page has layout boxes", f"{len(pages[2].get('boxes') or [])} blocks")
            rep.block(f"Page 3 (OCR by {ocr_model['name']})", md)
            chunks = c.get(f"/api/documents/{doc_id}/chunks").json()
            emb = sum(1 for ch in chunks if ch.get("has_embedding"))
            rep.check(chunks and emb == len(chunks), "every chunk has a BGE-M3 embedding", f"{emb}/{len(chunks)}")
            r = c.post("/api/retrieve", json={"doc_ids": [doc_id], "question": "How are keyword and vector results merged?", "engine": "hybrid"}, timeout=600).json()
            stages = {s["stage"]: s for s in r["trace"]}
            rep.check("dense" in stages and "skipped" not in stages["dense"]["message"] and "failed" not in stages["dense"]["message"],
                      "hybrid retrieval ran dense search", stages.get("dense", {}).get("message", "missing"))
            rep.check("rerank" in stages and stages["rerank"]["message"] == "cross-encoder reranking",
                      "hybrid retrieval ran the reranker", stages.get("rerank", {}).get("message", "missing"))
            top3 = [ch["text"].lower() for ch in r["chunks"][:3]]
            rep.check(any("fusion" in t for t in top3), "the chunk that answers the question is in the top 3",
                      " | ".join(t[:60].replace("\n", " ") for t in top3))
            rep.block("Retrieval trace", "\n".join(f"{s['stage']}: {s['message']}" for s in r["trace"]))
            hist = c.get("/api/events/history").json()
            timing = [f"{e.get('source')}: {e.get('message', '')[:200]}" for e in hist
                      if e.get("source") == "ocr" or (str(e.get("source", "")).startswith("llama")
                                                      and re.search(r"eval time|total time|image|slice|encod", e.get("message", ""), re.I))]
            rep.block("OCR timing (app and llama.cpp log lines)", "\n".join(timing[-60:]) or "(none)")
        else:
            rep.check(methods[2] == "needs_ocr", "scanned page is marked for OCR when no model is installed", methods[2])
    except Exception as e:  # noqa: BLE001
        rep.check(False, "smoke test ran to the end", f"{type(e).__name__}: {e}")
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        tail = (out / "app.log").read_text(encoding="utf-8", errors="replace")[-4000:]
        rep.block("App console output (tail)", tail or "(empty)")
        own = data / "logs" / "app.log"
        if own.exists():
            rep.block("App log file (tail)", own.read_text(encoding="utf-8", errors="replace")[-4000:] or "(empty)")
        (out / "smoke-report.md").write_text("\n".join(rep.lines) + "\n", encoding="utf-8")
    print("\n".join(rep.lines), flush=True)
    print("smoke test " + ("FAILED" if rep.failed else "passed"))
    return 1 if rep.failed else 0


if __name__ == "__main__":
    sys.exit(main())
