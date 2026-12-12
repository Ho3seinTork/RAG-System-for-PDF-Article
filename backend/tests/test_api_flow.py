"""End to end: import a paper, extract + OCR + index it, retrieve, chat with every engine."""
import json

import pytest
from fastapi.testclient import TestClient

from pdfrag.config import save_settings
from pdfrag.server import create_app

from .conftest import install_fake_models, wait_jobs


@pytest.fixture
def client(fake_llama, fake_cloud):
    install_fake_models(fake_llama)
    save_settings({"ocr": {"idle_unload_seconds": 0}})
    app = create_app()
    with TestClient(app) as c:
        r = c.post("/api/providers", json={"id": "fakecloud", "name": "Fake cloud", "kind": "openai",
                                           "base_url": fake_cloud, "needs_key": True})
        assert r.status_code == 200
        c.put("/api/providers/fakecloud/key", json={"key": "sk-test"})
        yield c


def upload(client, paper):
    with open(paper, "rb") as f:
        r = client.post("/api/documents", files={"file": ("paper.pdf", f, "application/pdf")})
    assert r.status_code == 200, r.text
    return r.json()


def chat(client, **body):
    base = {"provider_id": "fakecloud", "model": "fake-model", "language": "English"}
    with client.stream("POST", "/api/chat", json={**base, **body}) as r:
        assert r.status_code == 200
        events = [json.loads(line[5:]) for line in r.iter_lines() if line.startswith("data:")]
    return events


