"""Local models through llama.cpp.

One runtime (``llama-server``) serves all three local jobs: the OCR vision
model, the embedding model and the reranker. Models are GGUF files that the
app downloads into its own folder with visible progress, or that the user
points to by hand. Each server runs only while it is needed, so an 8 GB
machine is not holding the OCR model and the embedding model at once.
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .config import app_dir, load_settings, models_dir
from .events import bus, log


@dataclass
class ModelFile:
    repo: str
    filename: str
    size_mb: int
    role: str = "model"  # model | mmproj | template


@dataclass
class ModelSpec:
    id: str
    name: str
    purpose: str  # ocr | embedding | rerank
    files: list[ModelFile]
    ram_gb: float
    license: str
    notes: str
    ocr_prompt: str = ""
    ocr_format: str = "markdown"  # markdown | dots_layout
    server_args: list[str] = field(default_factory=list)
    default: bool = False

    @property
    def size_mb(self) -> int:
        return sum(f.size_mb for f in self.files)


DOTS_LAYOUT_PROMPT = (
    "Please output the layout information from the PDF image, including each layout element's bbox, "
    "its category, and the corresponding text content within the bbox.\n\n"
    "1. Bbox format: [x1, y1, x2, y2]\n\n"
    "2. Layout Categories: The possible categories are ['Caption', 'Footnote', 'Formula', 'List-item', "
    "'Page-footer', 'Page-header', 'Picture', 'Section-header', 'Table', 'Text', 'Title'].\n\n"
    "3. Text Extraction & Formatting Rules:\n"
    "    - Picture: For the 'Picture' category, the text field should be omitted.\n"
    "    - Formula: Format its text as LaTeX.\n"
    "    - Table: Format its text as HTML.\n"
    "    - All Others (Text, Title, etc.): Format their text as Markdown.\n\n"
    "4. Constraints:\n"
    "    - The output text must be the original text from the image, with no translation.\n"
    "    - All layout elements must be sorted according to human reading order.\n\n"
    "5. Final Output: The entire output must be a single JSON object.\n"
)

REGISTRY: list[ModelSpec] = [
    ModelSpec(
        id="dots-ocr-q8", name="dots.ocr (Q8_0)", purpose="ocr",
        files=[ModelFile("ggml-org/dots.ocr-GGUF", "dots.ocr-Q8_0.gguf", 1890),
               ModelFile("ggml-org/dots.ocr-GGUF", "mmproj-dots.ocr-Q8_0.gguf", 1340, "mmproj")],
        ram_gb=4.5, license="MIT",
        notes="Most detailed: page layout with clickable blocks, formulas as LaTeX, tables as HTML. Very slow on a CPU (about 16 min per page on 4 cores) and needs 4+ GB of RAM.",
        ocr_prompt=DOTS_LAYOUT_PROMPT, ocr_format="dots_layout",
    ),
    ModelSpec(
        id="paddleocr-vl-1.5", name="PaddleOCR-VL 1.5", purpose="ocr", default=True,
        files=[ModelFile("PaddlePaddle/PaddleOCR-VL-1.5-GGUF", "PaddleOCR-VL-1.5.gguf", 936),
               ModelFile("PaddlePaddle/PaddleOCR-VL-1.5-GGUF", "PaddleOCR-VL-1.5-mmproj.gguf", 882, "mmproj"),
               ModelFile("PaddlePaddle/PaddleOCR-VL-1.5-GGUF", "chat_template.jinja", 2, "template")],
        ram_gb=2.2, license="Apache-2.0",
        notes="Recommended: about 1.5-3 min per page on a 4-core CPU with ~97% of a paper page's words, ~2 GB of RAM. Plain text, no block boxes.",
        ocr_prompt="OCR:",
    ),
    ModelSpec(
        id="glm-ocr-q8", name="GLM-OCR (Q8_0)", purpose="ocr",
        files=[ModelFile("ggml-org/GLM-OCR-GGUF", "GLM-OCR-Q8_0.gguf", 950),
               ModelFile("ggml-org/GLM-OCR-GGUF", "mmproj-GLM-OCR-Q8_0.gguf", 484, "mmproj")],
        ram_gb=2.8, license="MIT",
        notes="Small alternative to PaddleOCR-VL.",
        ocr_prompt="Text Recognition:",
    ),
    ModelSpec(
        id="bge-m3-q8", name="BGE-M3 embeddings (Q8_0)", purpose="embedding", default=True,
        files=[ModelFile("gpustack/bge-m3-GGUF", "bge-m3-Q8_0.gguf", 635)],
        ram_gb=1.0, license="MIT", notes="Dense embeddings for the hybrid and contextual engines, 8k-token input.",
        server_args=["--embedding", "--pooling", "cls", "-ub", "8192", "-b", "8192"],
    ),
    ModelSpec(
        id="bge-reranker-v2-m3-q8", name="BGE reranker v2 M3 (Q8_0)", purpose="rerank", default=True,
        files=[ModelFile("gpustack/bge-reranker-v2-m3-GGUF", "bge-reranker-v2-m3-Q8_0.gguf", 636)],
        ram_gb=1.0, license="Apache-2.0", notes="Cross-encoder that re-orders retrieved chunks by true relevance.",
        server_args=["--reranking", "-ub", "8192", "-b", "8192"],
    ),
]


def spec(model_id: str) -> ModelSpec | None:
    return next((m for m in REGISTRY if m.id == model_id), None)


def file_path(f: ModelFile) -> Path:
    return models_dir() / f.repo.replace("/", "__") / f.filename


def is_downloaded(m: ModelSpec) -> bool:
    return all(file_path(f).exists() for f in m.files)


def model_status() -> list[dict[str, Any]]:
    out = []
    for m in REGISTRY:
        out.append({
            "id": m.id, "name": m.name, "purpose": m.purpose, "size_mb": m.size_mb, "ram_gb": m.ram_gb,
            "license": m.license, "notes": m.notes, "default": m.default, "downloaded": is_downloaded(m),
            "files": [{"repo": f.repo, "filename": f.filename, "size_mb": f.size_mb, "exists": file_path(f).exists()} for f in m.files],
            "downloading": m.id in downloads.active,
        })
    return out


# ------------------------------------------------------------- downloads
class Downloads:
    def __init__(self) -> None:
        self.active: dict[str, threading.Event] = {}
        self._lock = threading.Lock()

    def start(self, model_id: str) -> bool:
        m = spec(model_id)
        if not m:
            raise KeyError(model_id)
        with self._lock:
            if model_id in self.active:
                return False
            cancel = threading.Event()
            self.active[model_id] = cancel
        threading.Thread(target=self._run, args=(m, cancel), daemon=True).start()
        return True

    def cancel(self, model_id: str) -> None:
        ev = self.active.get(model_id)
        if ev:
            ev.set()

    def _run(self, m: ModelSpec, cancel: threading.Event) -> None:
        endpoint = load_settings()["runtime"]["hf_endpoint"].rstrip("/")
        try:
            total = sum(f.size_mb for f in m.files) * 1024 * 1024
            done_before = 0
            for f in m.files:
                dest = file_path(f)
                if dest.exists():
                    done_before += dest.stat().st_size
                    continue
                url = f"{endpoint}/{f.repo}/resolve/main/{f.filename}?download=true"
                bus.publish("download", f"downloading {f.filename}", model_id=m.id, file=f.filename, url=url)
                download_file(url, dest, cancel, lambda got, size, fn=f.filename: bus.publish(
                    "download", "", model_id=m.id, file=fn, received=done_before + got,
                    total=max(total, done_before + (size or 0)), file_received=got, file_total=size))
                done_before += dest.stat().st_size
            bus.publish("download", f"{m.name} ready", model_id=m.id, done=True)
        except DownloadCancelled:
            bus.publish("download", f"{m.name}: cancelled", model_id=m.id, cancelled=True)
        except Exception as e:  # noqa: BLE001 - report every failure to the UI
            bus.publish("download", f"{m.name}: {e}", model_id=m.id, error=str(e))
        finally:
            with self._lock:
                self.active.pop(m.id, None)


class DownloadCancelled(Exception):
    pass


def download_file(url: str, dest: Path, cancel: threading.Event | None = None, progress=None,
                  client: httpx.Client | None = None) -> None:
    """Resumable download to ``dest`` (through ``dest.part``)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    have = part.stat().st_size if part.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    own = client is None
    client = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(30, read=120))
    try:
        with client.stream("GET", url, headers=headers) as r:
            if r.status_code == 416:  # already complete
                part.replace(dest)
                return
            if r.status_code not in (200, 206):
                raise RuntimeError(f"HTTP {r.status_code} for {url}")
            if r.status_code == 200:
                have = 0
            size = int(r.headers.get("content-length", 0)) + have or None
            last = 0.0
            with open(part, "ab" if have else "wb") as fh:
                got = have
                for block in r.iter_bytes(1 << 20):
                    if cancel is not None and cancel.is_set():
                        raise DownloadCancelled()
                    fh.write(block)
                    got += len(block)
                    if progress and time.monotonic() - last > 0.25:
                        last = time.monotonic()
                        progress(got, size)
            if progress:
                progress(got, size)
        part.replace(dest)
    finally:
        if own:
            client.close()


