import threading

import httpx
import pytest

from pdfrag import llama_runtime as lr
from pdfrag.config import save_settings

from .conftest import install_fake_models


def test_download_resumes(tmp_path):
    payload = bytes(range(256)) * 1000
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        rng = request.headers.get("range")
        calls.append(rng)
        if rng:
            start = int(rng.split("=")[1].rstrip("-"))
            return httpx.Response(206, content=payload[start:])
        return httpx.Response(200, content=payload)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    dest = tmp_path / "m.gguf"
    part = dest.with_suffix(".gguf.part")
    part.write_bytes(payload[:1000])
    seen = []
    lr.download_file("https://x.test/m.gguf", dest, progress=lambda g, s: seen.append((g, s)), client=client)
    assert dest.read_bytes() == payload and not part.exists()
    assert calls == ["bytes=1000-"] and seen[-1][0] == len(payload)


def test_download_cancel(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x" * (3 << 20))))
    ev = threading.Event()
    ev.set()
    with pytest.raises(lr.DownloadCancelled):
        lr.download_file("https://x.test/a", tmp_path / "a.gguf", ev, client=client)


def test_model_status_and_missing_binary(data_dir):
    st = lr.model_status()
    assert {m["id"] for m in st} >= {"dots-ocr-q8", "bge-m3-q8", "bge-reranker-v2-m3-q8"}
    assert next(m for m in st if m["purpose"] == "ocr" and m["default"])["id"] == "paddleocr-vl-1.5"
    from pdfrag.config import load_settings
    assert load_settings()["ocr"]["model_id"] == "paddleocr-vl-1.5", "the default model is the one the settings use"
    assert not any(m["downloaded"] for m in st)
    save_settings({"runtime": {"llama_server_path": str(data_dir / "nope.exe")}})
    with pytest.raises(RuntimeError):
        lr.runtime().aux_server("embedding", "bge-m3-q8")


def test_server_lifecycle(fake_llama):
    install_fake_models(fake_llama)
    rt = lr.runtime()
    url = rt.aux_server("embedding", "bge-m3-q8")
    assert httpx.get(url + "/health").status_code == 200
    assert rt.aux_server("embedding", "bge-m3-q8") == url, "same model reuses the process"
    base, spec, prompt = rt.ocr_server()
    assert spec.id == "dots-ocr-q8" and "layout" in prompt
    assert rt.status()["servers"]["ocr"]["running"]
    rt.servers["ocr"].stop()
    assert not rt.servers["ocr"].running()


def test_ocr_custom_model_requires_paths(fake_llama):
    install_fake_models(fake_llama)
    save_settings({"ocr": {"model_id": "custom"}})
    with pytest.raises(RuntimeError, match="Custom OCR"):
        lr.runtime().ocr_server()


def test_ocr_and_retrieval_models_never_share_ram(fake_llama):
    install_fake_models(fake_llama)
    rt = lr.runtime()
    rt.aux_server("embedding", "bge-m3-q8")
    rt.aux_server("rerank", "bge-reranker-v2-m3-q8")
    rt.ocr_server()
    st = rt.status()["servers"]
    assert st["ocr"]["running"] and not st["embedding"]["running"] and not st["rerank"]["running"]
    rt.aux_server("embedding", "bge-m3-q8")
    assert not rt.status()["servers"]["ocr"]["running"]


def test_busy_model_is_not_unloaded(fake_llama):
    install_fake_models(fake_llama)
    rt = lr.runtime()
    rt.ocr_server()
    rt.servers["ocr"].in_use = 1
    rt.aux_server("embedding", "bge-m3-q8")
    assert rt.servers["ocr"].running()
    rt.servers["ocr"].in_use = 0


def test_import_existing_files(tmp_path):
    src = tmp_path / "my-copy.gguf"
    src.write_bytes(b"GGUF-data")
    assert lr.import_files("bge-m3-q8", {"bge-m3-Q8_0.gguf": str(src)}) == ["bge-m3-Q8_0.gguf"]
    assert lr.is_downloaded(lr.spec("bge-m3-q8"))
    with pytest.raises(FileNotFoundError):
        lr.import_files("bge-m3-q8", {"bge-m3-Q8_0.gguf": str(tmp_path / "missing.gguf")})