def test_full_pipeline(client, paper):
    up = upload(client, paper)
    doc_id = up["doc_id"]
    assert up["new"] and up["job"]["kind"] == "process"
    jobs = wait_jobs(client)
    assert all(j["status"] == "done" for j in jobs), jobs

    pages = client.get(f"/api/documents/{doc_id}/pages").json()
    assert [p["method"] for p in pages] == ["text", "text", "ocr:dots-ocr-q8"]
    servers = client.get("/api/local-models").json()["runtime"]["servers"]
    assert not servers["ocr"]["running"] and servers["embedding"]["running"], "OCR RAM is released before embedding"
    assert "Scanned Appendix" in pages[2]["markdown"] and "$$" in pages[2]["markdown"]
    assert pages[2]["boxes"] and pages[2]["ocr_raw"].startswith("[")

    chunks = client.get(f"/api/documents/{doc_id}/chunks").json()
    assert len(chunks) >= 4 and all(c["has_embedding"] for c in chunks)
    assert any(c["page_start"] == 3 for c in chunks)

    # duplicate upload is recognised
    assert upload(client, paper) == {"doc_id": doc_id, "new": False, "job": None}

    # retrieval only, with a trace for every stage
    r = client.post("/api/retrieve", json={"doc_ids": [doc_id], "question": "hybrid recall at five held-out", "engine": "hybrid"}).json()
    stages = [s["stage"] for s in r["trace"]]
    assert stages == ["bm25", "dense", "fusion", "rerank", "selected"]
    assert "0.82" in r["chunks"][0]["text"]
    assert {"bm25", "rrf", "rerank"} <= set(r["chunks"][0]["scores"])

    # chat: all four engines at once (compare mode)
    events = chat(client, doc_ids=[doc_id], question="What recall does the hybrid retriever reach?",
                  engines=["full", "hybrid", "contextual", "agentic"])
    assert events[0]["type"] == "conversation" and events[-1]["type"] == "all_done"
    conv_id = events[0]["conv_id"]
    by_engine = {}
    for e in events:
        if "engine" in e:
            by_engine.setdefault(e["engine"], []).append(e)
    assert set(by_engine) == {"full", "hybrid", "contextual", "agentic"}
    for eng, evs in by_engine.items():
        types = [e["type"] for e in evs]
        assert "error" not in types, (eng, evs)
        assert "sources" in types and "done" in types
        text = "".join(e["text"] for e in evs if e["type"] == "text")
        assert "[C" in text, eng
    agent_steps = [e["step"] for e in by_engine["agentic"] if e["type"] == "trace" and e["step"]["stage"] == "agent"]
    assert [s["args"] for s in agent_steps][:2] == [{"query": "calibration error held-out"}, {"section": "Methods"}]

    msgs = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert [m["role"] for m in msgs].count("assistant") == 4
    for m in msgs:
        if m["role"] == "assistant":
            source_ids = {s["id"] for s in m["meta"]["sources"]}
            assert m["meta"]["citations"] and set(m["meta"]["citations"]) <= source_ids, m["meta"]["engine"]
            assert all(s["boxes"] for s in m["meta"]["sources"])
    assert client.get("/api/usage").json()

    # follow-up in the same conversation, no retrieval, with a prompt template
    ev2 = chat(client, conv_id=conv_id, doc_ids=[doc_id], question="Translate: {selection}", selection="Hello", engines=[])
    assert any(e["type"] == "done" and e["engine"] == "none" for e in ev2)
    msgs = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert msgs[-2]["content"] == "Translate: Hello"

    # manual edit, then rebuild the index
    client.put(f"/api/documents/{doc_id}/pages/1", json={"markdown": "# Edited\n\nCompletely new words about zebras."})
    client.post(f"/api/documents/{doc_id}/reindex")
    wait_jobs(client)
    texts = " ".join(c["text"] for c in client.get(f"/api/documents/{doc_id}/chunks").json())
    assert "zebras" in texts
    assert client.get(f"/api/documents/{doc_id}/pages").json()[0]["edited"] == 1

    # contextual retrieval: write contexts with the chat model
    client.post(f"/api/documents/{doc_id}/contextualize", json={"provider_id": "fakecloud", "model": "fake-model"})
    wait_jobs(client)
    chunks = client.get(f"/api/documents/{doc_id}/chunks").json()
    assert all(c["context"] for c in chunks) and all(c["has_ctx_embedding"] for c in chunks)
    r = client.post("/api/retrieve", json={"doc_ids": [doc_id], "question": "zebras", "engine": "contextual"}).json()
    assert r["trace"][0]["message"].startswith(f"{len(chunks)}/{len(chunks)} chunks")
    assert any(s["stage"] == "expand" for s in r["trace"])

    # OCR again on one page, on demand
    job = client.post(f"/api/documents/{doc_id}/ocr", json={"pages": [2]}).json()
    assert job["kind"] == "ocr"
    wait_jobs(client)
    assert client.get(f"/api/documents/{doc_id}/pages").json()[1]["method"] == "ocr:dots-ocr-q8"

    # exports and files
    assert client.get(f"/api/documents/{doc_id}/export.md").text.startswith("# ")
    assert client.get(f"/api/documents/{doc_id}/file").content[:4] == b"%PDF"
    assert client.get(f"/api/documents/{doc_id}/pages/1/image").content[:4] == b"\x89PNG"
    assert "### You" in client.get(f"/api/conversations/{conv_id}/export.md").text

    # activity log saw the work
    kinds = {e["kind"] for e in client.get("/api/events/history").json()}
    assert {"job", "log", "page", "ocr_stream", "runtime"} <= kinds

    client.delete(f"/api/documents/{doc_id}")
    assert client.get("/api/documents").json() == []


def test_bm25_only_when_embeddings_off(client, paper):
    save_settings({"embedding": {"mode": "off"}, "reranker": {"mode": "off"}})
    doc_id = upload(client, paper)["doc_id"]
    wait_jobs(client)
    r = client.post("/api/retrieve", json={"doc_ids": [doc_id], "question": "reciprocal rank fusion of dense and keyword retrieval", "engine": "hybrid"}).json()
    msgs = {s["stage"]: s["message"] for s in r["trace"]}
    assert "skipped" in msgs["dense"] and "keeping fused order" in msgs["rerank"]
    assert "fusion" in r["chunks"][0]["text"].lower()