downloads = Downloads()


def import_files(model_id: str, paths: dict[str, str]) -> list[str]:
    """Use GGUF files the user already has (downloaded elsewhere, from a USB stick...).

    ``paths`` maps a registry file name to a local path. Files are copied into
    the app's model folder; returns the names that were imported."""
    m = spec(model_id)
    if not m:
        raise KeyError(model_id)
    done = []
    for f in m.files:
        src = paths.get(f.filename, "").strip().strip('"')
        if not src:
            continue
        sp = Path(src)
        if not sp.is_file():
            raise FileNotFoundError(src)
        dest = file_path(f)
        dest.parent.mkdir(parents=True, exist_ok=True)
        bus.publish("download", f"copying {sp.name}", model_id=m.id, file=f.filename)
        shutil.copyfile(sp, dest)
        done.append(f.filename)
    bus.publish("download", f"{m.name}: {len(done)} file(s) imported", model_id=m.id, done=is_downloaded(m))
    return done


# ------------------------------------------------------------ llama-server
def find_llama_server() -> str | None:
    override = load_settings()["runtime"].get("llama_server_path")
    exe = "llama-server.exe" if sys.platform == "win32" else "llama-server"
    candidates = [override] if override else []
    candidates += [str(app_dir() / "llama" / exe), str(app_dir() / exe)]
    for c in candidates:
        if c and Path(c).is_file():
            return c
    return shutil.which("llama-server")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LlamaServer:
    """One llama-server process for one purpose."""

    def __init__(self, purpose: str) -> None:
        self.purpose = purpose
        self.proc: subprocess.Popen | None = None
        self.port: int | None = None
        self.model_key: str | None = None
        self.last_used = 0.0
        self.in_use = 0  # requests in flight; a busy server is never stopped to make room
        self._lock = threading.RLock()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def ensure(self, model_key: str, args: list[str], startup_timeout: float = 300) -> str:
        """Start (or reuse) a server for these args; returns its base URL."""
        with self._lock:
            self.last_used = time.time()
            if self.running() and self.model_key == model_key:
                return self.base_url
            self.stop()
            binary = find_llama_server()
            if not binary:
                raise RuntimeError("llama-server was not found. Set its path in Settings > Local models.")
            self.port = free_port()
            cmd = [binary, "--host", "127.0.0.1", "--port", str(self.port), *args]
            log(" ".join(cmd), source=f"llama:{self.purpose}")
            flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0  # type: ignore[attr-defined]
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                         encoding="utf-8", errors="replace", creationflags=flags)
            self.model_key = model_key
            threading.Thread(target=self._pump_logs, args=(self.proc,), daemon=True).start()
            self._wait_healthy(startup_timeout)
            bus.publish("runtime", f"{self.purpose} server ready", purpose=self.purpose, running=True, port=self.port)
            return self.base_url

    def _pump_logs(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                log(line, source=f"llama:{self.purpose}", level="debug")

    def _wait_healthy(self, timeout: float) -> None:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc is None or self.proc.poll() is not None:
                raise RuntimeError(f"llama-server ({self.purpose}) exited during start-up; see the Activity log.")
            try:
                r = httpx.get(f"{self.base_url}/health", timeout=2)
                if r.status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        self.stop()
        raise RuntimeError(f"llama-server ({self.purpose}) did not become ready in {timeout:.0f} s")

    def touch(self) -> None:
        self.last_used = time.time()

    def stop(self) -> None:
        with self._lock:
            if self.proc is not None:
                if self.proc.poll() is None:
                    if sys.platform == "win32":
                        # kill the whole tree: a wrapper (.bat) would otherwise leave its child running
                        subprocess.run(["taskkill", "/T", "/F", "/PID", str(self.proc.pid)], capture_output=True,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    else:
                        self.proc.terminate()
                    try:
                        self.proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
                bus.publish("runtime", f"{self.purpose} server stopped", purpose=self.purpose, running=False)
            self.proc = None
            self.model_key = None


class Runtime:
    def __init__(self) -> None:
        self.servers = {p: LlamaServer(p) for p in ("ocr", "embedding", "rerank")}
        self._stop = threading.Event()
        threading.Thread(target=self._reaper, daemon=True).start()

    def _reaper(self) -> None:
        while not self._stop.wait(15):
            idle = load_settings()["ocr"].get("idle_unload_seconds", 300)
            for s in self.servers.values():
                if s.running() and not s.in_use and idle and time.time() - s.last_used > idle:
                    log(f"unloading idle {s.purpose} model", source="runtime")
                    s.stop()

    def status(self) -> dict[str, Any]:
        return {
            "llama_server": find_llama_server(),
            "servers": {p: {"running": s.running(), "port": s.port, "model": s.model_key} for p, s in self.servers.items()},
        }

    def ocr_server(self) -> tuple[str, ModelSpec | None, str]:
        """Base URL, the spec (None for a custom model) and the prompt."""
        cfg = load_settings()["ocr"]
        threads = ["-t", str(cfg["threads"])] if cfg.get("threads") else []
        common = ["-c", str(cfg["ctx_size"]), "--temp", "0", "-n", str(cfg["max_tokens"]), "--jinja", *threads]
        if cfg["model_id"] == "custom":
            model, mmproj = cfg.get("custom_model_path"), cfg.get("custom_mmproj_path")
            if not model or not mmproj:
                raise RuntimeError("Custom OCR model: set both the model and mmproj file paths.")
            self._make_room_for("ocr")
            url = self.servers["ocr"].ensure(f"custom:{model}", ["-m", model, "--mmproj", mmproj, *common])
            return url, None, cfg.get("custom_prompt") or "Convert this page to Markdown."
        m = spec(cfg["model_id"])
        if not m or m.purpose != "ocr":
            raise RuntimeError(f"Unknown OCR model {cfg['model_id']}")
        if not is_downloaded(m):
            raise RuntimeError(f"{m.name} is not downloaded yet. Open Settings > Local models.")
        args = []
        for f in m.files:
            flag = {"model": "-m", "mmproj": "--mmproj", "template": "--chat-template-file"}[f.role]
            args += [flag, str(file_path(f))]
        self._make_room_for("ocr")
        url = self.servers["ocr"].ensure(m.id, [*args, *common])
        return url, m, cfg.get("custom_prompt") or m.ocr_prompt

    def _make_room_for(self, purpose: str) -> None:
        """On an 8 GB machine the OCR model and the retrieval models never share RAM."""
        if load_settings()["ocr"].get("exclusive_ocr", True):
            others = ["embedding", "rerank"] if purpose == "ocr" else ["ocr"]
            for o in others:
                if self.servers[o].running() and self.servers[o].in_use:
                    log(f"the {o} model is busy, so it stays loaded next to {purpose} (RAM is tight)", source="runtime", level="warning")
                elif self.servers[o].running():
                    log(f"unloading the {o} model to free RAM for {purpose}", source="runtime")
                    self.servers[o].stop()

    def aux_server(self, purpose: str, model_id: str) -> str:
        m = spec(model_id)
        if not m or m.purpose != purpose:
            raise RuntimeError(f"Unknown {purpose} model {model_id}")
        if not is_downloaded(m):
            raise RuntimeError(f"{m.name} is not downloaded yet. Open Settings > Local models.")
        threads = load_settings()["ocr"].get("threads")
        extra = ["-t", str(threads)] if threads else []
        if not self.servers[purpose].running():
            self._make_room_for(purpose)
        return self.servers[purpose].ensure(m.id, ["-m", str(file_path(m.files[0])), "-c", "8192", *m.server_args, *extra])

    def shutdown(self) -> None:
        self._stop.set()
        for s in self.servers.values():
            s.stop()


_runtime: Runtime | None = None


def runtime() -> Runtime:
    global _runtime
    if _runtime is None:
        _runtime = Runtime()
    return _runtime


def env_threads() -> int:
    return os.cpu_count() or 4
