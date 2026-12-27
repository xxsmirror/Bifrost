"""统一 OpenAI 兼容异步客户端（支持按通道独立代理）。

使用 httpx.AsyncClient，支持按通道配置独立 proxy。
"""
from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger("bifrost.llm.client")


class LLMClient:
    """OpenAI 兼容异步客户端，按通道独立代理。"""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        proxy: str = "",
        timeout: float = 8.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.proxy = proxy
        self.timeout = timeout
        # 代理配置：空字符串表示直连
        proxy_url = proxy if proxy else None
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            proxy=proxy_url,
            trust_env=False,   # 忽略系统 HTTP_PROXY/HTTPS_PROXY 环境变量，proxy="" 时真直连
            timeout=timeout,
        )

    async def chat_completion(self, messages: list[dict[str, str]]) -> dict[str, Any]:
        """调用 OpenAI 兼容 chat/completions 接口。"""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.3,
            "max_tokens": 1024,
        }
        resp = await self._client.post("/chat/completions", json=payload)
        resp.raise_for_status()
        data = resp.json()
        return data["choices"][0]["message"]["content"]

    async def close(self) -> None:
        await self._client.aclose()
