import json

import httpx
import pytest
import respx

from pdfrag.llm import ChatRequest, LLMError, complete, list_models, stream_chat


def sse(*objs, done=True):
    body = "".join(f"data: {json.dumps(o)}\n\n" for o in objs)
    if done:
        body += "data: [DONE]\n\n"
    return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})


def prov(kind, pid, base):
    return {"id": pid, "name": pid, "kind": kind, "base_url": base, "needs_key": True}


@pytest.mark.asyncio
@respx.mock
async def test_openai_stream_and_usage():
    route = respx.post("https://api.openai.com/v1/chat/completions").mock(return_value=sse(
        {"choices": [{"delta": {"content": "Hel"}}]}, {"choices": [{"delta": {"content": "lo"}}]},
        {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}))
    req = ChatRequest(prov("openai", "openai", "https://api.openai.com/v1"), "sk-x", "gpt-x",
                      [{"role": "user", "content": "hi", "images": ["AAAA"]}], system="sys")
    text, usage = await complete(req)
    assert text == "Hello" and usage["input"] == 5 and not usage.get("estimated")
    sent = json.loads(route.calls[0].request.content)
    assert sent["messages"][0] == {"role": "system", "content": "sys"}
    assert sent["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert sent["max_completion_tokens"] == 4096 and "temperature" not in sent
    assert route.calls[0].request.headers["authorization"] == "Bearer sk-x"


@pytest.mark.asyncio
@respx.mock
async def test_openai_compatible_estimates_usage_and_reasoning():
    respx.post("http://127.0.0.1:11434/v1/chat/completions").mock(return_value=sse(
        {"choices": [{"delta": {"reasoning_content": "thinking"}}]}, {"choices": [{"delta": {"content": "ok"}}]}))
    req = ChatRequest(prov("openai", "ollama", "http://127.0.0.1:11434/v1") | {"needs_key": False}, "", "llama3",
                      [{"role": "user", "content": "hi"}], temperature=0.2)
    events = [e async for e in stream_chat(req)]
    assert {"type": "reasoning", "text": "thinking"} in events
    assert events[-1]["estimated"] is True


@pytest.mark.asyncio
@respx.mock
async def test_anthropic_stream():
    route = respx.post("https://api.anthropic.com/v1/messages").mock(return_value=sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 9}}},
        {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Bonjour"}},
        {"type": "message_delta", "usage": {"output_tokens": 3}}, done=False))
    req = ChatRequest(prov("anthropic", "anthropic", "https://api.anthropic.com"), "key", "claude-x",
                      [{"role": "user", "content": "hi"}], system="be brief")
    text, usage = await complete(req)
    assert text == "Bonjour" and usage == {"type": "usage", "input": 9, "output": 3}
    sent = json.loads(route.calls[0].request.content)
    assert sent["system"] == "be brief" and sent["max_tokens"] == 4096
    assert route.calls[0].request.headers["x-api-key"] == "key"


@pytest.mark.asyncio
@respx.mock
async def test_gemini_stream():
    route = respx.post("https://g.test/v1beta/models/gemini-x:streamGenerateContent").mock(return_value=sse(
        {"candidates": [{"content": {"parts": [{"text": "Sa"}]}}]},
        {"candidates": [{"content": {"parts": [{"text": "lam"}]}}], "usageMetadata": {"promptTokenCount": 4, "candidatesTokenCount": 2}},
        done=False))
    req = ChatRequest(prov("gemini", "gemini", "https://g.test/v1beta"), "gk", "gemini-x",
                      [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a"}, {"role": "user", "content": "q2"}], system="s")
    text, usage = await complete(req)
    assert text == "Salam" and usage["input"] == 4
    sent = json.loads(route.calls[0].request.content)
    assert [c["role"] for c in sent["contents"]] == ["user", "model", "user"]
    assert sent["systemInstruction"]["parts"][0]["text"] == "s"


@pytest.mark.asyncio
@respx.mock
async def test_error_message_is_readable():
    respx.post("https://api.openai.com/v1/chat/completions").mock(
        return_value=httpx.Response(401, json={"error": {"message": "Incorrect API key"}}))
    req = ChatRequest(prov("openai", "openai", "https://api.openai.com/v1"), "bad", "m", [{"role": "user", "content": "x"}])
    with pytest.raises(LLMError, match="Incorrect API key"):
        await complete(req)


@pytest.mark.asyncio
async def test_missing_model_and_key():
    with pytest.raises(LLMError, match="No model"):
        await complete(ChatRequest(prov("openai", "openai", "x"), "k", "", [{"role": "user", "content": "x"}]))
    with pytest.raises(LLMError, match="No API key"):
        await complete(ChatRequest(prov("anthropic", "anthropic", "x"), "", "m", [{"role": "user", "content": "x"}]))


@pytest.mark.asyncio
@respx.mock
async def test_list_models_all_kinds():
    respx.get("https://o.test/v1/models").mock(return_value=httpx.Response(200, json={"data": [{"id": "b"}, {"id": "a"}]}))
    respx.get("https://a.test/v1/models?limit=100").mock(return_value=httpx.Response(200, json={"data": [{"id": "claude-1"}]}))
    respx.get("https://g.test/v1beta/models?pageSize=200").mock(return_value=httpx.Response(200, json={"models": [
        {"name": "models/gem-1", "supportedGenerationMethods": ["generateContent"]},
        {"name": "models/emb", "supportedGenerationMethods": ["embedContent"]}]}))
    assert await list_models(prov("openai", "x", "https://o.test/v1"), "k") == ["a", "b"]
    assert await list_models(prov("anthropic", "anthropic", "https://a.test"), "k") == ["claude-1"]
    assert await list_models(prov("gemini", "gemini", "https://g.test/v1beta"), "k") == ["gem-1"]
