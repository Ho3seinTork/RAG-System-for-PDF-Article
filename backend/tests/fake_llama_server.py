#!/usr/bin/env python3
"""A stand-in for llama.cpp's ``llama-server`` used by the tests.

It accepts the same command line, and answers /health, /v1/chat/completions
(streaming), /v1/embeddings and /v1/rerank with deterministic fake outputs,
so the app's process management, OCR and retrieval paths run for real.
It also serves an OpenAI-compatible chat API for the fake cloud provider.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = 64
ARGS = sys.argv[1:]


def arg(name: str, default: str = "") -> str:
    return ARGS[ARGS.index(name) + 1] if name in ARGS else default


def vec(text: str) -> list[float]:
    v = [0.0] * DIM
    for tok in re.findall(r"[a-z0-9]+", text.lower()):
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        v[h % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


LAYOUT = [
    {"bbox": [100, 80, 900, 130], "category": "Section-header", "text": "Scanned Appendix"},
    {"bbox": [100, 150, 1100, 400], "category": "Text", "text": "The scanned page reports a calibration error of 3.2 percent on the held-out set."},
    {"bbox": [100, 420, 900, 480], "category": "Formula", "text": "E = mc^2"},
    {"bbox": [100, 1500, 900, 1540], "category": "Page-footer", "text": "17"},
]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):  # silence
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            return self._json({"status": "ok"})
        if self.path.endswith("/models"):
            return self._json({"data": [{"id": "fake-model"}, {"id": "fake-model-2"}]})
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path.endswith("/embeddings"):
            inputs = body["input"] if isinstance(body["input"], list) else [body["input"]]
            return self._json({"data": [{"index": i, "embedding": vec(t)} for i, t in enumerate(inputs)]})
        if self.path.endswith("/rerank"):
            q = set(re.findall(r"[a-z0-9]+", body["query"].lower()))
            res = []
            for i, d in enumerate(body["documents"]):
                toks = set(re.findall(r"[a-z0-9]+", d.lower()))
                res.append({"index": i, "relevance_score": len(q & toks) / (len(q) or 1)})
            return self._json({"results": sorted(res, key=lambda r: -r["relevance_score"])})
        if self.path.endswith("/chat/completions"):
            return self._chat(body)
        self._json({"error": "not found"}, 404)

    def _chat(self, body):
        msgs = body.get("messages", [])
        last = msgs[-1]["content"] if msgs else ""
        has_image = isinstance(last, list) and any(p.get("type") == "image_url" for p in last)
        system = next((m["content"] for m in msgs if m["role"] == "system"), "")
        if has_image:
            text_prompt = next(p["text"] for p in last if p.get("type") == "text")
            if "CRASH" in text_prompt:  # behave like a llama-server that dies while reading the image
                os._exit(3)
            reply = json.dumps(LAYOUT) if "layout" in text_prompt else "# Scanned Appendix\n\nPlain OCR text."
        elif "one tool per turn" in system:
            tool_turns = sum(1 for m in msgs if m["role"] == "assistant")
            if tool_turns == 0:
                reply = '{"thought": "look for the metric", "action": "search", "query": "calibration error held-out"}'
            elif tool_turns == 1:
                reply = '{"thought": "read methods", "action": "read_section", "section": "Methods"}'
            else:
                reply = '{"thought": "enough", "action": "answer"}'
        elif "situate this chunk" in (last if isinstance(last, str) else ""):
            reply = "This chunk is part of the evaluation of the retrieval study."
        else:
            ids = re.findall(r"\[C(\d+)\]", system.split("<sources>")[-1])
            cite = "".join(f"[C{i}]" for i in ids[:2])
            reply = f"Answer based on the sources {cite}. Hybrid search works well."
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for i in range(0, len(reply), 7):
            chunk = {"choices": [{"delta": {"content": reply[i:i + 7]}}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        if body.get("stream_options"):
            self.wfile.write(f"data: {json.dumps({'choices': [], 'usage': {'prompt_tokens': 11, 'completion_tokens': 7}})}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


if __name__ == "__main__":
    port = int(arg("--port", "8089"))
    print(f"fake llama-server model={arg('-m')} port={port}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
