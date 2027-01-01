"""本地 WebSocket 事件广播总线（供桌宠等订阅）。

桌宠未连接时事件广播静默丢弃，不报错不阻塞主流程。
每个订阅者单次发送带超时，慢客户端超时即剔除，绝不阻塞 LLM 主流程。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("bifrost.events")

# 单个订阅者发送超时（秒）
_SEND_TIMEOUT = 2.0


class EventBus:
    """轻量 WebSocket 事件广播总线。"""

    def __init__(self) -> None:
        self._subscribers: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def subscribe(self, ws: WebSocket) -> None:
        """接受 WebSocket 连接并加入订阅者集合。"""
        await ws.accept()
        async with self._lock:
            self._subscribers.add(ws)
        logger.info("WebSocket 订阅者已连接，当前订阅数: %d", len(self._subscribers))

    async def unsubscribe(self, ws: WebSocket) -> None:
        """移除订阅者。"""
        async with self._lock:
            self._subscribers.discard(ws)
        logger.info("WebSocket 订阅者已断开，当前订阅数: %d", len(self._subscribers))

    async def _send_safe(self, ws: WebSocket, event: dict[str, Any]) -> bool:
        """向单个订阅者发送事件，超时或异常返回 False。"""
        try:
            await asyncio.wait_for(ws.send_json(event), timeout=_SEND_TIMEOUT)
            return True
        except Exception:
            return False

    async def broadcast(self, event: dict[str, Any]) -> None:
        """向所有订阅者广播事件；无订阅者时静默丢弃，慢/死连接自动剔除。"""
        subscribers = list(self._subscribers)
        if not subscribers:
            return
        outcomes = await asyncio.gather(
            *(self._send_safe(ws, event) for ws in subscribers)
        )
        dead = {ws for ws, ok in zip(subscribers, outcomes) if not ok}
        if dead:
            async with self._lock:
                self._subscribers -= dead


# 全局事件总线实例
event_bus = EventBus()
