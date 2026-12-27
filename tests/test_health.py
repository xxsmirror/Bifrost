"""Slice 0 验收测试：GET /api/health 返回 200 及版本信息（100% 离线运行）。"""
from fastapi.testclient import TestClient

from bifrost import __version__
from bifrost.config import reset_config
from bifrost.main import app

client = TestClient(app)


def test_health_returns_ok() -> None:
    reset_config()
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


def test_health_content_type() -> None:
    reset_config()
    resp = client.get("/api/health")
    assert resp.headers["content-type"].startswith("application/json")
