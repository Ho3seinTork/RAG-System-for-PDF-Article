"""In-process event bus.

Everything the backend does (extraction, OCR, model downloads, retrieval,
llama.cpp log lines) is published here, and the UI shows it live in the
Activity panel. Publishing is safe from worker threads.
"""
from __future__ import annotations

import asyncio
import itertools
import threading
import time
from collections import deque
from typing import Any

_counter = itertools.count(1)


class EventBus:
    def __init__(self, history: int = 1500) -> None:
        self._subs: set[asyncio.Queue] = set()
        self._history: deque[dict[str, Any]] = deque(maxlen=history)
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish(self, kind: str, message: str = "", **data: Any) -> dict[str, Any]:
        ev = {"id": next(_counter), "ts": time.time(), "kind": kind, "message": message, **data}
        with self._lock:
            self._history.append(ev)
            subs = list(self._subs)
        for q in subs:
            self._deliver(q, ev)
        return ev

    def _deliver(self, q: asyncio.Queue, ev: dict) -> None:
        loop = self._loop
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is not None and running is not loop:
            loop.call_soon_threadsafe(_put_nowait, q, ev)
        else:
            _put_nowait(q, ev)

    def history(self, since: int = 0) -> list[dict[str, Any]]:
        with self._lock:
            return [e for e in self._history if e["id"] > since]

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=2000)
        with self._lock:
            self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subs.discard(q)


def _put_nowait(q: asyncio.Queue, ev: dict) -> None:
    try:
        q.put_nowait(ev)
    except asyncio.QueueFull:  # slow consumer: drop oldest
        try:
            q.get_nowait()
            q.put_nowait(ev)
        except Exception:
            pass


bus = EventBus()


def log(message: str, source: str = "app", level: str = "info", **data: Any) -> None:
    bus.publish("log", message, source=source, level=level, **data)
