"""SQLite storage: documents, pages, chunks, conversations, prompts."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import numpy as np

from .config import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  filename TEXT NOT NULL,
  path TEXT NOT NULL,
  sha256 TEXT UNIQUE NOT NULL,
  page_count INTEGER NOT NULL,
  added_at REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'new',
  meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS pages (
  doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  page_no INTEGER NOT NULL,
  width REAL, height REAL,
  method TEXT NOT NULL DEFAULT 'pending',
  markdown TEXT NOT NULL DEFAULT '',
  edited INTEGER NOT NULL DEFAULT 0,
  char_count INTEGER NOT NULL DEFAULT 0,
  boxes_json TEXT NOT NULL DEFAULT '[]',
  ocr_raw TEXT NOT NULL DEFAULT '',
  updated_at REAL NOT NULL DEFAULT 0,
  PRIMARY KEY (doc_id, page_no)
);
CREATE TABLE IF NOT EXISTS chunks (
  id INTEGER PRIMARY KEY,
  doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  page_start INTEGER NOT NULL,
  page_end INTEGER NOT NULL,
  section TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  context TEXT NOT NULL DEFAULT '',
  boxes_json TEXT NOT NULL DEFAULT '[]',
  words INTEGER NOT NULL DEFAULT 0,
  embedding BLOB,
  ctx_embedding BLOB,
  emb_model TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS chunks_doc ON chunks(doc_id, ord);
CREATE TABLE IF NOT EXISTS conversations (
  id INTEGER PRIMARY KEY,
  doc_id INTEGER REFERENCES documents(id) ON DELETE CASCADE,
  title TEXT NOT NULL DEFAULT 'New chat',
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY,
  conv_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  meta_json TEXT NOT NULL DEFAULT '{}',
  created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS prompts (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  category TEXT NOT NULL DEFAULT 'general',
  template TEXT NOT NULL,
  builtin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS usage (
  id INTEGER PRIMARY KEY,
  ts REAL NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  purpose TEXT NOT NULL,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  estimated INTEGER NOT NULL DEFAULT 0
);
"""


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else data_dir() / "library.sqlite3"
        self._local = threading.local()
        self._write_lock = threading.RLock()
        with self.tx() as c:
            c.executescript(SCHEMA)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA journal_mode=WAL")
            self._local.conn = c
        return c

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            c = self.conn()
            try:
                yield c
                c.commit()
            except Exception:
                c.rollback()
                raise

    def q(self, sql: str, args: tuple | list = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple | list = ()) -> dict[str, Any] | None:
        r = self.conn().execute(sql, args).fetchone()
        return dict(r) if r else None

    # ------------------------------------------------------------ documents
    def add_document(self, title: str, filename: str, path: str, sha: str, pages: list[tuple[float, float]]) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO documents(title, filename, path, sha256, page_count, added_at) VALUES (?,?,?,?,?,?)",
                (title, filename, path, sha, len(pages), time.time()),
            )
            doc_id = int(cur.lastrowid)
            c.executemany(
                "INSERT INTO pages(doc_id, page_no, width, height) VALUES (?,?,?,?)",
                [(doc_id, i + 1, w, h) for i, (w, h) in enumerate(pages)],
            )
        return doc_id

    def documents(self) -> list[dict[str, Any]]:
        rows = self.q(
            """SELECT d.*, (SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id) AS chunk_count,
                      (SELECT COUNT(*) FROM pages p WHERE p.doc_id=d.id AND p.method!='pending') AS pages_done
               FROM documents d ORDER BY d.added_at DESC"""
        )
        for r in rows:
            r["meta"] = json.loads(r.pop("meta_json") or "{}")
        return rows

    def document(self, doc_id: int) -> dict[str, Any] | None:
        r = self.one("SELECT * FROM documents WHERE id=?", (doc_id,))
        if r:
            r["meta"] = json.loads(r.pop("meta_json") or "{}")
        return r

    def set_doc_status(self, doc_id: int, status: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE documents SET status=? WHERE id=?", (status, doc_id))

    def update_doc_meta(self, doc_id: int, **meta: Any) -> None:
        doc = self.document(doc_id)
        if not doc:
            return
        m = {**doc["meta"], **meta}
        with self.tx() as c:
            c.execute("UPDATE documents SET meta_json=? WHERE id=?", (json.dumps(m), doc_id))

    def rename_document(self, doc_id: int, title: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE documents SET title=? WHERE id=?", (title, doc_id))

    def delete_document(self, doc_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM documents WHERE id=?", (doc_id,))

    # ---------------------------------------------------------------- pages
    def pages(self, doc_id: int) -> list[dict[str, Any]]:
        rows = self.q("SELECT * FROM pages WHERE doc_id=? ORDER BY page_no", (doc_id,))
        for r in rows:
            r["boxes"] = json.loads(r.pop("boxes_json") or "[]")
        return rows

    def page(self, doc_id: int, page_no: int) -> dict[str, Any] | None:
        r = self.one("SELECT * FROM pages WHERE doc_id=? AND page_no=?", (doc_id, page_no))
        if r:
            r["boxes"] = json.loads(r.pop("boxes_json") or "[]")
        return r

    def save_page(self, doc_id: int, page_no: int, *, method: str, markdown: str, boxes: list | None = None,
                  ocr_raw: str = "", edited: bool = False) -> None:
        with self.tx() as c:
            c.execute(
                """UPDATE pages SET method=?, markdown=?, boxes_json=?, ocr_raw=?, edited=?, char_count=?, updated_at=?
                   WHERE doc_id=? AND page_no=?""",
                (method, markdown, json.dumps(boxes or []), ocr_raw, int(edited), len(markdown), time.time(), doc_id, page_no),
            )

    # --------------------------------------------------------------- chunks
    def replace_chunks(self, doc_id: int, chunks: list[dict[str, Any]]) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM chunks WHERE doc_id=?", (doc_id,))
            c.executemany(
                """INSERT INTO chunks(doc_id, ord, page_start, page_end, section, text, boxes_json, words)
                   VALUES (?,?,?,?,?,?,?,?)""",
                [
                    (doc_id, ch["ord"], ch["page_start"], ch["page_end"], ch["section"], ch["text"],
                     json.dumps(ch.get("boxes", [])), ch["words"])
                    for ch in chunks
                ],
            )

    def chunks(self, doc_ids: list[int], with_vectors: bool = False) -> list[dict[str, Any]]:
        if not doc_ids:
            return []
        marks = ",".join("?" * len(doc_ids))
        cols = "*" if with_vectors else "id, doc_id, ord, page_start, page_end, section, text, context, boxes_json, words, emb_model, (embedding IS NOT NULL) AS has_embedding, (ctx_embedding IS NOT NULL) AS has_ctx_embedding"
        rows = self.q(f"SELECT {cols} FROM chunks WHERE doc_id IN ({marks}) ORDER BY doc_id, ord", doc_ids)
        for r in rows:
            r["boxes"] = json.loads(r.pop("boxes_json") or "[]")
            if with_vectors:
                for k in ("embedding", "ctx_embedding"):
                    r[k] = np.frombuffer(r[k], dtype=np.float32) if r[k] is not None else None
        return rows

    def chunk(self, chunk_id: int) -> dict[str, Any] | None:
        r = self.one("SELECT id, doc_id, ord, page_start, page_end, section, text, context, boxes_json, words FROM chunks WHERE id=?", (chunk_id,))
        if r:
            r["boxes"] = json.loads(r.pop("boxes_json") or "[]")
        return r

    def set_embeddings(self, column: str, items: list[tuple[int, np.ndarray]], model: str) -> None:
        assert column in ("embedding", "ctx_embedding")
        with self.tx() as c:
            c.executemany(
                f"UPDATE chunks SET {column}=?, emb_model=? WHERE id=?",
                [(np.asarray(v, dtype=np.float32).tobytes(), model, cid) for cid, v in items],
            )

    def clear_embeddings(self, doc_id: int) -> None:
        with self.tx() as c:
            c.execute("UPDATE chunks SET embedding=NULL, ctx_embedding=NULL, emb_model='' WHERE doc_id=?", (doc_id,))

    def set_chunk_context(self, chunk_id: int, context: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE chunks SET context=?, ctx_embedding=NULL WHERE id=?", (context, chunk_id))

    # -------------------------------------------------------- conversations
    def new_conversation(self, doc_id: int | None, title: str = "New chat") -> int:
        with self.tx() as c:
            cur = c.execute("INSERT INTO conversations(doc_id, title, created_at) VALUES (?,?,?)", (doc_id, title, time.time()))
            return int(cur.lastrowid)

    def conversations(self, doc_id: int | None) -> list[dict[str, Any]]:
        if doc_id is None:
            return self.q("SELECT * FROM conversations WHERE doc_id IS NULL ORDER BY created_at DESC")
        return self.q("SELECT * FROM conversations WHERE doc_id=? ORDER BY created_at DESC", (doc_id,))

    def rename_conversation(self, conv_id: int, title: str) -> None:
        with self.tx() as c:
            c.execute("UPDATE conversations SET title=? WHERE id=?", (title, conv_id))

    def delete_conversation(self, conv_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM conversations WHERE id=?", (conv_id,))

    def add_message(self, conv_id: int, role: str, content: str, meta: dict | None = None) -> int:
        with self.tx() as c:
            cur = c.execute(
                "INSERT INTO messages(conv_id, role, content, meta_json, created_at) VALUES (?,?,?,?,?)",
                (conv_id, role, content, json.dumps(meta or {}), time.time()),
            )
            return int(cur.lastrowid)

    def messages(self, conv_id: int) -> list[dict[str, Any]]:
        rows = self.q("SELECT * FROM messages WHERE conv_id=? ORDER BY id", (conv_id,))
        for r in rows:
            r["meta"] = json.loads(r.pop("meta_json") or "{}")
        return rows

    # -------------------------------------------------------------- prompts
    def prompts(self) -> list[dict[str, Any]]:
        return self.q("SELECT * FROM prompts ORDER BY builtin DESC, category, name")

    def upsert_prompt(self, prompt_id: int | None, name: str, category: str, template: str) -> int:
        with self.tx() as c:
            if prompt_id:
                c.execute("UPDATE prompts SET name=?, category=?, template=? WHERE id=?", (name, category, template, prompt_id))
                return prompt_id
            cur = c.execute("INSERT INTO prompts(name, category, template) VALUES (?,?,?)", (name, category, template))
            return int(cur.lastrowid)

    def delete_prompt(self, prompt_id: int) -> None:
        with self.tx() as c:
            c.execute("DELETE FROM prompts WHERE id=?", (prompt_id,))

    def seed_prompts(self, items: list[dict[str, str]]) -> None:
        existing = {r["name"] for r in self.q("SELECT name FROM prompts WHERE builtin=1")}
        with self.tx() as c:
            for p in items:
                if p["name"] not in existing:
                    c.execute("INSERT INTO prompts(name, category, template, builtin) VALUES (?,?,?,1)",
                              (p["name"], p["category"], p["template"]))

    # ---------------------------------------------------------------- usage
    def add_usage(self, provider: str, model: str, purpose: str, inp: int, out: int, estimated: bool) -> None:
        with self.tx() as c:
            c.execute(
                "INSERT INTO usage(ts, provider, model, purpose, input_tokens, output_tokens, estimated) VALUES (?,?,?,?,?,?,?)",
                (time.time(), provider, model, purpose, inp, out, int(estimated)),
            )

    def usage_summary(self) -> list[dict[str, Any]]:
        return self.q(
            """SELECT provider, model, purpose, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
                      COUNT(*) AS calls, MAX(estimated) AS estimated
               FROM usage GROUP BY provider, model, purpose ORDER BY provider, model"""
        )
