"""Odin（Huginn）协同路由测试：开关、优先路由、断线静默降级与冷却。

100% 离线运行，使用 FakeLLMClient 模拟 Huginn 与本地通道，严禁真实网络请求。
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bifrost.api.routes import RouterDeps, create_router
from bifrost.config import load_config, reset_config
from bifrost.llm.router import LLMRouter
from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.user_repo import UserRepo


class FakeResponse:
    def __init__(self, status_code: int) -> None:
        self.status_code = status_code


class FakeLLMClient:
    """Fake LLM 客户端：可模拟正常响应或任意网络异常。"""

    def __init__(self, response: str = "", exc: Exception | None = None) -> None:
        self.response = response
        self.exc = exc
        self.call_count = 0

    async def chat_completion(self, messages: list[dict[str, str]]) -> str:
        self.call_count += 1
        if self.exc is not None:
            raise self.exc
        return self.response

    async def close(self) -> None:
        pass


_LOCAL_PROVIDER = {
    "name": "p1",
    "enabled": True,
    "priority": 10,
    "base_url": "http://local/v1",
    "api_key": "k",
    "model": "m",
    "proxy": "",
    "max_concurrency": 2,
    "cooldown_429_sec": 60,
}

_ODIN_CFG = {
    "enabled": True,
    "base_url": "http://huginn.local/v1",
    "api_key": "",
    "model": "bifrost-huginn",
    "timeout_seconds": 2.0,
    "cooldown_seconds": 30.0,
}


def _make_router(
    monkeypatch: pytest.MonkeyPatch,
    odin_client: FakeLLMClient,
    local_client: FakeLLMClient,
    odin_cfg: dict[str, Any] | None = None,
) -> LLMRouter:
    router = LLMRouter(
        [dict(_LOCAL_PROVIDER)],
        odin=_ODIN_CFG if odin_cfg is None else odin_cfg,
    )

    async def fake_odin() -> FakeLLMClient:
        return odin_client

    async def fake_local(state: Any) -> FakeLLMClient:
        return local_client

    monkeypatch.setattr(router, "_ensure_odin_client", fake_odin)
    monkeypatch.setattr(router, "_ensure_client", fake_local)
    return router


# ---- 配置解析 -------------------------------------------------------------
def test_load_config_parses_odin_block(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "providers.yaml"
    cfg_path.write_text(
        yaml.safe_dump(
            {
                "server": {"host": "127.0.0.1", "port": 18420},
                "providers": [],
                "odin": {
                    "enabled": True,
                    "base_url": " http://127.0.0.1:18421/v1 ",
                    "api_key": "  ",
                    "model": "bifrost-huginn",
                    "timeout_seconds": 3.0,
                    "cooldown_seconds": 45.0,
                },
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("BIFROST_CONFIG", str(cfg_path))
    try:
        cfg = load_config()
        assert cfg.odin.enabled is True
        assert cfg.odin.base_url == "http://127.0.0.1:18421/v1"
        assert cfg.odin.api_key == ""
        assert cfg.odin.model == "bifrost-huginn"
        assert cfg.odin.timeout_seconds == 3.0
        assert cfg.odin.cooldown_seconds == 45.0
    finally:
        reset_config()


# ---- 场景 1：开关关闭，跳过 Huginn 直走本地通道 ---------------------------
@pytest.mark.asyncio
async def test_odin_disabled_skips_huginn(monkeypatch: pytest.MonkeyPatch) -> None:
    odin_client = FakeLLMClient(response='[{"i":0,"g":"huginn","w":[]}]')
    local_client = FakeLLMClient(response='[{"i":0,"g":"local","w":[]}]')
    router = _make_router(monkeypatch, odin_client, local_client)
    router.set_odin_collab_enabled(False)

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert provider == "p1"
    assert status == "ok"
    assert results[0]["g"] == "local"
    assert odin_client.call_count == 0
    assert local_client.call_count == 1
    assert router.mode == "standalone"


# ---- 场景 2：开关打开且 Huginn 正常，优先走 Huginn ------------------------
@pytest.mark.asyncio
async def test_odin_enabled_prefers_huginn(monkeypatch: pytest.MonkeyPatch) -> None:
    odin_client = FakeLLMClient(response='[{"i":0,"g":"from huginn","w":[]}]')
    local_client = FakeLLMClient(response='[{"i":0,"g":"local","w":[]}]')
    router = _make_router(monkeypatch, odin_client, local_client)
    router.set_odin_collab_enabled(True)

    assert router.mode == "odin_collab"
    assert router.odin_available is True
    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert provider == "huginn"
    assert status == "ok"
    assert results[0]["g"] == "from huginn"
    assert odin_client.call_count == 1
    assert local_client.call_count == 0


# ---- 场景 3：Huginn 不可达/超时/5xx，静默降级并冷却 ----------------------
@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc",
    [
        httpx.ConnectError("connection refused"),
        httpx.ReadTimeout("read timeout"),
        httpx.HTTPStatusError(
            "429",
            request=httpx.Request("POST", "http://huginn.local/v1/chat/completions"),
            response=FakeResponse(429),
        ),
    ],
)
async def test_odin_failure_degrades_and_cools_down(
    monkeypatch: pytest.MonkeyPatch, exc: Exception
) -> None:
    odin_client = FakeLLMClient(exc=exc)
    local_client = FakeLLMClient(response='[{"i":0,"g":"local ok","w":[]}]')
    router = _make_router(monkeypatch, odin_client, local_client)
    router.set_odin_collab_enabled(True)

    provider, status, results = await router.analyze("en", [{"text": "hello world test"}])
    assert provider == "p1"
    assert status == "ok"
    assert results[0]["g"] == "local ok"
    assert odin_client.call_count == 1

    # 已施加短暂冷却
    assert router._odin.cooldown_until > time.time()
    assert router.odin_available is False
    assert router.mode == "standalone"

    # 冷却期内再次请求：不再等待 Huginn，直接走本地通道
    provider2, status2, results2 = await router.analyze("en", [{"text": "another paragraph"}])
    assert provider2 == "p1"
    assert status2 == "ok"
    assert results2[0]["g"] == "local ok"
    assert odin_client.call_count == 1
    assert local_client.call_count == 2


# ---- 运行时开关与 health 模式字段 -----------------------------------------
def test_settings_toggle_odin_runtime_and_health(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    odin_client = FakeLLMClient(response='[{"i":0,"g":"from huginn","w":[]}]')
    local_client = FakeLLMClient(response='[{"i":0,"g":"local","w":[]}]')
    router = _make_router(monkeypatch, odin_client, local_client)
    user_repo = UserRepo(tmp_path / "user.db")
    cache_repo = CacheRepo(tmp_path / "cache.db")

    deps = RouterDeps(user_repo, cache_repo, None, router)  # type: ignore[arg-type]
    app = FastAPI()
    app.include_router(create_router(deps))
    client = TestClient(app)

    # 默认关闭：独立通道模式
    health = client.get("/api/health").json()
    assert health["mode"] == "standalone"
    assert health["odin_available"] is True

    # 运行时打开（无需重启）并持久化到 user.db
    resp = client.patch("/api/settings", json={"odin_collab_enabled": True})
    assert resp.status_code == 200
    assert resp.json()["settings"]["odin_collab_enabled"] == "true"
    assert user_repo.get_setting("odin_collab_enabled") == "true"
    assert router.mode == "odin_collab"
    assert client.get("/api/health").json()["mode"] == "odin_collab"

    # 紧接着的 LLM 批次应优先走 Huginn
    llm_resp = client.post(
        "/api/analyze/llm", json={"lang": "en", "items": [{"id": "0", "text": "hello world test"}]}
    )
    assert llm_resp.json()["provider"] == "huginn"
    assert odin_client.call_count == 1

    # 运行时关闭：立即回到独立通道
    resp = client.patch("/api/settings", json={"odin_collab_enabled": False})
    assert resp.json()["settings"]["odin_collab_enabled"] == "false"
    assert router.mode == "standalone"
    assert client.get("/api/settings").json()["settings"]["odin_collab_enabled"] == "false"


def test_health_reports_odin_unavailable_when_not_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    odin_client = FakeLLMClient()
    local_client = FakeLLMClient()
    router = _make_router(monkeypatch, odin_client, local_client, odin_cfg={})
    user_repo = UserRepo(tmp_path / "user.db")
    cache_repo = CacheRepo(tmp_path / "cache.db")
    deps = RouterDeps(user_repo, cache_repo, None, router)  # type: ignore[arg-type]
    app = FastAPI()
    app.include_router(create_router(deps))
    client = TestClient(app)
    router.set_odin_collab_enabled(True)

    health = client.get("/api/health").json()
    assert health["mode"] == "standalone"
    assert health["odin_available"] is False
