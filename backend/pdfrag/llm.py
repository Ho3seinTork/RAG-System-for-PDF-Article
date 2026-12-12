"""One streaming chat interface over every provider.

Three wire protocols cover the field:

* ``openai``    OpenAI and everything compatible with it: DeepSeek, Qwen
                (DashScope), OpenRouter, Groq, Mistral, xAI, Ollama, LM Studio,
                vLLM, any custom base URL.
* ``anthropic`` Claude through the Messages API.
* ``gemini``    Google Gemini through ``streamGenerateContent``.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx

ANTHROPIC_VERSION = "2023-06-01"


@dataclass
class ChatRequest:
    provider: dict[str, Any]
    api_key: str
    model: str
    messages: list[dict[str, Any]]  # {"role": "user"|"assistant", "content": str, "images": [b64 png]?}
    system: str = ""
    temperature: float | None = None
    max_tokens: int = 4096
    extra: dict[str, Any] = field(default_factory=dict)


class LLMError(RuntimeError):
    pass


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


async def _sse(resp: httpx.Response) -> AsyncIterator[str]:
    async for line in resp.aiter_lines():
        if line.startswith("data:"):
            yield line[5:].strip()


async def _raise_for(resp: httpx.Response) -> None:
    if resp.status_code >= 400:
        body = (await resp.aread()).decode("utf-8", "replace")
        try:
            j = json.loads(body)
            msg = j.get("error", {}).get("message") if isinstance(j.get("error"), dict) else j.get("error") or j.get("message")
        except json.JSONDecodeError:
            msg = None
        raise LLMError(f"{resp.status_code}: {msg or body[:400]}")


# ---------------------------------------------------------------- OpenAI
def _openai_messages(req: ChatRequest) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if req.system:
        out.append({"role": "system", "content": req.system})
    for m in req.messages:
        if m.get("images"):
            parts: list[dict[str, Any]] = [{"type": "text", "text": m["content"]}]
            parts += [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b}"}} for b in m["images"]]
            out.append({"role": m["role"], "content": parts})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


async def _stream_openai(req: ChatRequest, client: httpx.AsyncClient) -> AsyncIterator[dict[str, Any]]:
    p = req.provider
    body: dict[str, Any] = {"model": req.model, "messages": _openai_messages(req), "stream": True}
    if p["id"] == "openai":
        body["max_completion_tokens"] = req.max_tokens
    else:
        body["max_tokens"] = req.max_tokens
    if p["id"] in ("openai", "openrouter", "deepseek", "qwen", "groq", "xai"):
        body["stream_options"] = {"include_usage": True}
    if req.temperature is not None:
        body["temperature"] = req.temperature
    body.update(req.extra)
    headers = {"Authorization": f"Bearer {req.api_key}"} if req.api_key else {}
    if p["id"] == "openrouter":
        headers.update({"X-Title": "RAG System for PDF Article"})
    async with client.stream("POST", f"{p['base_url'].rstrip('/')}/chat/completions", json=body, headers=headers) as r:
        await _raise_for(r)
        async for data in _sse(r):
            if data == "[DONE]":
                break
            try:
                j = json.loads(data)
            except json.JSONDecodeError:
                continue
            if j.get("error"):
                raise LLMError(str(j["error"]))
            for ch in j.get("choices") or []:
                d = ch.get("delta") or {}
                if d.get("reasoning_content") or d.get("reasoning"):
                    yield {"type": "reasoning", "text": d.get("reasoning_content") or d.get("reasoning")}
                if d.get("content"):
                    yield {"type": "text", "text": d["content"]}
            u = j.get("usage")
            if u:
                yield {"type": "usage", "input": u.get("prompt_tokens", 0), "output": u.get("completion_tokens", 0)}


# ------------------------------------------------------------- Anthropic
def _anthropic_messages(req: ChatRequest) -> list[dict[str, Any]]:
    out = []
    for m in req.messages:
        if m.get("images"):
            parts: list[dict[str, Any]] = [{"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": b}} for b in m["images"]]
            parts.append({"type": "text", "text": m["content"]})
            out.append({"role": m["role"], "content": parts})
        else:
            out.append({"role": m["role"], "content": m["content"]})
    return out


async def _stream_anthropic(req: ChatRequest, client: httpx.AsyncClient) -> AsyncIterator[dict[str, Any]]:
    body: dict[str, Any] = {"model": req.model, "max_tokens": req.max_tokens, "messages": _anthropic_messages(req), "stream": True}
    if req.system:
        body["system"] = req.system
    if req.temperature is not None:
        body["temperature"] = req.temperature
    body.update(req.extra)
    headers = {"x-api-key": req.api_key, "anthropic-version": ANTHROPIC_VERSION}
    inp = out = 0
    async with client.stream("POST", f"{req.provider['base_url'].rstrip('/')}/v1/messages", json=body, headers=headers) as r:
        await _raise_for(r)
        async for data in _sse(r):
            try:
                j = json.loads(data)
            except json.JSONDecodeError:
                continue
            t = j.get("type")
            if t == "message_start":
                inp = j["message"].get("usage", {}).get("input_tokens", 0)
            elif t == "content_block_delta":
                d = j.get("delta", {})
                if d.get("type") == "text_delta":
                    yield {"type": "text", "text": d.get("text", "")}
                elif d.get("type") == "thinking_delta":
                    yield {"type": "reasoning", "text": d.get("thinking", "")}
            elif t == "message_delta":
                out = j.get("usage", {}).get("output_tokens", out)
            elif t == "error":
                raise LLMError(j.get("error", {}).get("message", "Anthropic error"))
    yield {"type": "usage", "input": inp, "output": out}


# ---------------------------------------------------------------- Gemini
def _gemini_contents(req: ChatRequest) -> list[dict[str, Any]]:
    out = []
    for m in req.messages:
        parts: list[dict[str, Any]] = [{"text": m["content"]}]
        parts += [{"inline_data": {"mime_type": "image/png", "data": b}} for b in m.get("images") or []]
        out.append({"role": "model" if m["role"] == "assistant" else "user", "parts": parts})
    return out


async def _stream_gemini(req: ChatRequest, client: httpx.AsyncClient) -> AsyncIterator[dict[str, Any]]:
    gen: dict[str, Any] = {"maxOutputTokens": req.max_tokens}
    if req.temperature is not None:
        gen["temperature"] = req.temperature
    body: dict[str, Any] = {"contents": _gemini_contents(req), "generationConfig": gen}
    if req.system:
        body["systemInstruction"] = {"parts": [{"text": req.system}]}
    body.update(req.extra)
    url = f"{req.provider['base_url'].rstrip('/')}/models/{req.model}:streamGenerateContent?alt=sse"
    usage = None
    async with client.stream("POST", url, json=body, headers={"x-goog-api-key": req.api_key}) as r:
        await _raise_for(r)
        async for data in _sse(r):
            try:
                j = json.loads(data)
            except json.JSONDecodeError:
                continue
            for cand in j.get("candidates") or []:
                for part in (cand.get("content") or {}).get("parts") or []:
                    if part.get("text"):
                        yield {"type": "reasoning" if part.get("thought") else "text", "text": part["text"]}
            if j.get("usageMetadata"):
                usage = j["usageMetadata"]
    if usage:
        yield {"type": "usage", "input": usage.get("promptTokenCount", 0), "output": usage.get("candidatesTokenCount", 0)}


_STREAMERS = {"openai": _stream_openai, "anthropic": _stream_anthropic, "gemini": _stream_gemini}


async def stream_chat(req: ChatRequest, client: httpx.AsyncClient | None = None) -> AsyncIterator[dict[str, Any]]:
    """Yields {"type": "text"|"reasoning", "text"} and one final {"type": "usage", ...}.

    When a provider reports no usage, the final event is an estimate
    (``estimated: True``)."""
    if not req.model:
        raise LLMError("No model selected. Pick one in the chat panel.")
    if req.provider.get("needs_key", True) and not req.api_key and req.provider["kind"] != "openai":
        raise LLMError(f"No API key for {req.provider['name']}. Add it in Settings > Providers.")
    fn = _STREAMERS.get(req.provider["kind"])
    if fn is None:
        raise LLMError(f"Unknown provider kind {req.provider['kind']}")
    own = client is None
    client = client or httpx.AsyncClient(timeout=httpx.Timeout(30, read=600))
    got_usage = False
    produced: list[str] = []
    try:
        async for ev in fn(req, client):
            if ev["type"] == "usage":
                got_usage = True
            elif ev["type"] == "text":
                produced.append(ev["text"])
            yield ev
    finally:
        if own:
            await client.aclose()
    if not got_usage:
        prompt = req.system + "".join(m["content"] for m in req.messages)
        yield {"type": "usage", "input": estimate_tokens(prompt), "output": estimate_tokens("".join(produced)), "estimated": True}


async def complete(req: ChatRequest, client: httpx.AsyncClient | None = None) -> tuple[str, dict[str, Any]]:
    text: list[str] = []
    usage: dict[str, Any] = {}
    async for ev in stream_chat(req, client):
        if ev["type"] == "text":
            text.append(ev["text"])
        elif ev["type"] == "usage":
            usage = ev
    return "".join(text), usage


async def list_models(provider: dict[str, Any], api_key: str, client: httpx.AsyncClient | None = None) -> list[str]:
    own = client is None
    client = client or httpx.AsyncClient(timeout=30)
    base = provider["base_url"].rstrip("/")
    try:
        if provider["kind"] == "anthropic":
            r = await client.get(f"{base}/v1/models?limit=100", headers={"x-api-key": api_key, "anthropic-version": ANTHROPIC_VERSION})
            await _raise_for(r)
            return [m["id"] for m in r.json().get("data", [])]
        if provider["kind"] == "gemini":
            r = await client.get(f"{base}/models?pageSize=200", headers={"x-goog-api-key": api_key})
            await _raise_for(r)
            return [m["name"].removeprefix("models/") for m in r.json().get("models", [])
                    if "generateContent" in m.get("supportedGenerationMethods", [])]
        r = await client.get(f"{base}/models", headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
        await _raise_for(r)
        return sorted(m["id"] for m in r.json().get("data", []))
    finally:
        if own:
            await client.aclose()
