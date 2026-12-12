"""Paths, settings and secret storage.

Settings live in ``settings.json`` inside the data folder. API keys never go
there: they are kept in the Windows Credential Manager (through ``keyring``),
or, when no keyring backend works, in a separate ``secrets.json`` file.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

APP_NAME = "PDFArticleRAG"
KEYRING_SERVICE = "PDFArticleRAG"


def data_dir() -> Path:
    env = os.environ.get("PDFRAG_DATA_DIR")
    if env:
        p = Path(env)
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / APP_NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        p = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "pdf-article-rag"
    p.mkdir(parents=True, exist_ok=True)
    return p


def app_dir() -> Path:
    """Folder the app runs from (the PyInstaller bundle, or the repo)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def library_dir() -> Path:
    p = data_dir() / "library"
    p.mkdir(parents=True, exist_ok=True)
    return p


def models_dir() -> Path:
    p = data_dir() / "models"
    p.mkdir(parents=True, exist_ok=True)
    return p


# Provider presets. ``kind`` selects the wire protocol.
PROVIDER_PRESETS: list[dict[str, Any]] = [
    {"id": "openai", "name": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1", "needs_key": True},
    {"id": "anthropic", "name": "Anthropic Claude", "kind": "anthropic", "base_url": "https://api.anthropic.com", "needs_key": True},
    {"id": "gemini", "name": "Google Gemini", "kind": "gemini", "base_url": "https://generativelanguage.googleapis.com/v1beta", "needs_key": True},
    {"id": "deepseek", "name": "DeepSeek", "kind": "openai", "base_url": "https://api.deepseek.com/v1", "needs_key": True},
    {"id": "qwen", "name": "Qwen (Alibaba DashScope)", "kind": "openai", "base_url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "needs_key": True},
    {"id": "openrouter", "name": "OpenRouter", "kind": "openai", "base_url": "https://openrouter.ai/api/v1", "needs_key": True},
    {"id": "groq", "name": "Groq", "kind": "openai", "base_url": "https://api.groq.com/openai/v1", "needs_key": True},
    {"id": "mistral", "name": "Mistral", "kind": "openai", "base_url": "https://api.mistral.ai/v1", "needs_key": True},
    {"id": "xai", "name": "xAI Grok", "kind": "openai", "base_url": "https://api.x.ai/v1", "needs_key": True},
    {"id": "ollama", "name": "Ollama (local)", "kind": "openai", "base_url": "http://127.0.0.1:11434/v1", "needs_key": False},
    {"id": "lmstudio", "name": "LM Studio (local)", "kind": "openai", "base_url": "http://127.0.0.1:1234/v1", "needs_key": False},
]

DEFAULT_SETTINGS: dict[str, Any] = {
    "ui": {"lang": "fa", "theme": "milk"},
    "providers": [dict(p, enabled=True, models=[]) for p in PROVIDER_PRESETS],
    "chat": {"provider_id": "openai", "model": "", "temperature": None, "max_tokens": 4096},
    "extraction": {
        "min_chars_for_text_layer": 80,  # fewer characters than this = treat page as scanned
        "drop_headers_footers": True,
    },
    "ocr": {
        "model_id": "paddleocr-vl-1.5",
        "dpi": 150,
        "threads": 0,  # 0 = let llama.cpp decide
        "ctx_size": 16384,
        "max_tokens": 8192,
        "idle_unload_seconds": 300,
        "exclusive_ocr": True,  # never hold the OCR model and the retrieval models in RAM together
        "custom_model_path": "",
        "custom_mmproj_path": "",
        "custom_prompt": "",
    },
    "embedding": {"mode": "local", "model_id": "bge-m3-q8", "api_provider_id": "openai", "api_model": "text-embedding-3-small"},
    "reranker": {"mode": "local", "model_id": "bge-reranker-v2-m3-q8", "api_base_url": "", "api_model": ""},
    "runtime": {"llama_server_path": "", "hf_endpoint": "https://huggingface.co"},
    "chunking": {"target_words": 220, "max_words": 380, "overlap_units": 1},
    "rag": {
        "enabled": ["hybrid"],
        "full_context_when_fits": True,
        "full_context_max_chars": 400000,
        "hybrid": {"bm25": True, "dense": True, "rerank": True, "candidates": 40, "top_k": 8, "rrf_k": 60, "bm25_weight": 1.0, "dense_weight": 1.0},
        "contextual": {"top_k": 6, "candidates": 30, "expand_to_section": True, "max_section_words": 1200, "context_model": ""},
        "agentic": {"max_steps": 6, "search_top_k": 5},
    },
}

_lock = threading.RLock()


def _deep_merge(base: dict, extra: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def settings_path() -> Path:
    return data_dir() / "settings.json"


def load_settings() -> dict[str, Any]:
    with _lock:
        p = settings_path()
        if p.exists():
            try:
                saved = json.loads(p.read_text("utf-8"))
            except (OSError, json.JSONDecodeError):
                saved = {}
        else:
            saved = {}
        merged = _deep_merge(DEFAULT_SETTINGS, saved)
        # make sure every preset provider exists, even ones added in newer versions
        have = {p["id"] for p in merged["providers"]}
        for preset in PROVIDER_PRESETS:
            if preset["id"] not in have:
                merged["providers"].append(dict(preset, enabled=True, models=[]))
        return merged


def save_settings(new: dict[str, Any]) -> dict[str, Any]:
    with _lock:
        merged = _deep_merge(load_settings(), new)
        if "providers" in new:  # lists are replaced, not merged
            merged["providers"] = new["providers"]
        tmp = settings_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(merged, indent=2, ensure_ascii=False), "utf-8")
        tmp.replace(settings_path())
        return merged


def get_provider(settings: dict, provider_id: str) -> dict | None:
    for p in settings["providers"]:
        if p["id"] == provider_id:
            return p
    return None


# ---------------------------------------------------------------- secrets
class SecretStore:
    """API keys: OS keyring first, file fallback."""

    def __init__(self) -> None:
        self._keyring_ok: bool | None = None

    @property
    def _use_file(self) -> bool:
        if os.environ.get("PDFRAG_SECRETS") == "file":
            return True
        if self._keyring_ok is None:
            try:
                import keyring
                from keyring.backends import fail

                self._keyring_ok = not isinstance(keyring.get_keyring(), fail.Keyring)
            except Exception:  # pragma: no cover - depends on the OS
                self._keyring_ok = False
        return not self._keyring_ok

    @property
    def backend(self) -> str:
        return "file" if self._use_file else "keyring"

    def _file(self) -> Path:
        return data_dir() / "secrets.json"

    def _read_file(self) -> dict[str, str]:
        try:
            return json.loads(self._file().read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def get(self, name: str) -> str:
        if self._use_file:
            return self._read_file().get(name, "")
        import keyring

        return keyring.get_password(KEYRING_SERVICE, name) or ""

    def set(self, name: str, value: str) -> None:
        if self._use_file:
            with _lock:
                data = self._read_file()
                if value:
                    data[name] = value
                else:
                    data.pop(name, None)
                self._file().write_text(json.dumps(data), "utf-8")
            return
        import keyring

        if value:
            keyring.set_password(KEYRING_SERVICE, name, value)
        else:
            try:
                keyring.delete_password(KEYRING_SERVICE, name)
            except Exception:
                pass

    def has(self, name: str) -> bool:
        return bool(self.get(name))


secrets = SecretStore()


def api_key_for(provider_id: str) -> str:
    return secrets.get(f"api_key:{provider_id}")
