"""Text-layer extraction for born-digital PDFs.

Every page is checked first: if it has a real text layer, PyMuPDF4LLM turns
it into Markdown (headings, lists, tables) together with the bounding box of
each block, so a chunk can later be highlighted on the PDF. Pages without a
usable text layer are marked ``needs_ocr`` and go to the local OCR model.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Callable

import pymupdf

ProgressFn = Callable[[int, int, str], None]


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def inspect_pdf(path: str | Path) -> dict[str, Any]:
    """Page sizes, a title guess, and the PDF's own outline."""
    with pymupdf.open(path) as doc:
        sizes = [(p.rect.width, p.rect.height) for p in doc]
        meta_title = (doc.metadata or {}).get("title") or ""
        toc = doc.get_toc(simple=True)
        first_text = doc[0].get_text("text") if len(doc) else ""
    title = meta_title.strip()
    if not title or len(title) < 4 or title.lower().startswith(("microsoft word", "untitled")):
        lines = [ln.strip() for ln in first_text.splitlines() if len(ln.strip()) > 8]
        title = lines[0][:160] if lines else Path(path).stem
    return {"page_sizes": sizes, "title": title, "toc": toc}


def page_text_stats(path: str | Path) -> list[dict[str, Any]]:
    """Per page: characters in the text layer and image coverage."""
    out = []
    with pymupdf.open(path) as doc:
        for page in doc:
            text = page.get_text("text")
            chars = len(re.sub(r"\s+", "", text))
            area = page.rect.width * page.rect.height or 1
            img_area = 0.0
            for info in page.get_image_info():
                x0, y0, x1, y1 = info["bbox"]
                img_area += max(0.0, x1 - x0) * max(0.0, y1 - y0)
            out.append({"chars": chars, "image_cover": min(1.0, img_area / area)})
    return out


def classify_pages(path: str | Path, min_chars: int) -> list[str]:
    """``text`` when the page has a usable text layer, else ``needs_ocr``."""
    kinds = []
    for st in page_text_stats(path):
        kinds.append("text" if st["chars"] >= min_chars else "needs_ocr")
    return kinds


_CLS_MAP = {"section-header": "heading", "title": "heading", "page-header": "header", "page-footer": "footer"}


def extract_text_pages(path: str | Path, page_numbers: list[int], *, drop_headers_footers: bool = True,
                       progress: ProgressFn | None = None, batch: int = 4) -> dict[int, dict[str, Any]]:
    """Markdown + block boxes for the given 1-based pages."""
    import pymupdf4llm  # heavy import, keep it lazy

    result: dict[int, dict[str, Any]] = {}
    todo = sorted(page_numbers)
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        chunks = pymupdf4llm.to_markdown(
            str(path), pages=[p - 1 for p in part], page_chunks=True, use_ocr=False,
            header=not drop_headers_footers, footer=not drop_headers_footers, show_progress=False,
        )
        for ch in chunks:
            page_no = int(ch["metadata"]["page_number"])
            text = ch.get("text") or ""
            boxes = []
            for b in ch.get("page_boxes") or []:
                start, end = b.get("pos") or (0, 0)
                if end <= start:
                    continue
                boxes.append({
                    "cls": _CLS_MAP.get(b.get("class", "text"), b.get("class", "text")),
                    "bbox": [round(float(v), 2) for v in b["bbox"]],
                    "start": int(start), "end": int(end),
                })
            result[page_no] = {"markdown": text, "boxes": boxes}
        if progress:
            progress(min(i + batch, len(todo)), len(todo), f"text layer: pages {part[0]}-{part[-1]}")
    return result


def render_page_png(path: str | Path, page_no: int, dpi: int = 150) -> tuple[bytes, float]:
    """PNG bytes of a page, and the scale from image pixels to PDF points."""
    with pymupdf.open(path) as doc:
        page = doc[page_no - 1]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        return pix.tobytes("png"), 72.0 / dpi
