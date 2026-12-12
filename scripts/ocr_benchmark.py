"""Time a local OCR model on real pages, on this machine's CPU, and measure how much of the text it gets.

    python scripts/ocr_benchmark.py --llama-server packaging/llama/llama-server.exe --model dots-ocr-q8 --dpi 150

Pages: a page of a real paper ("Attention Is All You Need", arXiv 1706.03762, page 4: prose and formulas) and
the synthetic test page. Each page is rendered to an image (no text layer), OCR'd, and compared with the PDF's
own text layer: recall = share of the text layer's distinct words found in the OCR output.
Prints one "BENCH {json}" line per page plus llama.cpp's own timing lines.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("PDFRAG_DATA_DIR", tempfile.mkdtemp(prefix="pdfrag-bench-"))
os.environ.setdefault("PDFRAG_SECRETS", "file")
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import httpx  # noqa: E402
import pymupdf  # noqa: E402

from pdfrag import llama_runtime as lr  # noqa: E402
from pdfrag import ocr  # noqa: E402
from pdfrag.config import load_settings, save_settings  # noqa: E402
from pdfrag.events import bus  # noqa: E402

ARXIV = "https://arxiv.org/pdf/1706.03762v7"
TIMING = re.compile(r"eval time|total time|image|slice|encod|batch", re.I)


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z][a-z0-9]{2,}", text.lower()))


def pages(work: Path) -> list[tuple[str, pymupdf.Document, int]]:
    out = []
    try:
        pdf = work / "attention.pdf"
        pdf.write_bytes(httpx.get(ARXIV, follow_redirects=True, timeout=60).content)
        out.append(("real paper page (arXiv 1706.03762 p.4)", pymupdf.open(pdf), 3))
    except Exception as e:  # noqa: BLE001
        print(f"could not fetch the arXiv paper ({e}); using only the synthetic page")
    from smoke_frozen import make_paper
    syn = make_paper(work / "synthetic.pdf")
    out.append(("synthetic page", pymupdf.open(syn), 1))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--llama-server", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--dpi", type=int, default=150)
    ap.add_argument("--hf-endpoint", default="https://huggingface.co")
    a = ap.parse_args()

    m = lr.spec(a.model)
    save_settings({"runtime": {"llama_server_path": str(Path(a.llama_server).resolve()), "hf_endpoint": a.hf_endpoint},
                   "ocr": {"model_id": a.model, "dpi": a.dpi}})
    t = time.time()
    for f in m.files:
        lr.download_file(f"{a.hf_endpoint}/{f.repo}/resolve/main/{f.filename}", lr.file_path(f))
    print(f"downloaded {m.name} in {time.time() - t:.0f}s", flush=True)

    cfg = load_settings()["ocr"]
    work = Path(tempfile.mkdtemp(prefix="pdfrag-bench-pages-"))
    t = time.time()
    url, spec, prompt = lr.runtime().ocr_server()
    start_s = round(time.time() - t, 1)
    results = []
    try:
        for label, doc, idx in pages(work):
            truth = doc[idx].get_text()
            pix = doc[idx].get_pixmap(dpi=a.dpi)
            scale = 72 / a.dpi
            since = bus.history()[-1]["id"] if bus.history() else 0
            t = time.time()
            r = ocr.ocr_page(url, pix.tobytes("png"), scale, prompt, spec.ocr_format, doc_id=0, page_no=idx + 1,
                             max_tokens=cfg["max_tokens"])
            secs = round(time.time() - t, 1)
            got, want = words(r["markdown"]), words(truth)
            res = {"model": a.model, "dpi": a.dpi, "page": label, "image_px": [pix.width, pix.height],
                   "seconds": secs, "server_start_s": start_s, "chars": len(r["markdown"]), "blocks": len(r["boxes"]),
                   "word_recall": round(len(got & want) / max(1, len(want)), 3), "truth_words": len(want)}
            results.append(res)
            print("BENCH " + json.dumps(res), flush=True)
            for ev in bus.history(since):
                if str(ev.get("source", "")).startswith("llama") and TIMING.search(ev.get("message", "")):
                    print("   llama: " + ev["message"][:200], flush=True)
            print("----- OCR output (first 1500 chars) -----\n" + r["markdown"][:1500] + "\n-----", flush=True)
    finally:
        lr.runtime().shutdown()
    return 0 if results else 1


if __name__ == "__main__":
    sys.exit(main())
