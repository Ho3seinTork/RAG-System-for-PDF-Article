from pdfrag import chunking, extract


def test_classify_and_extract(paper):
    kinds = extract.classify_pages(paper, min_chars=80)
    assert kinds == ["text", "text", "needs_ocr"]
    res = extract.extract_text_pages(paper, [1, 2])
    assert set(res) == {1, 2}
    md = res[1]["markdown"]
    assert "Hybrid Retrieval" in md and "Abstract" in md
    assert res[1]["boxes"], "text-layer pages carry block boxes"
    for b in res[1]["boxes"]:
        assert len(b["bbox"]) == 4 and b["end"] > b["start"]
        assert md[b["start"]:b["end"]].strip()


def test_inspect_title(paper):
    info = extract.inspect_pdf(paper)
    assert len(info["page_sizes"]) == 3
    assert "Hybrid Retrieval" in info["title"]


def test_render_png(paper):
    png, scale = extract.render_page_png(paper, 1, dpi=72)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and abs(scale - 1.0) < 1e-6


def test_chunks_follow_sections(paper):
    res = extract.extract_text_pages(paper, [1, 2])
    pages = [{"page_no": n, "method": "text", "markdown": r["markdown"], "boxes": r["boxes"], "edited": 0} for n, r in res.items()]
    chunks = chunking.build_chunks(pages, target_words=40, max_words=80, overlap_units=0)
    assert chunks
    sections = [c["section"] for c in chunks]
    assert any("Methods" in s for s in sections) and any("Results" in s for s in sections)
    for c in chunks:
        assert c["boxes"] and all(b["page"] in (1, 2) for b in c["boxes"])
        assert c["words"] <= 80 + 10


def test_chunks_without_boxes_and_long_units():
    long_par = " ".join(f"Sentence number {i} talks about retrieval." for i in range(120))
    pages = [{"page_no": 1, "method": "ocr", "markdown": f"# Title\n\n## Intro\n\n{long_par}\n\n## Next\n\nShort text here.", "boxes": [], "edited": 0}]
    chunks = chunking.build_chunks(pages, target_words=100, max_words=150, overlap_units=0)
    assert all(c["words"] <= 160 for c in chunks)
    assert chunks[-1]["section"] == "Title > Next"
    assert chunks[0]["boxes"][0]["bbox"] is None


def test_edited_page_ignores_stale_boxes():
    pages = [{"page_no": 1, "method": "text", "markdown": "New text written by hand.", "edited": 1,
              "boxes": [{"cls": "text", "bbox": [0, 0, 1, 1], "start": 0, "end": 3}]}]
    chunks = chunking.build_chunks(pages)
    assert chunks[0]["text"] == "New text written by hand."


def test_overlap_repeats_last_unit():
    paras = "\n\n".join(f"Paragraph {i} " + "word " * 30 for i in range(6))
    pages = [{"page_no": 1, "method": "ocr", "markdown": paras, "boxes": [], "edited": 0}]
    chunks = chunking.build_chunks(pages, target_words=60, max_words=100, overlap_units=1)
    assert len(chunks) >= 2
    last_unit_first = chunks[0]["text"].split("\n\n")[-1]
    assert chunks[1]["text"].startswith(last_unit_first)


def test_outline():
    chunks = [{"id": 1, "section": "A", "page_start": 1, "page_end": 1, "words": 10},
              {"id": 2, "section": "A", "page_start": 2, "page_end": 2, "words": 5},
              {"id": 3, "section": "B", "page_start": 2, "page_end": 3, "words": 7}]
    out = chunking.outline(chunks)
    assert out[0] == {"section": "A", "chunk_ids": [1, 2], "page_start": 1, "page_end": 2, "words": 15}
    assert out[1]["section"] == "B"
