<p align="center"><img src="docs/icon.png" width="96" alt=""></p>

<h1 align="center">RAG System for PDF Article</h1>

<p align="center">A Windows desktop app for reading scientific papers: the PDF, its extracted text and a chat with any LLM, side by side.<br>
Text extraction and OCR run <b>on your own machine</b> (8 GB RAM is enough); questions go to whichever API you choose, through three retrieval (RAG) engines you can switch on and off and watch at work.</p>

<p align="center"><a href="README_fa.md">راهنمای فارسی</a></p>

![Three panes: PDF, extracted text, chat](docs/screenshots/05-chat-trace-citation.png)

## What it does

| | |
|---|---|
| **Three panes** | PDF on the left, extracted text in the middle (Markdown, LaTeX formulas, tables), chat on the right. Panes resize; the text follows the PDF as you scroll. |
| **Local extraction** | Born-digital pages are read straight from the PDF's text layer (PyMuPDF4LLM, with layout boxes). Scanned pages go to a local vision OCR model through llama.cpp. Every page shows how it was read, and any page can be re-OCR'd or edited by hand. |
| **Any LLM** | OpenAI, Anthropic Claude, Google Gemini, DeepSeek, Qwen (DashScope), OpenRouter, Groq, Mistral, xAI, Ollama, LM Studio, and any OpenAI-compatible URL you add. Keys are stored in the Windows Credential Manager. |
| **Three RAG engines + full paper** | Tick any combination; with several ticked, answers appear side by side for comparison. Every engine shows its retrieval trace: which chunks each stage found, with scores. |
| **Clickable citations** | Answers cite chunks as `[C12]`. Clicking a citation highlights the exact blocks in the PDF and in the text. |
| **Chunks you can see** | A Chunks tab lists every chunk with its section, pages, embedding and context status; a retrieval tester runs any query without calling an LLM; chunk boundaries can be shown over the text. |
| **Prompt library** | Summaries, translation, explain-simply, explain-formula, critique, methods table, glossary… with `{selection}`, `{page_text}`, `{title}`, `{language}` variables. Select text in the PDF or the text pane for a quick menu. |
| **Everything visible** | An Activity panel streams every job, step and llama.cpp log line, the OCR output token by token, and model download progress. |

## The local models

All local inference runs through **llama.cpp's `llama-server`** (bundled in the installer, CPU build). Models are **not** inside the installer: download them from *Settings › Local models*, with a progress bar and resume. The OCR model and the retrieval models are never held in RAM at the same time.

