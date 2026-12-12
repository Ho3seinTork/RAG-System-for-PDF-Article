"""The retrieval engines.

* ``full``       Whole paper in the prompt (no retrieval). Best for one paper
                 when it fits the model's context.
* ``hybrid``     BM25 + dense vectors fused with RRF, then a cross-encoder
                 reranker. Every stage can be switched off.
* ``contextual`` Contextual retrieval: each chunk carries an LLM-written
                 sentence about where it sits in the paper; hits are expanded
                 to their whole section (parent-document retrieval).
* ``agentic``    The chat model drives retrieval itself with tools: search,
                 read a section, read a page, list the outline.

All engines return a :class:`Retrieval` with the chosen chunks and a trace
that the UI shows step by step.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

import numpy as np

from .. import chunking
from ..db import Database
from ..events import log
from ..llm import ChatRequest, complete
from ..retrieval import BM25, EmbeddingUnavailable, describe, embed_texts, embedding_model_name, rerank, rrf

ENGINES = {
    "full": "Full paper in context",
    "hybrid": "Hybrid search + reranker",
    "contextual": "Contextual retrieval + section expansion",
    "agentic": "Agentic retrieval (tool use)",
}

TraceFn = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class Retrieval:
    engine: str
    chunks: list[dict[str, Any]] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    usage: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""


def _brief(c: dict[str, Any], **scores: Any) -> dict[str, Any]:
    return {"chunk_id": c["id"], "doc_id": c["doc_id"], "where": describe(c), "preview": c["text"][:220], **scores}


async def _emit(trace_fn: TraceFn | None, r: Retrieval, step: dict[str, Any]) -> None:
    r.trace.append(step)
    if trace_fn:
        await trace_fn(step)


# ------------------------------------------------------------------ full
async def full_engine(db: Database, doc_ids: list[int], question: str, cfg: dict, trace: TraceFn | None) -> Retrieval:
    r = Retrieval("full")
    chunks = db.chunks(doc_ids)
    total = sum(len(c["text"]) for c in chunks)
    limit = cfg["full_context_max_chars"]
    if total > limit:
        await _emit(trace, r, {"stage": "full", "message": f"paper is {total:,} characters, over the {limit:,} limit: switching to hybrid"})
        h = await hybrid_engine(db, doc_ids, question, cfg, trace)
        h.engine = "full"
        h.trace = r.trace + h.trace
        return h
    r.chunks = chunks
    await _emit(trace, r, {"stage": "full", "message": f"all {len(chunks)} chunks ({total:,} characters) go to the model"})
    return r


# ---------------------------------------------------------------- hybrid
def _matrix(rows: list[dict[str, Any]], column: str) -> tuple[list[int], np.ndarray]:
    model = embedding_model_name()
    ids, vecs = [], []
    for c in rows:
        v = c.get(column)
        if v is not None and c.get("emb_model") == model:
            ids.append(c["id"])
            vecs.append(v)
    return ids, (np.vstack(vecs) if vecs else np.zeros((0, 0), dtype=np.float32))


async def _query_vec(question: str) -> np.ndarray:
    import asyncio
    return (await asyncio.to_thread(embed_texts, [question]))[0]


async def hybrid_engine(db: Database, doc_ids: list[int], question: str, cfg: dict, trace: TraceFn | None,
                        *, text_of: Callable[[dict], str] | None = None, vec_column: str = "embedding",
                        hcfg: dict | None = None, engine: str = "hybrid") -> Retrieval:
    import asyncio

    hcfg = hcfg or cfg["hybrid"]
    r = Retrieval(engine)
    rows = db.chunks(doc_ids, with_vectors=True)
    if not rows:
        r.note = "No chunks yet: extract the text first."
        await _emit(trace, r, {"stage": "error", "message": r.note})
        return r
    by_id = {c["id"]: c for c in rows}
    text_of = text_of or (lambda c: c["text"])
    rankings: dict[str, list[int]] = {}
    per_chunk: dict[int, dict[str, float]] = {}
    n_cand = hcfg.get("candidates", 40)

    if hcfg.get("bm25", True):
        bm = BM25([text_of(c) for c in rows])
        s = bm.scores(question)
        order = [i for i in np.argsort(-s, kind="stable")[:n_cand] if s[i] > 0]
        rankings["bm25"] = [rows[i]["id"] for i in order]
        for i in order:
            per_chunk.setdefault(rows[i]["id"], {})["bm25"] = round(float(s[i]), 3)
        await _emit(trace, r, {"stage": "bm25", "message": f"BM25 keyword search: {len(order)} hits",
                               "items": [_brief(rows[i], score=round(float(s[i]), 3)) for i in order[:12]]})

    if hcfg.get("dense", True):
        ids, mat = _matrix(rows, vec_column)
        if not ids:
            await _emit(trace, r, {"stage": "dense", "message": "dense search skipped: no embeddings for these chunks (Settings > Local models, then Re-embed)"})
        else:
            try:
                qv = await _query_vec(question)
                s = mat @ qv
                order = np.argsort(-s, kind="stable")[:n_cand]
                rankings["dense"] = [ids[i] for i in order]
                for i in order:
                    per_chunk.setdefault(ids[i], {})["dense"] = round(float(s[i]), 4)
                await _emit(trace, r, {"stage": "dense", "message": f"dense vector search over {len(ids)} chunks",
                                       "items": [_brief(by_id[ids[i]], score=round(float(s[i]), 4)) for i in order[:12]]})
            except (EmbeddingUnavailable, RuntimeError, OSError) as e:
                await _emit(trace, r, {"stage": "dense", "message": f"dense search skipped: {e}"})
            except Exception as e:  # noqa: BLE001 - network errors
                await _emit(trace, r, {"stage": "dense", "message": f"dense search failed: {e}"})

    if not rankings:
        r.note = "No retriever produced hits (no keyword overlap and no embeddings)."
        await _emit(trace, r, {"stage": "error", "message": r.note})
        return r

    fused = rrf(rankings, k=hcfg.get("rrf_k", 60), weights={"bm25": hcfg.get("bm25_weight", 1.0), "dense": hcfg.get("dense_weight", 1.0)})
    cand = sorted(fused, key=lambda cid: -fused[cid])[:n_cand]
    for cid in cand:
        per_chunk.setdefault(cid, {})["rrf"] = round(fused[cid], 5)
    await _emit(trace, r, {"stage": "fusion", "message": f"reciprocal rank fusion of {', '.join(rankings)}: {len(cand)} candidates",
                           "items": [_brief(by_id[c], score=round(fused[c], 5)) for c in cand[:12]]})

    final = cand
    if hcfg.get("rerank", True) and len(cand) <= 1:
        await _emit(trace, r, {"stage": "rerank", "message": "only one candidate: nothing to rerank"})
    elif hcfg.get("rerank", True):
        scores = await asyncio.to_thread(rerank, question, [text_of(by_id[c]) for c in cand])
        if scores is None:
            await _emit(trace, r, {"stage": "rerank", "message": "reranker off or unavailable: keeping fused order"})
        else:
            for c, s in zip(cand, scores):
                per_chunk[c]["rerank"] = round(s, 4)
            final = [c for _, c in sorted(zip(scores, cand), key=lambda t: -t[0])]
            await _emit(trace, r, {"stage": "rerank", "message": "cross-encoder reranking",
                                   "items": [_brief(by_id[c], score=per_chunk[c]["rerank"]) for c in final[:12]]})
    top = final[:hcfg.get("top_k", 8)]
    r.chunks = [dict(by_id[c], scores=per_chunk.get(c, {})) for c in top]
    for c in r.chunks:
        c.pop("embedding", None)
        c.pop("ctx_embedding", None)
    await _emit(trace, r, {"stage": "selected", "message": f"{len(top)} chunks go to the model",
                           "items": [_brief(c, **c["scores"]) for c in r.chunks]})
    return r


# ------------------------------------------------------------ contextual
async def contextual_engine(db: Database, doc_ids: list[int], question: str, cfg: dict, trace: TraceFn | None) -> Retrieval:
    ccfg = cfg["contextual"]
    rows = db.chunks(doc_ids)
    have_ctx = sum(1 for c in rows if c["context"])
    pre = Retrieval("contextual")
    if have_ctx == 0:
        await _emit(trace, pre, {"stage": "contextual", "message": "no chunk contexts yet (Chunks tab > Generate contexts); searching raw text"})
    else:
        await _emit(trace, pre, {"stage": "contextual", "message": f"{have_ctx}/{len(rows)} chunks carry an LLM-written context"})
    hcfg = {**cfg["hybrid"], "candidates": ccfg["candidates"], "top_k": ccfg["top_k"]}
    r = await hybrid_engine(db, doc_ids, question, cfg, trace, text_of=lambda c: f"{c['context']}\n{c['text']}" if c["context"] else c["text"],
                            vec_column="ctx_embedding" if have_ctx else "embedding", hcfg=hcfg, engine="contextual")
    r.trace = pre.trace + r.trace
    if not ccfg.get("expand_to_section", True) or not r.chunks:
        return r
    # parent-document expansion: bring in the rest of each hit's section, in reading order
    by_doc_sec: dict[tuple[int, str], list[dict]] = {}
    for c in rows:
        by_doc_sec.setdefault((c["doc_id"], c["section"]), []).append(c)
    chosen: dict[int, dict[str, Any]] = {}
    budget = ccfg.get("max_section_words", 1200)
    for hit in r.chunks:
        chosen.setdefault(hit["id"], hit)
        sec = by_doc_sec.get((hit["doc_id"], hit["section"]), [])
        words = sum(c["words"] for c in sec)
        if words <= budget:
            for c in sec:
                chosen.setdefault(c["id"], dict(c, scores={"expanded_from": hit["id"]}))
    expanded = sorted(chosen.values(), key=lambda c: (c["doc_id"], c["ord"]))
    added = len(expanded) - len(r.chunks)
    r.chunks = expanded
    await _emit(trace, r, {"stage": "expand", "message": f"section expansion added {added} neighbouring chunks (sections up to {budget} words)",
                           "items": [_brief(c, **c.get("scores", {})) for c in expanded]})
    return r


# --------------------------------------------------------------- agentic
AGENT_SYSTEM = """You are a research assistant who answers questions about scientific papers by looking things up.
You cannot see the papers directly. Use one tool per turn by replying with a single JSON object and nothing else:
{"thought": "<why>", "action": "search", "query": "<keywords or a question>"}
{"thought": "<why>", "action": "read_section", "section": "<exact section name from the outline>"}
{"thought": "<why>", "action": "read_page", "page": <page number>}
{"thought": "<why>", "action": "answer"}
Search returns chunks labelled [C<id>]. Read sections or pages when a hit looks relevant but incomplete.
Choose "answer" once you have enough evidence, or when more searching will not help. Use at most {max_steps} tools."""


def _parse_action(text: str) -> dict[str, Any]:
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return {"action": "answer", "thought": text.strip()[:300]}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {"action": "answer", "thought": "could not parse the tool call"}


async def agentic_engine(db: Database, doc_ids: list[int], question: str, cfg: dict, trace: TraceFn | None,
                         llm: Callable[[list[dict[str, Any]], str], Awaitable[tuple[str, dict]]]) -> Retrieval:
    acfg = cfg["agentic"]
    r = Retrieval("agentic")
    rows = db.chunks(doc_ids)
    if not rows:
        r.note = "No chunks yet: extract the text first."
        await _emit(trace, r, {"stage": "error", "message": r.note})
        return r
    by_id = {c["id"]: c for c in rows}
    outline = chunking.outline(rows)
    outline_txt = "\n".join(f"- {s['section']} (pages {s['page_start']}-{s['page_end']}, {s['words']} words)" for s in outline)
    docs = {d: db.document(d) for d in doc_ids}
    titles = "; ".join((docs[d] or {}).get("title", "") for d in doc_ids)
    system = AGENT_SYSTEM.replace("{max_steps}", str(acfg["max_steps"]))
    convo = [{"role": "user", "content": f"Papers: {titles}\nOutline:\n{outline_txt}\n\nQuestion: {question}"}]
    collected: dict[int, dict[str, Any]] = {}
    hcfg = {**cfg["hybrid"], "top_k": acfg["search_top_k"], "candidates": 30}

    for step in range(1, acfg["max_steps"] + 1):
        reply, usage = await llm(convo, system)
        r.usage.append(usage)
        act = _parse_action(reply)
        action = act.get("action", "answer")
        await _emit(trace, r, {"stage": "agent", "step": step, "message": f"step {step}: {action}", "thought": act.get("thought", ""),
                               "args": {k: v for k, v in act.items() if k not in ("thought", "action")}})
        if action == "answer":
            break
        if action == "search":
            sub = await hybrid_engine(db, doc_ids, str(act.get("query", question)), cfg, None, hcfg=hcfg, engine="agentic")
            found = sub.chunks
        elif action == "read_section":
            name = str(act.get("section", "")).strip().lower()
            found = [c for c in rows if c["section"].lower() == name] or [c for c in rows if name and name in c["section"].lower()]
            found = found[:12]
        elif action == "read_page":
            try:
                pg = int(act.get("page"))
            except (TypeError, ValueError):
                pg = -1
            found = [c for c in rows if c["page_start"] <= pg <= c["page_end"]]
        else:
            found = []
        for c in found:
            collected.setdefault(c["id"], dict(by_id.get(c["id"], c), scores={"agent_step": step}))
        obs = "\n\n".join(f"[C{c['id']}] ({describe(c)})\n{c['text']}" for c in found) or "Nothing found."
        await _emit(trace, r, {"stage": "observation", "step": step, "message": f"{len(found)} chunks returned",
                               "items": [_brief(c) for c in found]})
        convo += [{"role": "assistant", "content": reply}, {"role": "user", "content": f"Tool result:\n{obs[:24000]}"}]
    else:
        await _emit(trace, r, {"stage": "agent", "message": f"step limit ({acfg['max_steps']}) reached"})
    r.chunks = sorted(collected.values(), key=lambda c: (c["doc_id"], c["ord"]))[:40]
    await _emit(trace, r, {"stage": "selected", "message": f"{len(r.chunks)} chunks of evidence go to the final answer",
                           "items": [_brief(c) for c in r.chunks]})
    return r


async def run_engine(engine: str, db: Database, doc_ids: list[int], question: str, cfg: dict, trace: TraceFn | None,
                     llm: Callable[[list[dict[str, Any]], str], Awaitable[tuple[str, dict]]] | None = None) -> Retrieval:
    if engine == "full":
        return await full_engine(db, doc_ids, question, cfg, trace)
    if engine == "hybrid":
        return await hybrid_engine(db, doc_ids, question, cfg, trace)
    if engine == "contextual":
        return await contextual_engine(db, doc_ids, question, cfg, trace)
    if engine == "agentic":
        if llm is None:
            raise ValueError("agentic engine needs an llm callable")
        return await agentic_engine(db, doc_ids, question, cfg, trace, llm)
    raise ValueError(f"unknown engine {engine}")


# ---------------------------------------------------------------- answer
ANSWER_SYSTEM = """You are a careful research assistant helping someone read scientific papers.
Answer from the sources below. After each claim, cite the chunk it comes from as [C<id>], e.g. [C12] or [C3][C7].
If the sources do not contain the answer, say so plainly instead of guessing.
Reply in the language the user writes in (Persian if they write Persian); keep technical terms, formulas and citations as they are.
Use Markdown; write formulas in LaTeX with $...$ or $$...$$."""


def sources_block(chunks: list[dict[str, Any]], docs: dict[int, dict[str, Any]]) -> str:
    parts = []
    multi = len({c["doc_id"] for c in chunks}) > 1
    for c in chunks:
        paper = f"{docs.get(c['doc_id'], {}).get('title', '')} · " if multi else ""
        ctx = f"\nContext: {c['context']}" if c.get("context") else ""
        parts.append(f"[C{c['id']}] ({paper}{describe(c)}){ctx}\n{c['text']}")
    return "\n\n---\n\n".join(parts)


def answer_messages(question: str, retrieval: Retrieval, history: list[dict[str, Any]], docs: dict[int, dict[str, Any]],
                    selection: str = "") -> tuple[str, list[dict[str, Any]]]:
    titles = "; ".join(d.get("title", "") for d in docs.values())
    system = ANSWER_SYSTEM + f"\n\nPapers: {titles}\n\n<sources>\n{sources_block(retrieval.chunks, docs)}\n</sources>"
    msgs = [{"role": m["role"], "content": m["content"]} for m in history[-12:]]
    q = question
    if selection:
        q = f"Selected passage:\n\"\"\"\n{selection}\n\"\"\"\n\n{question}"
    msgs.append({"role": "user", "content": q})
    return system, msgs


def extract_citations(text: str) -> list[int]:
    seen: list[int] = []
    for m in re.finditer(r"\[C(\d+)\]", text):
        cid = int(m.group(1))
        if cid not in seen:
            seen.append(cid)
    return seen


def make_llm_callable(req_base: ChatRequest):
    async def call(messages: list[dict[str, Any]], system: str) -> tuple[str, dict]:
        req = ChatRequest(provider=req_base.provider, api_key=req_base.api_key, model=req_base.model, messages=messages,
                          system=system, temperature=req_base.temperature, max_tokens=1000)
        try:
            return await complete(req)
        except Exception as e:  # noqa: BLE001
            log(f"agent step failed: {e}", source="agentic", level="error")
            raise
    return call
