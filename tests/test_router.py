"""LLMRouter 测试：429 冷却切流、单并发溢流、畸形 JSON 容错、降级。

100% 离线运行，使用 FakeLLMClient 模拟响应，严禁真实网络请求。
"""
from __future__ import annotations

import httpx
import pytest

from bifrost.llm.router import LLMRouter


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class FakeLLMClient:
    """Fake LLM 客户端：模拟各种响应场景。"""

    def __init__(
        self,
        response: str = "",
        exc: Exception | None = None,
        status_code: int = 200,
    ) -> None:
        self.response = response
        self.exc = exc
        self.status_code = status_code
        self.call_count = 0

    async def chat_completion(self, messages: list[dict[str, str]]) -> str:
        self.call_count += 1
        if self.exc is not None:
            raise self.exc
        return self.response

    async def close(self) -> None:
        pass


def _make_router(monkeypatch: pytest.MonkeyPatch, responses: list[FakeLLMClient]) -> LLMRouter:
    """创建 LLMRouter 并注入 FakeLLMClient。"""
    providers = [
        {
            "name": "p1", "enabled": True, "priority": 10,
            "base_url": "http://x", "api_key": "k", "model": "m",
            "proxy": "", "max_concurrency": 1, "cooldown_429_sec": 60,
        },
        {
            "name": "p2", "enabled": True, "priority": 20,
            "base_url": "http://y", "api_key": "k", "model": "m",
            "proxy": "", "max_concurrency": 2, "cooldown_429_sec": 60,
        },
    ]
    router = LLMRouter(providers)
    call_index = [0]

    async def fake_ensure_client(state):
        idx = call_index[0]
        call_index[0] += 1
        if idx < len(responses):
            return responses[idx]
        return responses[-1] if responses else FakeLLMClient()

    monkeypatch.setattr(router, "_ensure_client", fake_ensure_client)
    return router


# ---- 429 冷却切流 -------------------------------------------------------
@pytest.mark.asyncio
async def test_429_switches_to_next_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    """主通道返回 429，自动切入冷却并无缝溢流至下一优先级通道。"""
    p1_exc = httpx.HTTPStatusError(
        "429", request=httpx.Request("POST", "http://x"), response=FakeResponse(429)
    )
    responses = [
        FakeLLMClient(exc=p1_exc),
        FakeLLMClient(response='[{"i":0,"g":"ok","w":[]}]'),
    ]
    router = _make_router(monkeypatch, responses)

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert provider == "p2"
    assert status == "ok"
    assert len(results) == 1
    p1_state = next(s for s in router._states if s.name == "p1")
    assert p1_state.cooldown_until > 0


# ---- 超时/5xx 短冷却切换 -------------------------------------------------
@pytest.mark.asyncio
async def test_timeout_switches_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    """超时或 5xx：短冷却 30 秒，切下一个通道重试。"""
    p1_exc = httpx.TimeoutException("timeout")
    responses = [
        FakeLLMClient(exc=p1_exc),
        FakeLLMClient(response='[{"i":0,"g":"ok","w":[]}]'),
    ]
    router = _make_router(monkeypatch, responses)

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert provider == "p2"
    assert status == "ok"
    p1_state = next(s for s in router._states if s.name == "p1")
    assert p1_state.cooldown_until > 0


# ---- 畸形 JSON 容错降级 --------------------------------------------------
@pytest.mark.asyncio
async def test_malformed_json_degrades(monkeypatch: pytest.MonkeyPatch) -> None:
    """JSON 格式损坏：尝试正则提取；仍失败则降级（llm_status=degraded）。"""
    responses = [FakeLLMClient(response="这不是JSON数组")] * 3
    router = _make_router(monkeypatch, responses)

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert status == "degraded"
    assert results == []


@pytest.mark.asyncio
async def test_markdown_fenced_json_extracted(monkeypatch: pytest.MonkeyPatch) -> None:
    """markdown 围栏内的 JSON 能被正确提取。"""
    fenced = '```json\n[{"i":0,"g":"ok","w":[]}]\n```'
    responses = [FakeLLMClient(response=fenced)]
    router = _make_router(monkeypatch, responses)

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert status == "ok"
    assert len(results) == 1


# ---- 单并发非阻塞溢流 ---------------------------------------------------
@pytest.mark.asyncio
async def test_single_concurrency_overflow(monkeypatch: pytest.MonkeyPatch) -> None:
    """单并发通道忙碌时，并发请求自动溢流至空闲通道，不排队卡顿。"""
    responses = [FakeLLMClient(response='[{"i":0,"g":"p1","w":[]}]')]
    router = _make_router(monkeypatch, responses)

    p1_state = next(s for s in router._states if s.name == "p1")
    p1_state.in_flight = 1

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert provider == "p2"
    assert status == "ok"


# ---- 所有通道不可用降级 --------------------------------------------------
@pytest.mark.asyncio
async def test_all_channels_degraded(monkeypatch: pytest.MonkeyPatch) -> None:
    """所有通道均不可用：返回 llm_status=degraded。"""
    providers = [
        {
            "name": "p1", "enabled": False, "priority": 10,
            "base_url": "http://x", "api_key": "k", "model": "m",
            "proxy": "", "max_concurrency": 1, "cooldown_429_sec": 60,
        },
    ]
    router = LLMRouter(providers)

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert provider == ""
    assert status == "degraded"
    assert results == []


@pytest.mark.asyncio
async def test_no_available_providers_returns_empty(monkeypatch: pytest.MonkeyPatch) -> None:
    """无可用通道时返回空 active_providers。"""
    providers = [
        {
            "name": "p1", "enabled": True, "priority": 10,
            "base_url": "http://x", "api_key": "k", "model": "m",
            "proxy": "", "max_concurrency": 1, "cooldown_429_sec": 60,
        },
    ]
    router = LLMRouter(providers)
    p1 = router._states[0]
    p1.mark_cooldown(9999)

    assert router.active_providers == []
