"""多通道自动路由器：多通道调度、单并发保护、429 熔断与溢流切换。

核心防卡顿：单并发非阻塞溢流，避免排队等待。
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from bifrost.events import event_bus
from bifrost.llm.client import LLMClient
from bifrost.llm.prompts import build_messages, parse_batch_response

logger = logging.getLogger("bifrost.llm.router")

# 单批次最多跨通道尝试次数
_MAX_CROSS_CHANNEL_RETRIES = 3
# 超时或 5xx 的短冷却秒数
_SHORT_COOLDOWN_SEC = 30


@dataclass
class ProviderState:
    """单个 Provider 的内存状态对象。"""
    name: str
    priority: int
    enabled: bool
    base_url: str
    api_key: str
    model: str
    proxy: str
    max_concurrency: int
    cooldown_429_sec: int
    max_tokens: int = 4096
    extra_body: dict[str, Any] = field(default_factory=dict)

    # 运行时状态
    semaphore: asyncio.Semaphore = field(init=False)
    cooldown_until: float = 0.0
    daily_exhausted_until: float = 0.0
    in_flight: int = 0
    _client: LLMClient | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.semaphore = asyncio.Semaphore(self.max_concurrency)

    @property
    def is_available(self) -> bool:
        """通道是否可用（未冷却且未休眠）。"""
        now = time.time()
        if now < self.cooldown_until:
            return False
        if now < self.daily_exhausted_until:
            return False
        return self.enabled

    def mark_cooldown(self, seconds: float) -> None:
        """标记冷却。"""
        self.cooldown_until = time.time() + seconds

    def mark_short_cooldown(self) -> None:
        """标记短冷却（超时或 5xx）。"""
        self.mark_cooldown(_SHORT_COOLDOWN_SEC)

    def mark_daily_exhausted(self) -> None:
        """标记日配额耗尽（休眠至次日重置）。"""
        now = time.time()
        # 休眠至次日 0 点
        tomorrow = now + 86400 - (now % 86400)
        self.daily_exhausted_until = tomorrow


class LLMRouter:
    """多通道自动路由器。"""

    def __init__(
        self,
        providers: list[dict[str, Any]],
        llm_timeout_seconds: float = 8.0,
    ) -> None:
        self._llm_timeout_seconds = llm_timeout_seconds
        self._states: list[ProviderState] = []
        for p in providers:
            name = str(p.get("name", ""))
            api_key = str(p.get("api_key", "")).strip()
            if not api_key or api_key.startswith("YOUR_"):
                logger.warning("通道 %s 的 api_key 为空或占位符，已跳过", name)
                continue
            self._states.append(
                ProviderState(
                    name=name,
                    priority=int(p.get("priority", 999)),
                    enabled=bool(p.get("enabled", False)),
                    base_url=str(p.get("base_url", "")),
                    api_key=api_key,
                    model=str(p.get("model", "")),
                    proxy=str(p.get("proxy", "")),
                    max_concurrency=int(p.get("max_concurrency", 2)),
                    cooldown_429_sec=int(p.get("cooldown_429_sec", 60)),
                    max_tokens=int(p.get("max_tokens", 4096)),
                    extra_body=dict(p.get("extra_body") or {}),
                )
            )
        # 按 priority 升序排列
        self._states.sort(key=lambda s: s.priority)

    @property
    def active_providers(self) -> list[str]:
        """返回当前可用通道名列表。"""
        return [s.name for s in self._states if s.is_available]

    def _get_available_sorted(self) -> list[ProviderState]:
        """返回按 priority 排序的可用通道。"""
        return sorted(
            (s for s in self._states if s.is_available),
            key=lambda s: s.priority,
        )

    async def _ensure_client(self, state: ProviderState) -> LLMClient:
        """惰性创建 LLMClient。"""
        if state._client is None:
            state._client = LLMClient(
                base_url=state.base_url,
                api_key=state.api_key,
                model=state.model,
                proxy=state.proxy,
                timeout=self._llm_timeout_seconds,
                max_tokens=state.max_tokens,
                extra_body=state.extra_body,
            )
        return state._client

    def _pick_idle_state(self, available: list[ProviderState]) -> ProviderState | None:
        """非阻塞溢流：找到第一个有空闲的通道；若所有满载返回 None。"""
        for s in available:
            if s.in_flight < s.max_concurrency:
                return s
        return None

    async def analyze(
        self,
        lang: str,
        segments: list[dict[str, str]],
    ) -> tuple[str, str, list[dict[str, Any]]]:
        """分析一批段落，返回 (provider_name, llm_status, results)。

        llm_status: "ok" | "degraded"
        results: [{"i": 编号, "g": 大意, "w": [[词, 释义, note], ...]}, ...]
        """
        available = self._get_available_sorted()
        if not available:
            logger.warning("无可用 LLM 通道，llm_status=degraded")
            return ("", "degraded", [])

        last_error = ""
        for attempt in range(_MAX_CROSS_CHANNEL_RETRIES):
            # 每次重试重新计算可用通道（过滤冷却中的通道）
            available = self._get_available_sorted()
            if not available:
                logger.warning("所有通道冷却中，llm_status=degraded")
                return ("", "degraded", [])

            # 非阻塞溢流：找有空闲的通道
            state = self._pick_idle_state(available)
            if state is None:
                # 所有通道满载，等待最高优先级通道释放
                state = available[0]

            await state.semaphore.acquire()
            state.in_flight += 1
            try:
                client = await self._ensure_client(state)
                messages = build_messages(lang, segments)

                await event_bus.broadcast(
                    {
                        "type": "llm_start",
                        "provider": state.name,
                        "batch_size": len(segments),
                    }
                )

                start = time.time()
                raw = await client.chat_completion(messages)
                latency_ms = int((time.time() - start) * 1000)

                results = parse_batch_response(raw, len(segments))

                # JSON 解析完全失败：降级该批次
                if not results:
                    last_error = "parse_error"
                    logger.warning("通道 %s JSON 解析失败，降级", state.name)
                    continue

                await event_bus.broadcast(
                    {
                        "type": "llm_done",
                        "provider": state.name,
                        "latency_ms": latency_ms,
                    }
                )

                return (state.name, "ok", results)

            except httpx.HTTPStatusError as e:
                status_code = e.response.status_code
                if status_code == 429:
                    state.mark_cooldown(state.cooldown_429_sec)
                    next_state = self._pick_idle_state(
                        [s for s in available if s is not state and s.is_available]
                    )
                    if next_state:
                        await event_bus.broadcast(
                            {
                                "type": "provider_switch",
                                "from": state.name,
                                "to": next_state.name,
                                "reason": "429",
                            }
                        )
                    last_error = "429"
                    logger.warning(
                        "通道 %s 返回 429，冷却 %ds，切换至 %s",
                        state.name,
                        state.cooldown_429_sec,
                        next_state.name if next_state else "无",
                    )
                else:
                    state.mark_short_cooldown()
                    last_error = f"http_{status_code}"
                    logger.warning(
                        "通道 %s 返回 %d，短冷却 %ds", state.name, status_code, _SHORT_COOLDOWN_SEC
                    )
                continue

            except (httpx.TimeoutException, httpx.HTTPError) as e:
                state.mark_short_cooldown()
                last_error = "timeout"
                logger.warning(
                    "通道 %s 超时或网络错误: %s: %r", state.name, type(e).__name__, e
                )
                continue

            except Exception as e:
                last_error = "parse_error"
                logger.warning("通道 %s 响应解析失败: %s", state.name, e)
                continue

            finally:
                state.in_flight -= 1
                state.semaphore.release()

        logger.error("所有通道尝试均失败，llm_status=degraded，最后错误: %s", last_error)
        return ("", "degraded", [])

    async def close(self) -> None:
        """关闭所有 LLMClient。"""
        for state in self._states:
            if state._client is not None:
                await state._client.close()
                state._client = None
