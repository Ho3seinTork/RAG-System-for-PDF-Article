"""HTTP API (FastAPI) that the desktop window talks to over localhost."""
from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__, extract, llama_runtime
from .config import api_key_for, app_dir, get_provider, load_settings, save_settings, secrets
from .db import Database
from .events import bus, log
from .jobs import JobManager
from .llm import ChatRequest, LLMError, list_models, stream_chat
from .prompts import BUILTIN_PROMPTS, fill
from .rag import ENGINES, answer_messages, run_engine
from .rag.engines import Retrieval, extract_citations, make_llm_callable


class _RequestCounter:
    """Pure ASGI middleware (safe with streaming responses) that counts API requests other than /api/health.
    The smoke test reads the count to see that the window really loaded the UI and that it called the API."""

    def __init__(self, app: Any, counter: dict[str, int]) -> None:
        self.app, self.counter = app, counter

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        if scope["type"] == "http" and path.startswith("/api/") and path != "/api/health":
            self.counter["n"] += 1
        await self.app(scope, receive, send)


def _sse(obj: dict[str, Any]) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


# ------------------------------------------------------------------ models
class KeyIn(BaseModel):
    key: str


class ProviderIn(BaseModel):
    id: str | None = None
    name: str
    kind: str = "openai"
    base_url: str
    needs_key: bool = True
    models: list[str] = []
    enabled: bool = True


class TitleIn(BaseModel):
    title: str


class PageIn(BaseModel):
    markdown: str


class PagesIn(BaseModel):
    pages: list[int]


class CtxIn(BaseModel):
    provider_id: str
    model: str
    only_missing: bool = True


class RetrieveIn(BaseModel):
    doc_ids: list[int]
    question: str
    engine: str = "hybrid"


class ChatIn(BaseModel):
    conv_id: int | None = None
    doc_ids: list[int] = []
    question: str
    engines: list[str] = []
    provider_id: str
    model: str
    temperature: float | None = None
    max_tokens: int | None = None
    selection: str = ""
    page: int | None = None
    language: str = "Persian"
    attach_page_image: bool = False


class ConvIn(BaseModel):
    doc_id: int | None = None
    title: str = "New chat"


class PromptIn(BaseModel):
    name: str
    category: str = "general"
    template: str


