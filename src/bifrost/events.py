"""本地 WebSocket 事件广播总线（供桌宠等订阅）。

桌宠未连接时事件广播静默丢弃，不报错不阻塞主流程。
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger("bifrost.events")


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

    async def broadcast(self, event: dict[str, Any]) -> None:
        """向所有订阅者广播事件；无订阅者时静默丢弃。"""
        if not self._subscribers:
            return
        dead: set[WebSocket] = set()
        for ws in list(self._subscribers):
            try:
                await ws.send_json(event)
            except Exception:
                dead.add(ws)
        if dead:
            async with self._lock:
                self._subscribers -= dead


# 全局事件总线实例
event_bus = EventBus()
