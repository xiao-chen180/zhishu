"""MiMo 客户端降级链测试（主模型 → 降级模型 → 本地降级 / 友好错误）"""

import httpx
import pytest

from app.services.mimo_client import LLMUnavailableError, MiMoClient


def _http_error(status: int, body: str = "provider raw error sk-secret") -> httpx.HTTPStatusError:
    req = httpx.Request("POST", "https://api.xiaomimimo.com/v1/chat/completions")
    resp = httpx.Response(status, text=body, request=req)
    return httpx.HTTPStatusError(f"HTTP {status}", request=req, response=resp)


def _client(fallback=None) -> MiMoClient:
    return MiMoClient(api_key="test-key", model="mimo-v2.6-flash", fallback_models=fallback)


def test_model_chain_dedupes_and_keeps_order():
    c = _client(["mimo-v2.6-pro", "mimo-v2.6-flash", "mimo-v2.6-pro-ultraspeed"])
    assert c.model_chain == ["mimo-v2.6-flash", "mimo-v2.6-pro", "mimo-v2.6-pro-ultraspeed"]


async def test_chat_falls_back_to_next_model(monkeypatch):
    c = _client(["mimo-v2.6-pro"])
    calls = []

    async def fake_chat_once(model, all_messages, max_tokens, temperature):
        calls.append(model)
        if model == "mimo-v2.6-flash":
            raise _http_error(429)
        return "降级回答"

    monkeypatch.setattr(c, "_chat_once", fake_chat_once)
    result = await c.chat([{"role": "user", "content": "hi"}])
    assert result["content"] == "降级回答"
    assert result["model"] == "mimo-v2.6-pro"
    assert calls == ["mimo-v2.6-flash", "mimo-v2.6-pro"]


async def test_chat_all_models_fail_raises_friendly_error(monkeypatch):
    c = _client(["mimo-v2.6-pro"])

    async def always_fail(*args, **kwargs):
        raise RuntimeError("provider raw error sk-secret")

    monkeypatch.setattr(c, "_chat_once", always_fail)
    with pytest.raises(LLMUnavailableError) as exc:
        await c.chat([{"role": "user", "content": "hi"}])
    assert str(exc.value) == "AI 服务暂时不可用，请稍后再试"
    assert "sk-secret" not in str(exc.value)


async def test_chat_auth_error_does_not_retry(monkeypatch):
    c = _client(["mimo-v2.6-pro"])
    calls = []

    async def fake_chat_once(model, *args):
        calls.append(model)
        raise _http_error(401)

    monkeypatch.setattr(c, "_chat_once", fake_chat_once)
    with pytest.raises(LLMUnavailableError):
        await c.chat([{"role": "user", "content": "hi"}])
    assert calls == ["mimo-v2.6-flash"]


async def test_stream_falls_back_before_first_token(monkeypatch):
    c = _client(["mimo-v2.6-pro"])
    calls = []

    async def fake_stream_once(model, all_messages, max_tokens, temperature):
        calls.append(model)
        if model == "mimo-v2.6-flash":
            raise _http_error(429)
        yield "降级"
        yield "回答"

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)
    chunks = [x async for x in c.chat_stream([{"role": "user", "content": "hi"}])]
    assert "".join(chunks) == "降级回答"
    assert calls == ["mimo-v2.6-flash", "mimo-v2.6-pro"]


async def test_stream_midstream_error_does_not_retry(monkeypatch):
    c = _client(["mimo-v2.6-pro"])
    calls = []

    async def fake_stream_once(model, all_messages, max_tokens, temperature):
        calls.append(model)
        yield "部分"
        raise _http_error(500)

    monkeypatch.setattr(c, "_stream_once", fake_stream_once)
    got = []
    with pytest.raises(LLMUnavailableError):
        async for chunk in c.chat_stream([{"role": "user", "content": "hi"}]):
            got.append(chunk)
    assert got == ["部分"]
    assert calls == ["mimo-v2.6-flash"]


def test_factory_returns_single_mimo_client(monkeypatch):
    from app.services import llm_factory

    llm_factory.reset_llm_client()
    client = llm_factory.get_llm_client()
    assert isinstance(client, MiMoClient)
    assert llm_factory.get_llm_client() is client
    llm_factory.reset_llm_client()
