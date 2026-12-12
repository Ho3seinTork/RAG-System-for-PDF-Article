"""Desktop entry point: start the API on a free localhost port, open the window."""
from __future__ import annotations

import os
import socket
import sys
import threading
import time

import uvicorn


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve(port: int) -> uvicorn.Server:
    from .server import create_app

    config = uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 30
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    return server


def _log_to_file_if_no_console() -> None:
    """The installed app has no console, so sys.stdout/stderr are None; uvicorn's logging would crash on
    that. Send them to %APPDATA%\\PDFArticleRAG\\logs\\app.log instead (also useful for bug reports)."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    from .config import data_dir

    logs = data_dir() / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "app.log"
    if path.exists() and path.stat().st_size > 5_000_000:
        path.replace(logs / "app.old.log")
    f = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115 - kept open for the app's lifetime
    if sys.stdout is None:
        sys.stdout = f
    if sys.stderr is None:
        sys.stderr = f


def main() -> None:
    _log_to_file_if_no_console()
    port = int(os.environ.get("PDFRAG_PORT") or _free_port())
    server = serve(port)
    url = f"http://127.0.0.1:{port}/"
    if "--no-window" in sys.argv or os.environ.get("PDFRAG_NO_WINDOW"):
        print(f"RAG System for PDF Article running at {url}  (Ctrl+C to stop)")
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    else:
        import webview  # pywebview: Edge WebView2 on Windows

        webview.create_window("RAG System for PDF Article", url, width=1500, height=920, min_size=(1000, 640),
                              background_color="#FFFDF8", text_select=True)
        webview.start(gui="edgechromium" if sys.platform == "win32" else None, private_mode=False)
    from .llama_runtime import runtime

    runtime().shutdown()
    server.should_exit = True


if __name__ == "__main__":
    main()
