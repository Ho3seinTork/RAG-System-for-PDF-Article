"""Start the app for UI tests: a throw-away data folder, the fake llama-server
as the local runtime, and a fake OpenAI-compatible provider.

    python scripts/e2e_server.py 8765
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
data = Path(tempfile.mkdtemp(prefix="pdfrag-e2e-"))
os.environ["PDFRAG_DATA_DIR"] = str(data)
os.environ["PDFRAG_SECRETS"] = "file"

fake = ROOT / "backend" / "tests" / "fake_llama_server.py"
exe = data / "llama-server"
exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" "$@"\n')
exe.chmod(0o755)
cloud_port = port + 1
cloud = subprocess.Popen([sys.executable, str(fake), "--port", str(cloud_port)])

from pdfrag import llama_runtime as lr  # noqa: E402
from pdfrag.config import load_settings, save_settings, secrets  # noqa: E402

for m in lr.REGISTRY:
    for f in m.files:
        p = lr.file_path(f)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"GGUF")
s = load_settings()
s["providers"].append({"id": "fakecloud", "name": "Fake cloud (test)", "kind": "openai", "base_url": f"http://127.0.0.1:{cloud_port}/v1",
                       "needs_key": True, "enabled": True, "models": ["fake-model"], "custom": True})
save_settings({"providers": s["providers"], "runtime": {"llama_server_path": str(exe)}, "ocr": {"model_id": "dots-ocr-q8"},
               "chat": {"provider_id": "fakecloud", "model": "fake-model"}, "rag": {"enabled": ["hybrid", "agentic"]}})
secrets.set("api_key:fakecloud", "sk-test")

import uvicorn  # noqa: E402
from pdfrag.server import create_app  # noqa: E402

try:
    uvicorn.run(create_app(static_dir=ROOT / "frontend" / "dist"), host="127.0.0.1", port=port, log_level="warning")
finally:
    cloud.terminate()
    time.sleep(0.2)
