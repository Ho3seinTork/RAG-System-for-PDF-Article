"""Background jobs: import, OCR, indexing, embeddings, contextualization.

Jobs run in worker threads, report each step to the event bus, and can be
cancelled between steps. The UI lists them in the Activity panel.
"""
from __future__ import annotations

import asyncio
import itertools
import shutil
import subprocess
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from . import chunking, extract, ocr
from .config import api_key_for, get_provider, library_dir, load_settings
from .db import Database
from .events import bus, log
from .llama_runtime import runtime
from .llm import ChatRequest, complete
from .retrieval import EmbeddingUnavailable, embed_texts, embedding_model_name

_ids = itertools.count(1)


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, kind: str, doc_id: int | None, title: str) -> None:
        self.id = next(_ids)
        self.kind, self.doc_id, self.title = kind, doc_id, title
        self.status = "queued"
        self.done = self.total = 0
        self.step = ""
        self.error = ""
        self.started = time.time()
        self.finished: float | None = None
        self.cancel_event = threading.Event()

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "doc_id": self.doc_id, "title": self.title, "status": self.status,
                "done": self.done, "total": self.total, "step": self.step, "error": self.error,
                "started": self.started, "finished": self.finished}

    def progress(self, done: int, total: int, step: str) -> None:
        if self.cancel_event.is_set():
            raise Cancelled()
        self.done, self.total, self.step = done, total, step
        bus.publish("job", step, job=self.as_dict())


