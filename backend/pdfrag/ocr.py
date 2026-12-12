"""Page OCR with a local vision model served by llama.cpp.

The page is rendered to PNG, sent to ``/v1/chat/completions`` with the
model's own prompt, and the answer streams back token by token: the UI shows
it as it is written. dots.ocr answers with layout JSON (category, box,
text); that is turned into Markdown plus block boxes in PDF points, so OCR
pages get the same click-to-highlight as text-layer pages.
"""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any, Callable

import httpx

from .events import bus

StreamFn = Callable[[str], None]


def ocr_image(base_url: str, png: bytes, prompt: str, *, max_tokens: int = 8192, on_text: StreamFn | None = None,
              client: httpx.Client | None = None, timeout: float = 1800) -> str:
    b64 = base64.b64encode(png).decode()
    body = {
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            {"type": "text", "text": prompt},
        ]}],
        "temperature": 0, "max_tokens": max_tokens, "stream": True,
    }
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(30, read=timeout))
    parts: list[str] = []
    try:
        with client.stream("POST", f"{base_url}/v1/chat/completions", json=body) as r:
            if r.status_code != 200:
                r.read()
                raise RuntimeError(f"OCR server error {r.status_code}: {r.text[:300]}")
            for line in r.iter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    delta = json.loads(data)["choices"][0].get("delta", {}).get("content") or ""
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue
                if delta:
                    parts.append(delta)
                    if on_text:
                        on_text(delta)
    finally:
        if own:
            client.close()
    return "".join(parts)


# ------------------------------------------------------------ post-process
_FENCE = re.compile(r"^```(?:json|markdown|md)?\s*|\s*```$", re.MULTILINE)


def _parse_layout_json(raw: str) -> list[dict[str, Any]] | None:
    text = _FENCE.sub("", raw.strip()).strip()
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        # salvage: cut at the last complete element
        cut = text.rfind("},")
        if cut == -1:
            return None
        try:
            data = json.loads(text[:cut + 1] + "]")
        except json.JSONDecodeError:
            return None
    if isinstance(data, dict):
        for key in ("layout", "elements", "items", "blocks"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = [data]
    if not isinstance(data, list):
        return None
    return [d for d in data if isinstance(d, dict)]


def layout_to_markdown(elements: list[dict[str, Any]], scale: float) -> tuple[str, list[dict[str, Any]]]:
    """dots.ocr layout elements -> Markdown + boxes (PDF points)."""
    out: list[str] = []
    boxes: list[dict[str, Any]] = []
    pos = 0
    for el in elements:
        cat = str(el.get("category", "Text"))
        text = str(el.get("text") or "").strip()
        if cat in ("Page-header", "Page-footer"):
            continue
        if cat == "Picture":
            block, cls = "*[Figure]*", "picture"
        elif not text:
            continue
        elif cat == "Title":
            block, cls = "# " + text.lstrip("# "), "heading"
        elif cat == "Section-header":
            block, cls = "## " + text.lstrip("# "), "heading"
        elif cat == "Formula":
            inner = text.strip().strip("$").strip()
            block, cls = f"$$\n{inner}\n$$", "formula"
        elif cat == "Table":
            block, cls = text, "table"
        elif cat == "List-item":
            block = text if re.match(r"^([-*•]|\d+[.)])\s", text) else "- " + text
            cls = "list"
        elif cat in ("Caption", "Footnote"):
            block, cls = text, cat.lower()
        else:
            block, cls = text, "text"
        start = pos
        out.append(block)
        pos += len(block)
        bb = el.get("bbox")
        if isinstance(bb, (list, tuple)) and len(bb) == 4:
            boxes.append({"cls": cls, "bbox": [round(float(v) * scale, 2) for v in bb], "start": start, "end": pos})
        out.append("\n\n")
        pos += 2
    return "".join(out).rstrip() + "\n", boxes


def postprocess(raw: str, fmt: str, scale: float) -> tuple[str, list[dict[str, Any]]]:
    if fmt == "dots_layout":
        elements = _parse_layout_json(raw)
        if elements:
            return layout_to_markdown(elements, scale)
    text = _FENCE.sub("", raw.strip()).strip()
    return text + "\n", []


def ocr_page(base_url: str, png: bytes, scale: float, prompt: str, fmt: str, *, doc_id: int, page_no: int,
             max_tokens: int = 8192, client: httpx.Client | None = None) -> dict[str, Any]:
    t0 = time.time()
    buf: list[str] = []
    last = [0.0]

    def on_text(delta: str) -> None:
        buf.append(delta)
        if time.time() - last[0] > 0.3:
            last[0] = time.time()
            bus.publish("ocr_stream", "", doc_id=doc_id, page=page_no, text="".join(buf))

    raw = ocr_image(base_url, png, prompt, max_tokens=max_tokens, on_text=on_text, client=client)
    bus.publish("ocr_stream", "", doc_id=doc_id, page=page_no, text=raw, done=True)
    markdown, boxes = postprocess(raw, fmt, scale)
    return {"markdown": markdown, "boxes": boxes, "raw": raw, "seconds": round(time.time() - t0, 1)}
