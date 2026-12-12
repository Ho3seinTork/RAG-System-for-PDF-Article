import json

import numpy as np

from pdfrag import ocr, retrieval


def test_bm25_prefers_matching_doc():
    docs = ["dense embeddings capture paraphrase", "BM25 keyword search uses k1 and b", "unrelated cooking recipe"]
    s = retrieval.BM25(docs).scores("bm25 k1 parameter")
    assert int(np.argmax(s)) == 1
    assert s[2] == 0


def test_bm25_empty_query():
    assert retrieval.BM25(["a b c"]).scores("the of").sum() == 0


def test_rrf_and_weights():
    fused = retrieval.rrf({"a": [1, 2, 3], "b": [3, 1]}, k=60)
    assert max(fused, key=fused.get) == 1
    fused_w = retrieval.rrf({"a": [1, 2, 3], "b": [3, 1]}, k=60, weights={"a": 0.1, "b": 5})
    assert max(fused_w, key=fused_w.get) == 3


def test_normalize():
    v = retrieval.normalize(np.array([[3, 4], [0, 0]], dtype=np.float32))
    assert np.allclose(v[0], [0.6, 0.8]) and np.allclose(v[1], [0, 0])


def test_tokenize_keeps_technical_terms():
    assert "bge-m3" in retrieval.tokenize("BGE-M3 model, the k1=1.5")
    assert "the" not in retrieval.tokenize("the model")


LAYOUT = [
    {"bbox": [100, 50, 500, 90], "category": "Title", "text": "A Title"},
    {"bbox": [100, 100, 500, 200], "category": "Text", "text": "Body text."},
    {"bbox": [100, 210, 500, 260], "category": "Formula", "text": "$$a+b$$"},
    {"bbox": [100, 270, 500, 300], "category": "List-item", "text": "first item"},
    {"bbox": [100, 310, 500, 400], "category": "Table", "text": "<table><tr><td>1</td></tr></table>"},
    {"bbox": [100, 410, 500, 600], "category": "Picture"},
    {"bbox": [100, 900, 500, 950], "category": "Page-footer", "text": "12"},
]


def test_dots_layout_to_markdown():
    md, boxes = ocr.postprocess(json.dumps(LAYOUT), "dots_layout", scale=0.5)
    assert md.startswith("# A Title")
    assert "$$\na+b\n$$" in md and "- first item" in md and "<table>" in md and "*[Figure]*" in md
    assert "12" not in md.split("*[Figure]*")[1]
    assert boxes[0]["bbox"] == [50.0, 25.0, 250.0, 45.0]
    for b in boxes:
        assert md[b["start"]:b["end"]].strip()


def test_dots_layout_truncated_and_fenced():
    raw = "```json\n" + json.dumps(LAYOUT[:3])[:-1] + ', {"bbox": [1,2'
    md, boxes = ocr.postprocess(raw, "dots_layout", scale=1)
    assert "Body text." in md and len(boxes) >= 2


def test_plain_ocr_fallback():
    md, boxes = ocr.postprocess("```markdown\nHello page\n```", "markdown", 1)
    assert md == "Hello page\n" and boxes == []
    md, _ = ocr.postprocess("not json at all", "dots_layout", 1)
    assert md == "not json at all\n"