# --------------------------------------------------------------------- app
def create_app(db: Database | None = None, static_dir: Path | None = None) -> FastAPI:
    db = db or Database()
    db.seed_prompts(BUILTIN_PROMPTS)
    jobs = JobManager(db)
    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        bus.bind_loop(asyncio.get_running_loop())
        log(f"RAG System for PDF Article {__version__} started", source="app")
        yield

    app = FastAPI(title="RAG System for PDF Article", version=__version__, lifespan=lifespan)
    app.state.db, app.state.jobs = db, jobs
    requests_seen = {"n": 0}
    app.add_middleware(_RequestCounter, counter=requests_seen)

    # ------------------------------------------------------------ basics
    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "version": __version__, "secrets_backend": secrets.backend, "requests": requests_seen["n"]}

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        return load_settings()

    @app.put("/api/settings")
    async def put_settings(request: Request) -> dict[str, Any]:
        body = await request.json()
        body.pop("providers", None)  # providers have their own endpoints
        return save_settings(body)

    @app.get("/api/engines")
    def engines() -> dict[str, str]:
        return ENGINES

    # --------------------------------------------------------- providers
    def _providers_out() -> list[dict[str, Any]]:
        out = []
        for p in load_settings()["providers"]:
            out.append({**p, "has_key": secrets.has(f"api_key:{p['id']}")})
        return out

    @app.get("/api/providers")
    def providers() -> list[dict[str, Any]]:
        return _providers_out()

    @app.post("/api/providers")
    def add_provider(p: ProviderIn) -> list[dict[str, Any]]:
        s = load_settings()
        pid = p.id or "custom-" + str(int(time.time()))
        provs = [x for x in s["providers"] if x["id"] != pid]
        provs.append({**p.model_dump(), "id": pid, "custom": True})
        save_settings({"providers": provs})
        return _providers_out()

    @app.put("/api/providers/{pid}")
    def update_provider(pid: str, p: ProviderIn) -> list[dict[str, Any]]:
        s = load_settings()
        provs = [{**x, **p.model_dump(exclude={"id"})} if x["id"] == pid else x for x in s["providers"]]
        save_settings({"providers": provs})
        return _providers_out()

    @app.delete("/api/providers/{pid}")
    def delete_provider(pid: str) -> list[dict[str, Any]]:
        s = load_settings()
        save_settings({"providers": [x for x in s["providers"] if x["id"] != pid or not x.get("custom")]})
        secrets.set(f"api_key:{pid}", "")
        return _providers_out()

    @app.put("/api/providers/{pid}/key")
    def set_key(pid: str, k: KeyIn) -> dict[str, Any]:
        secrets.set(f"api_key:{pid}", k.key.strip())
        return {"ok": True, "has_key": bool(k.key.strip())}

    @app.put("/api/reranker/key")
    def set_rerank_key(k: KeyIn) -> dict[str, Any]:
        secrets.set("api_key:reranker", k.key.strip())
        return {"ok": True}

    @app.get("/api/providers/{pid}/models")
    async def provider_models(pid: str) -> list[str]:
        s = load_settings()
        p = get_provider(s, pid)
        if not p:
            raise HTTPException(404, "provider not found")
        try:
            models = await list_models(p, api_key_for(pid))
        except (LLMError, Exception) as e:  # noqa: BLE001
            raise HTTPException(502, f"could not list models: {e}") from e
        provs = [{**x, "models": models} if x["id"] == pid else x for x in s["providers"]]
        save_settings({"providers": provs})
        return models

    @app.post("/api/providers/{pid}/test")
    async def provider_test(pid: str, request: Request) -> dict[str, Any]:
        body = await request.json()
        p = get_provider(load_settings(), pid)
        if not p:
            raise HTTPException(404, "provider not found")
        req = ChatRequest(provider=p, api_key=api_key_for(pid), model=body.get("model", ""), max_tokens=20,
                          messages=[{"role": "user", "content": "Reply with the single word: ready"}])
        t0 = time.time()
        try:
            text = []
            async for ev in stream_chat(req):
                if ev["type"] == "text":
                    text.append(ev["text"])
            return {"ok": True, "reply": "".join(text).strip(), "seconds": round(time.time() - t0, 2)}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": str(e)}

    # ------------------------------------------------------ local models
    @app.get("/api/local-models")
    def local_models() -> dict[str, Any]:
        return {"models": llama_runtime.model_status(), "runtime": llama_runtime.runtime().status()}

    @app.post("/api/local-models/{mid}/download")
    def download(mid: str) -> dict[str, Any]:
        try:
            started = llama_runtime.downloads.start(mid)
        except KeyError as e:
            raise HTTPException(404, "unknown model") from e
        return {"started": started}

    @app.post("/api/local-models/{mid}/import")
    async def import_model(mid: str, request: Request) -> dict[str, Any]:
        body = await request.json()
        try:
            done = await asyncio.to_thread(llama_runtime.import_files, mid, body.get("paths", {}))
        except KeyError as e:
            raise HTTPException(404, "unknown model") from e
        except OSError as e:
            raise HTTPException(400, f"could not use that file: {e}") from e
        return {"imported": done}

    @app.post("/api/local-models/{mid}/cancel")
    def cancel_download(mid: str) -> dict[str, Any]:
        llama_runtime.downloads.cancel(mid)
        return {"ok": True}

    @app.delete("/api/local-models/{mid}")
    def delete_model(mid: str) -> dict[str, Any]:
        m = llama_runtime.spec(mid)
        if not m:
            raise HTTPException(404, "unknown model")
        for f in m.files:
            for p in (llama_runtime.file_path(f), llama_runtime.file_path(f).with_suffix(llama_runtime.file_path(f).suffix + ".part")):
                if p.exists():
                    p.unlink()
        return {"ok": True}

    @app.post("/api/runtime/{purpose}/stop")
    def stop_server(purpose: str) -> dict[str, Any]:
        s = llama_runtime.runtime().servers.get(purpose)
        if s:
            s.stop()
        return llama_runtime.runtime().status()

    # --------------------------------------------------------- documents
    @app.get("/api/documents")
    def documents() -> list[dict[str, Any]]:
        return db.documents()

    @app.post("/api/documents")
    async def upload(file: UploadFile = File(...)) -> dict[str, Any]:
        if not (file.filename or "").lower().endswith(".pdf"):
            raise HTTPException(400, "only PDF files")
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            while block := await file.read(1 << 20):
                tmp.write(block)
            tmp_path = Path(tmp.name)
        try:
            doc_id, is_new = await asyncio.to_thread(jobs.import_pdf, tmp_path, file.filename or "paper.pdf")
        except Exception as e:  # noqa: BLE001
            raise HTTPException(400, f"could not open this PDF: {e}") from e
        finally:
            tmp_path.unlink(missing_ok=True)
        job = jobs.process(doc_id) if is_new else None
        return {"doc_id": doc_id, "new": is_new, "job": job.as_dict() if job else None}

    def _doc(doc_id: int) -> dict[str, Any]:
        d = db.document(doc_id)
        if not d:
            raise HTTPException(404, "document not found")
        return d

    @app.get("/api/documents/{doc_id}")
    def document(doc_id: int) -> dict[str, Any]:
        return _doc(doc_id)

    @app.patch("/api/documents/{doc_id}")
    def rename(doc_id: int, t: TitleIn) -> dict[str, Any]:
        _doc(doc_id)
        db.rename_document(doc_id, t.title)
        return _doc(doc_id)

    @app.delete("/api/documents/{doc_id}")
    def delete_doc(doc_id: int) -> dict[str, Any]:
        d = _doc(doc_id)
        db.delete_document(doc_id)
        if not db.one("SELECT 1 FROM documents WHERE sha256=?", (d["sha256"],)):
            Path(d["path"]).unlink(missing_ok=True)
        return {"ok": True}

    @app.get("/api/documents/{doc_id}/file")
    def doc_file(doc_id: int) -> FileResponse:
        return FileResponse(_doc(doc_id)["path"], media_type="application/pdf")

    @app.get("/api/documents/{doc_id}/pages")
    def pages(doc_id: int) -> list[dict[str, Any]]:
        _doc(doc_id)
        return db.pages(doc_id)

    @app.get("/api/documents/{doc_id}/pages/{page_no}/image")
    def page_image(doc_id: int, page_no: int, dpi: int = 110) -> Response:
        png, _ = extract.render_page_png(_doc(doc_id)["path"], page_no, dpi=min(dpi, 220))
        return Response(png, media_type="image/png")

    @app.put("/api/documents/{doc_id}/pages/{page_no}")
    def edit_page(doc_id: int, page_no: int, p: PageIn) -> dict[str, Any]:
        page = db.page(doc_id, page_no)
        if not page:
            raise HTTPException(404, "page not found")
        db.save_page(doc_id, page_no, method=page["method"], markdown=p.markdown, boxes=page["boxes"], ocr_raw=page["ocr_raw"], edited=True)
        log(f"page {page_no} edited by hand", source="editor", doc_id=doc_id)
        return db.page(doc_id, page_no) or {}

    @app.post("/api/documents/{doc_id}/pages/{page_no}/revert")
    def revert_page(doc_id: int, page_no: int) -> dict[str, Any]:
        page = db.page(doc_id, page_no)
        if not page:
            raise HTTPException(404, "page not found")
        db.save_page(doc_id, page_no, method="pending", markdown="", boxes=[])
        return jobs.process(doc_id, auto_ocr=False).as_dict()

    @app.post("/api/documents/{doc_id}/ocr")
    def run_ocr(doc_id: int, p: PagesIn) -> dict[str, Any]:
        d = _doc(doc_id)
        pages_ = sorted({n for n in p.pages if 1 <= n <= d["page_count"]})
        if not pages_:
            raise HTTPException(400, "no valid pages")
        return jobs.ocr(doc_id, pages_).as_dict()

    @app.post("/api/documents/{doc_id}/reprocess")
    def reprocess(doc_id: int) -> dict[str, Any]:
        _doc(doc_id)
        return jobs.process(doc_id).as_dict()

    @app.post("/api/documents/{doc_id}/reindex")
    def reindex(doc_id: int) -> dict[str, Any]:
        _doc(doc_id)
        return jobs.reindex(doc_id).as_dict()

    @app.post("/api/documents/{doc_id}/embed")
    def embed(doc_id: int) -> dict[str, Any]:
        _doc(doc_id)
        return jobs.embed(doc_id).as_dict()

    @app.post("/api/documents/{doc_id}/contextualize")
    def contextualize(doc_id: int, c: CtxIn) -> dict[str, Any]:
        _doc(doc_id)
        return jobs.contextualize(doc_id, c.provider_id, c.model, c.only_missing).as_dict()

    @app.get("/api/documents/{doc_id}/chunks")
    def chunks(doc_id: int) -> list[dict[str, Any]]:
        _doc(doc_id)
        return db.chunks([doc_id])

    @app.get("/api/chunks/{chunk_id}")
    def chunk(chunk_id: int) -> dict[str, Any]:
        c = db.chunk(chunk_id)
        if not c:
            raise HTTPException(404, "chunk not found")
        return c

    @app.get("/api/documents/{doc_id}/export.md", response_class=PlainTextResponse)
    def export_doc(doc_id: int) -> str:
        d = _doc(doc_id)
        body = "\n\n".join(f"<!-- page {p['page_no']} -->\n{p['markdown']}" for p in db.pages(doc_id))
        return f"# {d['title']}\n\n{body}"

    @app.post("/api/retrieve")
    async def retrieve(r: RetrieveIn) -> dict[str, Any]:
        if r.engine == "agentic":
            raise HTTPException(400, "the agentic engine needs a chat model; use the chat panel")
        res = await run_engine(r.engine, db, r.doc_ids, r.question, load_settings()["rag"], None)
        return {"engine": res.engine, "trace": res.trace, "chunks": res.chunks, "note": res.note}

    # -------------------------------------------------------------- jobs
    @app.get("/api/jobs")
    def list_jobs() -> list[dict[str, Any]]:
        return jobs.list()

    @app.post("/api/jobs/{job_id}/cancel")
    def cancel_job(job_id: int) -> dict[str, Any]:
        jobs.cancel(job_id)
        return {"ok": True}

    # ------------------------------------------------------------ events
    @app.get("/api/events/history")
    def history(since: int = 0) -> list[dict[str, Any]]:
        return bus.history(since)

    @app.get("/api/events")
    async def events(request: Request) -> StreamingResponse:
        q = bus.subscribe()

        async def gen() -> AsyncIterator[str]:
            try:
                yield ": connected\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15)
                        yield _sse(ev)
                    except asyncio.TimeoutError:
                        yield ": ping\n\n"
            finally:
                bus.unsubscribe(q)

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    # ----------------------------------------------------- conversations
    @app.get("/api/conversations")
    def conversations(doc_id: int | None = None) -> list[dict[str, Any]]:
        return db.conversations(doc_id)

    @app.post("/api/conversations")
    def new_conv(c: ConvIn) -> dict[str, Any]:
        cid = db.new_conversation(c.doc_id, c.title)
        return db.one("SELECT * FROM conversations WHERE id=?", (cid,)) or {}

    @app.patch("/api/conversations/{conv_id}")
    def rename_conv(conv_id: int, t: TitleIn) -> dict[str, Any]:
        db.rename_conversation(conv_id, t.title)
        return {"ok": True}

    @app.delete("/api/conversations/{conv_id}")
    def delete_conv(conv_id: int) -> dict[str, Any]:
        db.delete_conversation(conv_id)
        return {"ok": True}

    @app.get("/api/conversations/{conv_id}/messages")
    def conv_messages(conv_id: int) -> list[dict[str, Any]]:
        return db.messages(conv_id)

    @app.get("/api/conversations/{conv_id}/export.md", response_class=PlainTextResponse)
    def export_conv(conv_id: int) -> str:
        out = []
        for m in db.messages(conv_id):
            who = "You" if m["role"] == "user" else f"Assistant ({m['meta'].get('engine', '')}, {m['meta'].get('model', '')})"
            out.append(f"### {who}\n\n{m['content']}")
        return "\n\n".join(out)

    # -------------------------------------------------------------- chat
    @app.post("/api/chat")
    async def chat(c: ChatIn) -> StreamingResponse:
        settings = load_settings()
        prov = get_provider(settings, c.provider_id)
        if not prov:
            raise HTTPException(404, "provider not found")
        docs = {d: db.document(d) for d in c.doc_ids}
        docs = {k: v for k, v in docs.items() if v}
        conv_id = c.conv_id or db.new_conversation(c.doc_ids[0] if len(c.doc_ids) == 1 else None, c.question[:60] or "New chat")
        page_text = ""
        if c.page and c.doc_ids:
            pg = db.page(c.doc_ids[0], c.page)
            page_text = pg["markdown"] if pg else ""
        first_doc = next(iter(docs.values()), {})
        question = fill(c.question, {"selection": c.selection, "title": first_doc.get("title", ""), "page": c.page or "",
                                     "page_text": page_text, "language": c.language})
        history = db.messages(conv_id)
        db.add_message(conv_id, "user", question, {"selection": c.selection, "engines": c.engines, "doc_ids": c.doc_ids})
        engines = [e for e in c.engines if e in ENGINES] or ["none"]
        base_req = ChatRequest(provider=prov, api_key=api_key_for(prov["id"]), model=c.model, messages=[],
                               temperature=c.temperature, max_tokens=c.max_tokens or settings["chat"]["max_tokens"])
        image_b64 = None
        if c.attach_page_image and c.page and c.doc_ids:
            png, _ = await asyncio.to_thread(extract.render_page_png, docs[c.doc_ids[0]]["path"], c.page, 130)
            image_b64 = base64.b64encode(png).decode()
        queue: asyncio.Queue = asyncio.Queue()

        async def run_one(engine: str) -> None:
            async def trace(step: dict[str, Any]) -> None:
                await queue.put({"engine": engine, "type": "trace", "step": step})

            usage_all: list[dict[str, Any]] = []
            try:
                if engine == "none" or not docs:
                    retrieval = Retrieval("none")
                else:
                    retrieval = await run_engine(engine, db, list(docs), question, settings["rag"], trace,
                                                 llm=make_llm_callable(base_req))
                    usage_all += retrieval.usage
                sources = [{"id": ch["id"], "doc_id": ch["doc_id"], "section": ch["section"], "page_start": ch["page_start"],
                            "page_end": ch["page_end"], "boxes": ch["boxes"], "text": ch["text"], "scores": ch.get("scores", {})}
                           for ch in retrieval.chunks]
                await queue.put({"engine": engine, "type": "sources", "chunks": sources})
                hist = [m for m in history if m["role"] == "user" or m["meta"].get("engine") in (engine, None)]
                if retrieval.chunks:
                    system, msgs = answer_messages(question, retrieval, hist, docs, c.selection)
                else:
                    system = ("You are a helpful research assistant. Reply in the language the user writes in. Use Markdown and LaTeX for formulas."
                              + (f"\nThe user is reading: {first_doc.get('title', '')}" if first_doc else ""))
                    msgs = [{"role": m["role"], "content": m["content"]} for m in hist[-12:]]
                    q = question if not c.selection else f"Selected passage:\n\"\"\"\n{c.selection}\n\"\"\"\n\n{question}"
                    msgs.append({"role": "user", "content": q})
                if image_b64:
                    msgs[-1]["images"] = [image_b64]
                req = ChatRequest(provider=prov, api_key=base_req.api_key, model=c.model, messages=msgs, system=system,
                                  temperature=c.temperature, max_tokens=base_req.max_tokens)
                text: list[str] = []
                usage: dict[str, Any] = {}
                t0 = time.time()
                async for ev in stream_chat(req):
                    if ev["type"] == "text":
                        text.append(ev["text"])
                    if ev["type"] == "usage":
                        usage = ev
                    await queue.put({"engine": engine, **ev})
                answer = "".join(text)
                usage_all.append(usage)
                for u in usage_all:
                    if u:
                        db.add_usage(prov["id"], c.model, f"chat:{engine}", u.get("input", 0), u.get("output", 0), bool(u.get("estimated")))
                mid = db.add_message(conv_id, "assistant", answer, {
                    "engine": engine, "provider": prov["id"], "model": c.model, "sources": sources, "trace": retrieval.trace,
                    "citations": extract_citations(answer), "usage": usage_all, "seconds": round(time.time() - t0, 1)})
                await queue.put({"engine": engine, "type": "done", "message_id": mid})
            except Exception as e:  # noqa: BLE001
                log(f"chat ({engine}) failed: {e}", source="chat", level="error")
                await queue.put({"engine": engine, "type": "error", "error": str(e)})

        async def gen() -> AsyncIterator[str]:
            yield _sse({"type": "conversation", "conv_id": conv_id, "engines": engines})
            tasks = [asyncio.create_task(run_one(e)) for e in engines]
            finished = 0
            while finished < len(engines):
                ev = await queue.get()
                if ev["type"] in ("done", "error"):
                    finished += 1
                yield _sse(ev)
            await asyncio.gather(*tasks, return_exceptions=True)
            yield _sse({"type": "all_done"})

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    # ----------------------------------------------------------- prompts
    @app.get("/api/prompts")
    def prompts() -> list[dict[str, Any]]:
        return db.prompts()

    @app.post("/api/prompts")
    def add_prompt(p: PromptIn) -> list[dict[str, Any]]:
        db.upsert_prompt(None, p.name, p.category, p.template)
        return db.prompts()

    @app.put("/api/prompts/{pid}")
    def edit_prompt(pid: int, p: PromptIn) -> list[dict[str, Any]]:
        db.upsert_prompt(pid, p.name, p.category, p.template)
        return db.prompts()

    @app.delete("/api/prompts/{pid}")
    def del_prompt(pid: int) -> list[dict[str, Any]]:
        db.delete_prompt(pid)
        return db.prompts()

    @app.get("/api/usage")
    def usage() -> list[dict[str, Any]]:
        return db.usage_summary()

    # ------------------------------------------------------------ static
    static_dir = static_dir or _find_static()
    if static_dir and (static_dir / "index.html").exists():
        app.mount("/", StaticFiles(directory=static_dir, html=True), name="ui")
    else:
        @app.get("/")
        def no_ui() -> HTMLResponse:
            return HTMLResponse("<h3>RAG System for PDF Article API is running. Build the UI with <code>npm run build</code> in /frontend.</h3>")

    return app


def _find_static() -> Path | None:
    for p in (app_dir() / "frontend" / "dist", app_dir() / "ui"):
        if (p / "index.html").exists():
            return p
    return None