| Purpose | Model | Download | RAM in use | License |
|---|---|---|---|---|
| OCR (default) | [PaddleOCR-VL 1.5](https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.5-GGUF) | 1.8 GB | ~2.1 GB | Apache-2.0 |
| OCR (most detailed, slow) | [dots.ocr](https://huggingface.co/rednote-hilab/dots.ocr) Q8_0 | 3.2 GB | 4+ GB | MIT |
| OCR (alternative) | [GLM-OCR](https://huggingface.co/ggml-org/GLM-OCR-GGUF) Q8_0 | 1.4 GB | ~2.8 GB | MIT |
| Embeddings | [BGE-M3](https://huggingface.co/gpustack/bge-m3-GGUF) Q8_0 | 0.6 GB | ~1 GB | MIT |
| Reranker | [BGE reranker v2 M3](https://huggingface.co/gpustack/bge-reranker-v2-m3-GGUF) Q8_0 | 0.6 GB | ~1 GB | Apache-2.0 |

**Which OCR model.** Measured on GitHub's 4-core Windows runner, CPU only, with the bundled llama.cpp (the *OCR benchmark* workflow repeats this):

| Model | One page of a real paper (prose + formulas) | Words of the page recovered | Peak RAM |
|---|---|---|---|
| **PaddleOCR-VL 1.5**, 150 dpi | **1.5–3 min** | **97.3%** | **2.1 GB** |
| GLM-OCR, 150 dpi | 9.3 min | 96.6% | 2.8 GB |
| dots.ocr, 100 dpi | 9 min | 96.6%, plus 12 layout blocks | 3.6 GB |
| dots.ocr, 150 dpi | over 16 min | | over 4 GB |

PaddleOCR-VL 1.5 is the default: on an 8 GB machine it reads a page in minutes with almost every word right. dots.ocr is the most detailed (it returns the page layout, so blocks on OCR'd pages can be clicked to highlight on the PDF, with formulas as LaTeX and tables as HTML), but its vision encoder is very slow on a CPU and it needs more than half of 8 GB. Choose the model in *Settings › Local models*. Digital PDFs, which most papers are, need no OCR at all and are ready in seconds; OCR runs only on pages that have no text layer.

**If Hugging Face is slow or blocked:**
- Set another download address in *Settings › Local models* (for example `https://hf-mirror.com`); files are fetched as `<address>/<repo>/resolve/main/<file>`.
- Or download the files any way you like and press **"I have the file"** next to the model to point the app at them. Direct links:
  - `https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.5-GGUF/resolve/main/PaddleOCR-VL-1.5.gguf`
  - `https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.5-GGUF/resolve/main/PaddleOCR-VL-1.5-mmproj.gguf`
  - `https://huggingface.co/PaddlePaddle/PaddleOCR-VL-1.5-GGUF/resolve/main/chat_template.jinja`
  - `https://huggingface.co/ggml-org/dots.ocr-GGUF/resolve/main/dots.ocr-Q8_0.gguf` (optional)
  - `https://huggingface.co/ggml-org/dots.ocr-GGUF/resolve/main/mmproj-dots.ocr-Q8_0.gguf` (optional)
  - `https://huggingface.co/gpustack/bge-m3-GGUF/resolve/main/bge-m3-Q8_0.gguf`
  - `https://huggingface.co/gpustack/bge-reranker-v2-m3-GGUF/resolve/main/bge-reranker-v2-m3-Q8_0.gguf`
- Or choose *Custom model* in the OCR settings and give any GGUF + mmproj pair that llama.cpp supports.

Without any local model the app still works: digital PDFs are extracted, BM25 search works, and the *Full paper* and *Agentic* engines need only your chat API.

## The retrieval engines

| Engine | How it works | Best for |
|---|---|---|
| **Full paper** | The whole paper, chunk-labelled, goes into the prompt; falls back to Hybrid when it is too long. | One paper and a long-context model: usually the most accurate. |
| **Hybrid + reranker** | BM25 keyword search and dense BGE-M3 search run separately, are merged with reciprocal rank fusion, then a local cross-encoder reorders the candidates. Each stage can be turned off and weighted. | Precise questions: numbers, dataset names, definitions. |
| **Contextual + section** | An LLM writes one sentence placing each chunk within the paper ([contextual retrieval](https://www.anthropic.com/news/contextual-retrieval)); search runs over context + text, and hits are expanded to their whole section (parent-document retrieval). | Questions whose answer is spread over a section. |
| **Agentic** | The chat model drives retrieval itself with tools (search, read section, read page), step by step, then answers from the evidence it gathered. | Multi-step questions and comparisons across papers. |

Chunks are structure-aware: they never cross a section heading, aim for ~220 words, and keep the page and PDF box of every block they contain. A published benchmark of retrieval strategies ([Recall@5: hybrid + rerank 0.816 vs dense alone 0.587](https://arxiv.org/html/2604.01733v1)) is the reason hybrid + rerank is the default.

## Install (Windows 10/11, x64)

1. Download `PDFArticleRAG-Setup-<version>.exe` from the [latest release](../../releases/latest) and run it. Windows SmartScreen may warn because the installer is not code-signed: choose *More info › Run anyway*.
2. Open *Settings › API services*, paste a key for at least one service, press *Models ↻* to fetch its model list.
3. Open *Settings › Local models* and download **PaddleOCR-VL 1.5**, **BGE-M3** and the **reranker** (or point to files you already have).
4. Drop a PDF on the window.

Your library, settings and models live in `%APPDATA%\PDFArticleRAG` and survive updates and uninstall. The window uses Microsoft Edge WebView2, which Windows 10 and 11 already include.

The interface is in Persian (right to left) by default. *Settings › General* switches the main controls to English; the settings dialog itself is Persian only for now, so the labels above are: *API services* = سرویس‌های API, *Local models* = مدل‌های محلی و OCR, *I have the file* = فایل دارم, *Models ↻* = مدل‌ها ↻.

## Build the installer yourself

On Windows with Python 3.12+, Node.js 20+ and [Inno Setup 6](https://jrsoftware.org/isdl.php):

```bat
build_windows.bat
```

It creates a virtualenv, runs the tests, builds the UI, downloads the Windows CPU build of llama.cpp (pinned to `b12939`; pass `-LlamaTag latest` to `scripts\build_windows.ps1` for the newest), bundles everything with PyInstaller and writes `dist\PDFArticleRAG-Setup-<version>.exe`. The included GitHub Actions workflow does the same on `windows-latest` and attaches the installer to tagged releases.

Run from source instead: `cd frontend && npm ci && npm run build`, then `run_dev.bat` (or `PYTHONPATH=backend python -m pdfrag` elsewhere; `--no-window` serves it in your browser).

## Architecture

```
┌──────────── Windows window (pywebview → Edge WebView2) ─────────────┐
│  React UI: PDF.js viewer │ Markdown + KaTeX text │ chat + traces     │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ localhost HTTP + server-sent events
┌───────────────────────────────┴──────────────────────────────────────┐
│ Python backend (FastAPI)                                             │
│  extract.py  text layer → Markdown + block boxes (PyMuPDF4LLM)        │
│  ocr.py      page PNG → llama-server vision model → Markdown + boxes  │
│  chunking.py structure-aware chunks with page/box provenance          │
│  retrieval.py BM25 · dense vectors · RRF · reranker                   │
│  rag/        full · hybrid · contextual · agentic engines + traces    │
│  llm.py      OpenAI-compatible · Anthropic · Gemini streaming         │
│  jobs.py     background jobs, all progress on the event bus           │
│  SQLite (library, pages, chunks, vectors, chats, prompts, usage)      │
└───────────────┬────────────────────────────────┬──────────────────────┘
        llama-server (local)              cloud LLM APIs
     OCR · embeddings · reranker
```

## Tests

```bash
cd backend && python -m pytest -q          # 37 tests: extraction, OCR parsing, chunking, BM25/RRF,
                                           # every provider protocol, downloads, llama-server lifecycle,
                                           # and a full import → OCR → index → chat-with-all-engines run
cd frontend && npm test                    # markdown, citations, sanitising, block offsets
python scripts/e2e_server.py 8765 &        # then, in a real Chrome:
node frontend/e2e/ui.e2e.mjs paper.pdf shots/
```

`scripts/smoke_frozen.py` checks the packaged app itself. For every release, the Windows job in GitHub Actions builds the installer, runs the backend tests on Windows, then starts the packaged app: it opens the real window (WebView2), downloads the default OCR model, BGE-M3 and the reranker through the app, OCRs a scanned page and runs hybrid retrieval with real models. Its report is attached to each release as `smoke-report.md`.

The unit and end-to-end tests above replace llama.cpp and the cloud APIs with a small fake server (`backend/tests/fake_llama_server.py`) that speaks the same HTTP protocol, so the whole pipeline (process start-up, streaming OCR, embeddings, reranking, tool-using agent) runs for real without downloading models.

## License

AGPL-3.0-or-later, because the app links PyMuPDF (AGPL). Bundled and downloaded components keep their own licenses: llama.cpp (MIT), pdf.js (Apache-2.0), KaTeX (MIT), and the model licenses listed above.
