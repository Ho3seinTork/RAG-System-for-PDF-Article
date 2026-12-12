"""Structure-aware chunking.

Pages are cut into *units* (one layout block each: paragraph, heading, table,
formula...). Units are grouped into chunks that never cross a section
heading, aim for ``target_words`` and stop at ``max_words``. Each chunk keeps
the page, character range and PDF box of every unit inside it, so the UI can
highlight the exact source of a citation.
"""
from __future__ import annotations

import re
from typing import Any

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\[])")


def words(text: str) -> int:
    return len(text.split())


def page_units(page_no: int, markdown: str, boxes: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    units: list[dict[str, Any]] = []
    if boxes:
        for b in sorted(boxes, key=lambda b: b["start"]):
            if b.get("cls") in ("header", "footer"):
                continue
            raw = markdown[b["start"]:b["end"]]
            text = raw.strip()
            if not text:
                continue
            # start/end stay the box's own offsets: the UI keys its blocks by them
            units.append({"page": page_no, "text": text, "bbox": b.get("bbox"), "cls": b.get("cls", "text"),
                          "start": b["start"], "end": b["end"]})
    else:
        for m in re.finditer(r"\S[\s\S]*?(?=\n\s*\n|\Z)", markdown):
            text = m.group(0).strip()
            if text:
                units.append({"page": page_no, "text": text, "bbox": None, "cls": "text",
                              "start": m.start(), "end": m.start() + len(text)})
    for u in units:
        hm = HEADING_RE.match(u["text"])
        if hm and "\n" not in u["text"].strip():
            u["heading"] = (len(hm.group(1)), hm.group(2).strip().strip("*").strip())
        elif u["cls"] == "heading" and words(u["text"]) <= 20:
            u["heading"] = (2, u["text"].strip("#* ").strip())
    return units


def _split_long(unit: dict[str, Any], max_words: int) -> list[dict[str, Any]]:
    if words(unit["text"]) <= max_words or unit.get("cls") in ("table", "formula"):
        return [unit]
    pieces, cur = [], []
    for sent in SENT_RE.split(unit["text"]):
        if cur and words(" ".join(cur + [sent])) > max_words:
            pieces.append(" ".join(cur))
            cur = []
        cur.append(sent)
    if cur:
        pieces.append(" ".join(cur))
    return [dict(unit, text=p) for p in pieces]


def build_chunks(pages: list[dict[str, Any]], target_words: int = 220, max_words: int = 380,
                 overlap_units: int = 1) -> list[dict[str, Any]]:
    """``pages``: dicts with page_no, markdown, boxes (as stored in the DB)."""
    units: list[dict[str, Any]] = []
    for p in pages:
        if p.get("method") in (None, "pending", "failed") and not p.get("markdown"):
            continue
        boxes = None if p.get("edited") else p.get("boxes")
        for u in page_units(p["page_no"], p.get("markdown") or "", boxes):
            units.extend(_split_long(u, max_words))

    chunks: list[dict[str, Any]] = []
    path: list[tuple[int, str]] = []  # heading stack
    cur: list[dict[str, Any]] = []
    cur_section = ""

    def section_name() -> str:
        return " > ".join(t for _, t in path)

    def flush(keep_overlap: bool) -> None:
        nonlocal cur
        body = [u for u in cur if not u.get("heading")]
        if not body:
            return
        chunks.append(_make_chunk(len(chunks), cur, cur_section))
        cur = body[-overlap_units:] if keep_overlap and overlap_units else []

    for u in units:
        if u.get("heading"):
            level, title = u["heading"]
            flush(keep_overlap=False)
            path[:] = [h for h in path if h[0] < level] + [(level, title)]
            cur_section = section_name()
            cur = [u]
            continue
        n = words(u["text"])
        cur_words = sum(words(x["text"]) for x in cur)
        if cur and cur_words + n > max_words or (cur_words >= target_words and cur):
            flush(keep_overlap=True)
        cur.append(u)
    flush(keep_overlap=False)
    return chunks


def _make_chunk(ord_: int, units: list[dict[str, Any]], section: str) -> dict[str, Any]:
    text = "\n\n".join(u["text"] for u in units)
    return {
        "ord": ord_,
        "page_start": min(u["page"] for u in units),
        "page_end": max(u["page"] for u in units),
        "section": section,
        "text": text,
        "words": words(text),
        "boxes": [{"page": u["page"], "bbox": u["bbox"], "start": u["start"], "end": u["end"]} for u in units],
    }


def outline(chunks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sections in reading order, with their chunk ids and pages."""
    secs: dict[str, dict[str, Any]] = {}
    for c in chunks:
        name = c["section"] or "(front matter)"
        s = secs.setdefault(name, {"section": name, "chunk_ids": [], "page_start": c["page_start"], "page_end": c["page_end"], "words": 0})
        s["chunk_ids"].append(c["id"])
        s["page_end"] = max(s["page_end"], c["page_end"])
        s["words"] += c["words"]
    return list(secs.values())
