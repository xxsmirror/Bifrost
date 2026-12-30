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
        max_tokens: int = 4096,
        extra_body: dict[str, Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.proxy = proxy
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.extra_body = dict(extra_body) if extra_body else {}
        # 代理配置：空字符串表示直连
        proxy_url = proxy if proxy else None
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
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
            "max_tokens": self.max_tokens,
        }
        payload.update(self.extra_body)
        resp = await self._client.post("/chat/completions", json=payload)
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") if isinstance(data, dict) else None
        content = None
        finish_reason = None
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            finish_reason = choices[0].get("finish_reason")
            message = choices[0].get("message")
            if isinstance(message, dict):
                content = message.get("content")
        if not content:
            if finish_reason == "length":
                logger.warning(
                    "LLM 思考过程耗尽 max_tokens，未产出正文（status=%s，finish_reason=%s），原始响应: %s",
                    resp.status_code,
                    finish_reason,
                    resp.text[:300],
                )
            else:
                logger.warning(
                    "LLM 响应缺少 choices/content，status=%s，finish_reason=%s，原始响应: %s",
                    resp.status_code,
                    finish_reason,
                    resp.text[:300],
                )
            raise ValueError("LLM 响应缺少 choices 或 content 字段")
        return content

    async def close(self) -> None:
        await self._client.aclose()
