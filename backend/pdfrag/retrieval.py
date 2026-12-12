"""Retrieval building blocks: BM25, dense vectors, fusion, reranking.

Every function returns scores, not just an order, so the UI can show why a
chunk was picked at each stage.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any, Sequence

import httpx
import numpy as np

from .config import api_key_for, get_provider, load_settings
from .events import log
from .llama_runtime import runtime

STOP = set("""a an and are as at be been but by can could did do does for from had has have how i if in into is it its
may might more most no not of on or our should so such than that the their them then there these they this those to
was we were what when where which while who whom why will with would you your about also between both each other over
under up very via using used use based however""".split())
TOKEN_RE = re.compile(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*")


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOP and len(t) > 1]


class BM25:
    def __init__(self, docs: Sequence[str], k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.toks = [tokenize(d) for d in docs]
        self.tf = [Counter(t) for t in self.toks]
        self.len = np.array([len(t) for t in self.toks], dtype=np.float64)
        self.avg = float(self.len.mean()) if len(self.len) else 0.0
        df: Counter = Counter()
        for t in self.toks:
            df.update(set(t))
        n = len(docs)
        self.idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}

    def scores(self, query: str) -> np.ndarray:
        q = tokenize(query)
        out = np.zeros(len(self.toks))
        if not q or not self.avg:
            return out
        for i, tf in enumerate(self.tf):
            denom_base = self.k1 * (1 - self.b + self.b * self.len[i] / self.avg)
            s = 0.0
            for w in q:
                f = tf.get(w)
                if f:
                    s += self.idf[w] * f * (self.k1 + 1) / (f + denom_base)
            out[i] = s
        return out


def rrf(rankings: dict[str, list[int]], k: int = 60, weights: dict[str, float] | None = None) -> dict[int, float]:
    """Reciprocal rank fusion over several ranked id lists."""
    weights = weights or {}
    fused: dict[int, float] = {}
    for name, ids in rankings.items():
        w = weights.get(name, 1.0)
        for rank, cid in enumerate(ids):
            fused[cid] = fused.get(cid, 0.0) + w / (k + rank + 1)
    return fused


def normalize(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32)
    if v.ndim == 1:
        n = np.linalg.norm(v)
        return v / n if n else v
    n = np.linalg.norm(v, axis=1, keepdims=True)
    n[n == 0] = 1
    return v / n


# ------------------------------------------------------------- embeddings
class EmbeddingUnavailable(RuntimeError):
    pass


def embedding_model_name() -> str:
    cfg = load_settings()["embedding"]
    if cfg["mode"] == "local":
        return f"local:{cfg['model_id']}"
    if cfg["mode"] == "api":
        return f"api:{cfg['api_provider_id']}:{cfg['api_model']}"
    return ""


def embed_texts(texts: list[str], *, batch: int = 16, client: httpx.Client | None = None) -> np.ndarray:
    settings = load_settings()
    cfg = settings["embedding"]
    if cfg["mode"] == "off" or not texts:
        raise EmbeddingUnavailable("Embeddings are turned off in Settings.")
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(30, read=600))
    try:
        vecs: list[list[float]] = []
        if cfg["mode"] == "local":
            base = runtime().aux_server("embedding", cfg["model_id"])
            srv = runtime().servers["embedding"]
            srv.in_use += 1
            try:
                for i in range(0, len(texts), batch):
                    r = client.post(f"{base}/v1/embeddings", json={"input": texts[i:i + batch], "model": cfg["model_id"]})
                    r.raise_for_status()
                    data = sorted(r.json()["data"], key=lambda d: d["index"])
                    vecs += [d["embedding"] for d in data]
                    srv.touch()
            finally:
                srv.in_use -= 1
        else:
            prov = get_provider(settings, cfg["api_provider_id"])
            if not prov:
                raise EmbeddingUnavailable("Embedding provider not found.")
            key = api_key_for(prov["id"])
            if prov["kind"] == "gemini":
                model = cfg["api_model"] or "gemini-embedding-001"
                for i in range(0, len(texts), batch):
                    reqs = [{"model": f"models/{model}", "content": {"parts": [{"text": t}]}} for t in texts[i:i + batch]]
                    r = client.post(f"{prov['base_url']}/models/{model}:batchEmbedContents", json={"requests": reqs},
                                    headers={"x-goog-api-key": key})
                    r.raise_for_status()
                    vecs += [e["values"] for e in r.json()["embeddings"]]
            elif prov["kind"] == "openai":
                for i in range(0, len(texts), batch):
                    r = client.post(f"{prov['base_url']}/embeddings", json={"input": texts[i:i + batch], "model": cfg["api_model"]},
                                    headers={"Authorization": f"Bearer {key}"} if key else {})
                    r.raise_for_status()
                    data = sorted(r.json()["data"], key=lambda d: d["index"])
                    vecs += [d["embedding"] for d in data]
            else:
                raise EmbeddingUnavailable(f"{prov['name']} has no embeddings API here; pick an OpenAI-compatible or Gemini provider.")
        return normalize(np.array(vecs, dtype=np.float32))
    finally:
        if own:
            client.close()


def rerank(query: str, texts: list[str], *, client: httpx.Client | None = None) -> list[float] | None:
    """Relevance score per text, or None when reranking is off."""
    cfg = load_settings()["reranker"]
    if cfg["mode"] == "off" or not texts:
        return None
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(30, read=600))
    try:
        if cfg["mode"] == "local":
            base = runtime().aux_server("rerank", cfg["model_id"])
            url, headers, model = f"{base}/v1/rerank", {}, cfg["model_id"]
        else:
            url = cfg["api_base_url"].rstrip("/") + "/rerank"
            key = api_key_for("reranker")
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            model = cfg["api_model"]
        r = client.post(url, json={"query": query, "documents": texts, "top_n": len(texts), "model": model}, headers=headers)
        r.raise_for_status()
        out = [0.0] * len(texts)
        for item in r.json().get("results", []):
            out[item["index"]] = float(item.get("relevance_score", item.get("score", 0.0)))
        if cfg["mode"] == "local":
            runtime().servers["rerank"].touch()
        return out
    except Exception as e:  # noqa: BLE001
        log(f"reranker failed, keeping fused order: {e}", source="retrieval", level="warning")
        return None
    finally:
        if own:
            client.close()


def dense_scores(query_vec: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    if matrix.size == 0:
        return np.zeros(0)
    return matrix @ normalize(query_vec)


def top_ids(ids: list[int], scores: np.ndarray, n: int) -> list[int]:
    order = np.argsort(-scores, kind="stable")[:n]
    return [ids[i] for i in order if scores[i] > 0]


def describe(chunk: dict[str, Any]) -> str:
    sec = f" · {chunk['section']}" if chunk.get("section") else ""
    pages = chunk["page_start"] if chunk["page_start"] == chunk["page_end"] else f"{chunk['page_start']}-{chunk['page_end']}"
    return f"p.{pages}{sec}"
