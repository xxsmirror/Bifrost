"""Slice 0 验收测试：GET /api/health 返回 200 及版本信息（100% 离线运行）。"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from bifrost import __version__
from bifrost.config import reset_config
from bifrost.main import create_app


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("BIFROST_DATA_DIR", str(tmp_path))
    reset_config()
    return TestClient(create_app())


def test_health_returns_ok(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == __version__
    assert body["difficulty"] == "L2"
    assert isinstance(body["active_providers"], list)
    assert "stats" in body
    assert "cache_hits" in body["stats"]
    assert "llm_calls" in body["stats"]


def test_health_content_type(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.headers["content-type"].startswith("application/json")