def test_no_ocr_model_keeps_page_for_later(client, paper, data_dir):
    from pdfrag import llama_runtime as lr
    for f in lr.spec("dots-ocr-q8").files:
        lr.file_path(f).unlink()
    doc_id = upload(client, paper)["doc_id"]
    wait_jobs(client)
    pages = client.get(f"/api/documents/{doc_id}/pages").json()
    assert pages[2]["method"] == "needs_ocr"
    logs = [e["message"] for e in client.get("/api/events/history").json() if e["kind"] == "log"]
    assert any("OCR skipped" in m for m in logs)


def test_ocr_model_crash_still_indexes_the_text_pages(client, paper):
    """If llama-server dies while reading a scanned page, the paper is still indexed and the page stays marked."""
    save_settings({"ocr": {"custom_prompt": "CRASH layout"}})
    doc_id = upload(client, paper)["doc_id"]
    jobs = wait_jobs(client)
    assert all(j["status"] == "done" for j in jobs), jobs
    pages = client.get(f"/api/documents/{doc_id}/pages").json()
    assert [p["method"] for p in pages] == ["text", "text", "needs_ocr"]
    chunks = client.get(f"/api/documents/{doc_id}/chunks").json()
    assert chunks and all(c["page_start"] <= 2 for c in chunks)
    logs = [e["message"] for e in client.get("/api/events/history").json() if e["kind"] == "log"]
    assert any("OCR skipped" in m and "stopped while reading page 3" in m for m in logs)
    # after the crash a manual OCR of that page gets a fresh server; the failure is reported, not hung
    save_settings({"ocr": {"custom_prompt": ""}})
    client.post(f"/api/documents/{doc_id}/ocr", json={"pages": [3]})
    wait_jobs(client)
    assert client.get(f"/api/documents/{doc_id}/pages").json()[2]["method"].startswith("ocr")


def test_settings_providers_prompts(client):
    s = client.put("/api/settings", json={"rag": {"hybrid": {"top_k": 3}}}).json()
    assert s["rag"]["hybrid"]["top_k"] == 3 and s["rag"]["hybrid"]["candidates"] == 40
    provs = {p["id"]: p for p in client.get("/api/providers").json()}
    assert {"openai", "anthropic", "gemini", "deepseek", "qwen", "openrouter", "ollama", "lmstudio"} <= set(provs)
    assert provs["fakecloud"]["has_key"] and not provs["openai"]["has_key"]
    assert client.get("/api/providers/fakecloud/models").json() == ["fake-model", "fake-model-2"]
    t = client.post("/api/providers/fakecloud/test", json={"model": "fake-model"}).json()
    assert t["ok"]
    client.delete("/api/providers/fakecloud")
    assert "fakecloud" not in {p["id"] for p in client.get("/api/providers").json()}

    prompts = client.get("/api/prompts").json()
    assert any(p["name"] == "TL;DR card" and p["builtin"] for p in prompts)
    prompts = client.post("/api/prompts", json={"name": "Mine", "template": "Do {selection}"}).json()
    mine = next(p for p in prompts if p["name"] == "Mine")
    prompts = client.put(f"/api/prompts/{mine['id']}", json={"name": "Mine2", "template": "x"}).json()
    assert any(p["name"] == "Mine2" for p in prompts)
    assert not any(p["name"] == "Mine2" for p in client.delete(f"/api/prompts/{mine['id']}").json())


def test_bad_upload(client, tmp_path):
    bad = tmp_path / "x.pdf"
    bad.write_bytes(b"not a pdf")
    with open(bad, "rb") as f:
        r = client.post("/api/documents", files={"file": ("x.pdf", f, "application/pdf")})
    assert r.status_code == 400
    r = client.post("/api/documents", files={"file": ("x.txt", b"hi", "text/plain")})
    assert r.status_code == 400


def test_chat_error_is_reported(client):
    events = chat(client, provider_id="openai", model="", question="hi")
    assert any(e["type"] == "error" and "No model" in e["error"] for e in events)
