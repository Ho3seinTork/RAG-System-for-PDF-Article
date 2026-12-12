from __future__ import annotations

import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pymupdf
import pytest

HERE = Path(__file__).parent
FAKE = HERE / "fake_llama_server.py"


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    monkeypatch.setenv("PDFRAG_DATA_DIR", str(d))
    monkeypatch.setenv("PDFRAG_SECRETS", "file")
    import pdfrag.llama_runtime as lr
    lr._runtime = None
    yield d
    if lr._runtime is not None:
        lr._runtime.shutdown()
        lr._runtime = None


@pytest.fixture
def fake_llama(tmp_path):
    """Executable wrapper so the app can launch the fake server like the real binary."""
    if sys.platform == "win32":
        exe = tmp_path / "llama-server.bat"
        exe.write_text(f'@"{sys.executable}" "{FAKE}" %*\n')
    else:
        exe = tmp_path / "llama-server"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{FAKE}" "$@"\n')
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


@pytest.fixture
def fake_cloud():
    """The fake server running as an OpenAI-compatible cloud provider."""
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, str(FAKE), "--port", str(port)], stdout=subprocess.DEVNULL)
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            if httpx.get(url + "/health", timeout=1).status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.05)
    yield url + "/v1"
    proc.terminate()
    proc.wait(5)


def make_paper(path: Path, scanned_page: bool = True) -> Path:
    doc = pymupdf.open()

    def page(lines):
        p = doc.new_page()
        y = 72
        for size, text in lines:
            p.insert_textbox(pymupdf.Rect(72, y, 540, y + 400), text, fontsize=size)
            y += 30 + 15 * (len(text) // 80 + 1) if size < 14 else 40
        return p

    page([(20, "Hybrid Retrieval for Scientific Papers"),
          (16, "Abstract"),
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
    if scanned_page:
        p = doc.new_page()
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 260), False)
        pix.set_rect(pix.irect, (240, 235, 220))
        p.insert_image(p.rect, pixmap=pix)
    doc.save(path)
    return path


@pytest.fixture
def paper(tmp_path):
    return make_paper(tmp_path / "paper.pdf")


def wait_jobs(client, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        jobs = client.get("/api/jobs").json()
        if jobs and all(j["status"] in ("done", "failed", "cancelled") for j in jobs):
            return jobs
        time.sleep(0.1)
    raise AssertionError(f"jobs did not finish: {client.get('/api/jobs').json()}")


def install_fake_models(fake_llama):
    """Point the app at the fake binary and create placeholder model files."""
    from pdfrag import llama_runtime as lr
    from pdfrag.config import save_settings

    # dots.ocr's layout output is the richest path (boxes, formulas, tables), so the tests drive it explicitly
    save_settings({"runtime": {"llama_server_path": str(fake_llama)}, "ocr": {"model_id": "dots-ocr-q8"}})
    for m in lr.REGISTRY:
        for f in m.files:
            p = lr.file_path(f)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"GGUF")
