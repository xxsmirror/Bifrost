"""EventBus 测试：订阅、取消订阅、广播、静默丢弃。"""
from __future__ import annotations

import asyncio

import pytest
from fastapi import WebSocket

from bifrost.events import EventBus


class FakeWS:
    """Fake WebSocket：记录收到的消息。"""

    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.accepted = False

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, data: dict) -> None:
        self.messages.append(data)


@pytest.mark.asyncio
async def test_subscribe_and_broadcast() -> None:
    """订阅者能收到广播事件。"""
    bus = EventBus()
    ws = FakeWS()
    await bus.subscribe(ws)  # type: ignore[arg-type]
    assert ws.accepted is True

    await bus.broadcast({"type": "llm_start", "provider": "p1"})
    assert len(ws.messages) == 1
    assert ws.messages[0]["type"] == "llm_start"


@pytest.mark.asyncio
async def test_unsubscribe_stops_broadcast() -> None:
    """取消订阅后不再收到广播。"""
    bus = EventBus()
    ws = FakeWS()
    await bus.subscribe(ws)  # type: ignore[arg-type]
    await bus.unsubscribe(ws)  # type: ignore[arg-type]

    await bus.broadcast({"type": "llm_start"})
    assert len(ws.messages) == 0


@pytest.mark.asyncio
async def test_broadcast_no_subscribers_silent() -> None:
    """无订阅者时广播静默丢弃，不报错。"""
    bus = EventBus()
    await bus.broadcast({"type": "llm_start"})  # 不应抛异常


@pytest.mark.asyncio
async def test_multiple_subscribers() -> None:
    """多个订阅者都能收到广播。"""
    bus = EventBus()
    ws1 = FakeWS()
    ws2 = FakeWS()
    await bus.subscribe(ws1)  # type: ignore[arg-type]
    await bus.subscribe(ws2)  # type: ignore[arg-type]

    await bus.broadcast({"type": "word_known", "lemma": "test"})
    assert len(ws1.messages) == 1
    assert len(ws2.messages) == 1
    assert ws1.messages[0] == ws2.messages[0]


@pytest.mark.asyncio
async def test_dead_subscriber_removed() -> None:
    """发送失败的订阅者被自动移除。"""
    bus = EventBus()

    class DeadWS(FakeWS):
        async def send_json(self, data: dict) -> None:
            raise RuntimeError("connection closed")

    ws = DeadWS()
    await bus.subscribe(ws)  # type: ignore[arg-type]
    await bus.broadcast({"type": "test"})
    # 死订阅者应被移除
    assert ws not in bus._subscribers