class JobManager:
    def __init__(self, db: Database) -> None:
        self.db = db
        self.jobs: dict[int, Job] = {}
        # one heavy local-model job at a time keeps an 8 GB machine responsive
        self._heavy = threading.Lock()

    def list(self) -> list[dict[str, Any]]:
        return [j.as_dict() for j in sorted(self.jobs.values(), key=lambda j: -j.id)[:50]]

    def cancel(self, job_id: int) -> None:
        j = self.jobs.get(job_id)
        if j:
            j.cancel_event.set()

    def submit(self, kind: str, doc_id: int | None, title: str, fn: Callable[[Job], None], heavy: bool = True) -> Job:
        job = Job(kind, doc_id, title)
        self.jobs[job.id] = job
        bus.publish("job", f"queued: {title}", job=job.as_dict())

        def run() -> None:
            lock = self._heavy if heavy else _NullLock()
            with lock:
                job.status = "running"
                job.started = time.time()
                bus.publish("job", f"started: {title}", job=job.as_dict())
                try:
                    fn(job)
                    job.status = "done"
                except Cancelled:
                    job.status = "cancelled"
                except Exception as e:  # noqa: BLE001
                    job.status, job.error = "failed", str(e)
                    log(traceback.format_exc(), source=f"job:{kind}", level="error")
                finally:
                    job.finished = time.time()
                    bus.publish("job", f"{job.status}: {title}", job=job.as_dict())
                    if doc_id is not None:
                        bus.publish("doc", "", doc_id=doc_id)

        threading.Thread(target=run, daemon=True).start()
        return job

    # ---------------------------------------------------------------- import
    def import_pdf(self, src: Path, original_name: str) -> tuple[int, bool]:
        sha = extract.sha256_file(src)
        existing = self.db.one("SELECT id FROM documents WHERE sha256=?", (sha,))
        if existing:
            return existing["id"], False
        dest = library_dir() / f"{sha}.pdf"
        if not dest.exists():
            shutil.copyfile(src, dest)
        info = extract.inspect_pdf(dest)
        doc_id = self.db.add_document(info["title"], original_name, str(dest), sha, info["page_sizes"])
        self.db.update_doc_meta(doc_id, toc=info["toc"])
        log(f"imported {original_name}: {len(info['page_sizes'])} pages", source="import")
        return doc_id, True

    def process(self, doc_id: int, auto_ocr: bool = True) -> Job:
        doc = self.db.document(doc_id)
        assert doc
        return self.submit("process", doc_id, f"Extract text: {doc['title'][:60]}", lambda job: self._process(job, doc, auto_ocr))

    def _process(self, job: Job, doc: dict[str, Any], auto_ocr: bool) -> None:
        settings = load_settings()
        path, doc_id = doc["path"], doc["id"]
        self.db.set_doc_status(doc_id, "extracting")
        kinds = extract.classify_pages(path, settings["extraction"]["min_chars_for_text_layer"])
        text_pages = [i + 1 for i, k in enumerate(kinds) if k == "text"]
        ocr_pages = [i + 1 for i, k in enumerate(kinds) if k == "needs_ocr"]
        log(f"{len(text_pages)} pages with a text layer, {len(ocr_pages)} need OCR", source="extract", doc_id=doc_id)
        job.progress(0, len(kinds), "checking text layers")
        existing = {p["page_no"]: p for p in self.db.pages(doc_id)}
        todo = [p for p in text_pages if not existing[p]["edited"]]
        if todo:
            res = extract.extract_text_pages(path, todo, drop_headers_footers=settings["extraction"]["drop_headers_footers"],
                                             progress=lambda d, t, s: job.progress(d, len(kinds), s))
            for page_no, r in res.items():
                self.db.save_page(doc_id, page_no, method="text", markdown=r["markdown"], boxes=r["boxes"])
                bus.publish("page", "", doc_id=doc_id, page=page_no, method="text")
        for p in ocr_pages:
            if not existing[p]["edited"] and existing[p]["method"] == "pending":
                self.db.save_page(doc_id, p, method="needs_ocr", markdown="")
        if ocr_pages and auto_ocr:
            try:
                self._ocr_pages(job, doc, [p for p in ocr_pages if not existing[p]["edited"]])
            except Cancelled:
                raise
            except Exception as e:  # noqa: BLE001 - OCR trouble must not stop the text pages being indexed
                log(f"OCR skipped: {e}", source="ocr", level="warning", doc_id=doc_id)
        self._index(job, doc_id)
        self.db.set_doc_status(doc_id, "ready")

    # ------------------------------------------------------------------- OCR
    def ocr(self, doc_id: int, pages: list[int]) -> Job:
        doc = self.db.document(doc_id)
        assert doc
        label = f"pages {pages[0]}-{pages[-1]}" if len(pages) > 1 else f"page {pages[0]}"
        def run(job: Job) -> None:
            try:
                self._ocr_pages(job, doc, pages)
            finally:
                self._index(job, doc_id)  # pages read before any failure are still indexed
        return self.submit("ocr", doc_id, f"OCR {label}: {doc['title'][:50]}", run)

    def _ocr_pages(self, job: Job, doc: dict[str, Any], pages: list[int]) -> None:
        if not pages:
            return
        cfg = load_settings()["ocr"]
        job.progress(0, len(pages), "starting the local OCR model (first start can take a minute)")
        base_url, spec, prompt = runtime().ocr_server()
        fmt = spec.ocr_format if spec else "markdown"
        model_name = spec.name if spec else "custom"
        server = runtime().servers["ocr"]
        server.in_use += 1
        try:
            self._ocr_loop(job, doc, pages, base_url, spec, prompt, fmt, model_name, cfg)
        finally:
            server.in_use -= 1
        if cfg.get("exclusive_ocr", True):
            server.stop()  # give the RAM back for embeddings and the reranker
        job.progress(len(pages), len(pages), "OCR finished")

    def _ocr_loop(self, job: Job, doc: dict[str, Any], pages: list[int], base_url: str, spec: Any, prompt: str,
                  fmt: str, model_name: str, cfg: dict[str, Any]) -> None:
        for i, page_no in enumerate(pages):
            job.progress(i, len(pages), f"OCR page {page_no} with {model_name}")
            png, scale = extract.render_page_png(doc["path"], page_no, dpi=cfg["dpi"])
            bus.publish("page", "", doc_id=doc["id"], page=page_no, method="ocr_running")
            try:
                r = ocr.ocr_page(base_url, png, scale, prompt, fmt, doc_id=doc["id"], page_no=page_no, max_tokens=cfg["max_tokens"])
            except Exception as e:  # noqa: BLE001
                bus.publish("page", "", doc_id=doc["id"], page=page_no, method="needs_ocr")
                proc = runtime().servers["ocr"].proc
                try:  # a crashed server can take a moment to exit (on Windows through its wrapper)
                    dead = proc is None or proc.wait(timeout=3) is not None
                except subprocess.TimeoutExpired:
                    dead = False
                if dead:
                    raise RuntimeError(f"the OCR model stopped while reading page {page_no}. The llama.cpp lines in the "
                                       "Activity panel say why; a lighter OCR model or a lower DPI "
                                       "(Settings > Local models) usually helps.") from e
                log(f"page {page_no}: OCR failed ({e}); the page stays marked for OCR", source="ocr", level="error",
                    doc_id=doc["id"])
                continue
            runtime().servers["ocr"].touch()
            self.db.save_page(doc["id"], page_no, method=f"ocr:{spec.id if spec else 'custom'}", markdown=r["markdown"],
                              boxes=r["boxes"], ocr_raw=r["raw"])
            log(f"page {page_no}: {len(r['markdown'])} chars in {r['seconds']} s", source="ocr", doc_id=doc["id"])
            bus.publish("page", "", doc_id=doc["id"], page=page_no, method="ocr")

    # ----------------------------------------------------------------- index
    def reindex(self, doc_id: int) -> Job:
        return self.submit("index", doc_id, f"Rebuild chunks and embeddings: doc {doc_id}", lambda job: self._index(job, doc_id))

    def _index(self, job: Job, doc_id: int) -> None:
        cfg = load_settings()["chunking"]
        pages = self.db.pages(doc_id)
        chunks = chunking.build_chunks(pages, cfg["target_words"], cfg["max_words"], cfg["overlap_units"])
        self.db.replace_chunks(doc_id, chunks)
        log(f"{len(chunks)} chunks built", source="index", doc_id=doc_id)
        job.progress(0, 1, f"{len(chunks)} chunks")
        self._embed(job, doc_id, "embedding")

    def embed(self, doc_id: int) -> Job:
        return self.submit("embed", doc_id, f"Embed chunks: doc {doc_id}", lambda job: (self._embed(job, doc_id, "embedding"),
                                                                                         self._embed(job, doc_id, "ctx_embedding")))

    def _embed(self, job: Job, doc_id: int, column: str) -> None:
        if load_settings()["embedding"]["mode"] == "off":
            return
        rows = self.db.chunks([doc_id])
        if column == "ctx_embedding":
            rows = [r for r in rows if r["context"]]
        if not rows:
            return
        texts = [(f"{r['context']}\n\n{r['text']}" if column == "ctx_embedding" else r["text"]) for r in rows]
        model = embedding_model_name()
        try:
            job.progress(0, len(rows), "starting the embedding model")
            vecs = []
            for i in range(0, len(texts), 16):
                vecs.extend(embed_texts(texts[i:i + 16]))
                job.progress(min(i + 16, len(texts)), len(texts), f"embedding chunks ({column})")
            self.db.set_embeddings(column, [(r["id"], v) for r, v in zip(rows, vecs)], model)
        except (EmbeddingUnavailable, RuntimeError, OSError) as e:
            log(f"embeddings skipped ({e}); BM25 still works", source="index", level="warning", doc_id=doc_id)
        except Exception as e:  # noqa: BLE001 - network errors etc.
            log(f"embeddings failed ({e}); BM25 still works", source="index", level="warning", doc_id=doc_id)

    # -------------------------------------------------------- contextualize
    def contextualize(self, doc_id: int, provider_id: str, model: str, only_missing: bool = True) -> Job:
        def run(job: Job) -> None:
            asyncio.run(self._contextualize(job, doc_id, provider_id, model, only_missing))
            self._embed(job, doc_id, "ctx_embedding")
        return self.submit("contextualize", doc_id, f"Contextual retrieval: write context for each chunk (doc {doc_id})", run, heavy=False)

    async def _contextualize(self, job: Job, doc_id: int, provider_id: str, model: str, only_missing: bool) -> None:
        settings = load_settings()
        prov = get_provider(settings, provider_id)
        if not prov:
            raise RuntimeError("provider not found")
        doc = self.db.document(doc_id)
        full = "\n\n".join(p["markdown"] for p in self.db.pages(doc_id))
        full = full[:180_000]
        rows = self.db.chunks([doc_id])
        if only_missing:
            rows = [r for r in rows if not r["context"]]
        for i, r in enumerate(rows):
            job.progress(i, len(rows), f"context for chunk {i + 1}/{len(rows)}")
            req = ChatRequest(
                provider=prov, api_key=api_key_for(prov["id"]), model=model, max_tokens=200,
                system="You write short retrieval contexts.",
                messages=[{"role": "user", "content": CONTEXT_PROMPT.format(title=doc["title"] if doc else "", document=full,
                                                                            section=r["section"], chunk=r["text"])}],
            )
            text, usage = await complete(req)
            self.db.set_chunk_context(r["id"], text.strip())
            self.db.add_usage(prov["id"], model, "contextualize", usage.get("input", 0), usage.get("output", 0), bool(usage.get("estimated")))
            bus.publish("chunk", "", doc_id=doc_id, chunk_id=r["id"], context=text.strip())
        job.progress(len(rows), len(rows), "contexts written")


CONTEXT_PROMPT = """<document title="{title}">
{document}
</document>
Here is a chunk from the section "{section}" of this paper:
<chunk>
{chunk}
</chunk>
Write one or two sentences that situate this chunk within the whole paper (what part of the study it belongs to, which method, dataset or result it concerns), to improve search retrieval of the chunk. Answer only with those sentences."""


class _NullLock:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *a: Any) -> None:
        return None
