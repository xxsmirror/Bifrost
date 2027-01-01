"""API 路由测试：health、analyze、words、bookmarks、settings、import/export。

100% 离线运行，使用 mock deps，严禁真实网络请求与真实数据库。
"""
from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bifrost.api.routes import RouterDeps, create_router


class MockUserRepo:
    """Mock UserRepo。"""

    def __init__(self) -> None:
        self._known: set[str] = set()
        self._settings: dict[str, str] = {"difficulty": "L2", "gist_mode": "subtle"}
        self._bookmarks: list[dict[str, Any]] = []

    def get_known_words(self, lang: str) -> set[str]:
        return self._known

    def add_known_word(self, lang: str, lemma: str) -> None:
        self._known.add(lemma.lower())

    def remove_known_word(self, lang: str, lemma: str) -> None:
        self._known.discard(lemma.lower())

    def get_setting(self, key: str) -> str | None:
        return self._settings.get(key)

    def set_setting(self, key: str, value: str) -> None:
        self._settings[key] = value

    def get_all_settings(self) -> dict[str, str]:
        return self._settings

    def add_bookmark(
        self,
        lang,
        term,
        meaning="",
        note="",
        context="",
        source_host="",
        capture_type="word",
        sentence="",
        gist_zh="",
        page_title="",
        source_url="",
        source="",
        lemma="",
    ) -> int:
        self._bookmarks.append({
            "lang": lang,
            "term": term,
            "lemma": lemma,
            "meaning": meaning,
            "note": note,
            "context": context,
            "source_host": source_host,
            "capture_type": capture_type,
            "sentence": sentence,
            "gist_zh": gist_zh,
            "page_title": page_title,
            "source_url": source_url,
            "source": source,
        })
        return len(self._bookmarks)

    def get_bookmarks(self, lang: str | None = None) -> list[dict[str, Any]]:
        return self._bookmarks

    def get_random_bookmark(self, lang: str | None = None) -> dict[str, Any] | None:
        return self._bookmarks[0] if self._bookmarks else None

    def export_json(self) -> dict[str, Any]:
        return {"version": "0.1.0", "known_words": [], "bookmarks": [], "settings": self._settings}

    def import_json(self, data: dict[str, Any]) -> dict[str, int]:
        return {"known_words_added": 0, "bookmarks_added": 0, "settings_updated": 0}


class MockCacheRepo:
    """Mock CacheRepo。"""

    def __init__(self) -> None:
        self._segments: dict[str, dict[str, Any]] = {}

    def get_segment(self, text_hash: str, lang: str) -> dict[str, Any] | None:
        return self._segments.get(text_hash)

    def set_segment(self, text_hash, lang, gist, words, provider) -> None:
        self._segments[text_hash] = {"gist": gist, "words": words, "provider": provider}

    def stats(self) -> dict[str, int]:
        return {"segments_cached": len(self._segments)}


class MockLLMRouter:
    """Mock LLMRouter。"""

    def __init__(self) -> None:
        self.active_providers: list[str] = ["p1", "p2"]

    async def analyze(self, lang, segments):
        return ("p1", "ok", [{"i": 0, "g": "mock gist", "w": [["test", "测试", ""]]}])

    async def close(self) -> None:
        pass


@pytest.fixture
def client() -> TestClient:
    """创建测试客户端。"""
    deps = RouterDeps(
        user_repo=MockUserRepo(),
        cache_repo=MockCacheRepo(),
        dict_repo=None,
        llm_router=MockLLMRouter(),
    )
    app = FastAPI()
    app.include_router(create_router(deps))
    return TestClient(app)


# ---- GET /api/health ----------------------------------------------------
def test_health(client: TestClient) -> None:
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["version"] == "0.1.0"
    assert isinstance(body["active_providers"], list)
    assert "stats" in body


# ---- POST /api/analyze/local --------------------------------------------
def test_analyze_local_skipped(client: TestClient) -> None:
    resp = client.post("/api/analyze/local", json={
        "lang": "en", "difficulty": "L2",
        "items": [{"id": "p1", "text": "This. +1"}],
    })
    assert resp.status_code == 200
    results = resp.json()["results"]
    assert results[0]["skipped"] is True


def test_analyze_local_cache_hit(client: TestClient) -> None:
    """先用 llm 阶段写入缓存，再用 local 阶段命中缓存。"""
    # 阶段二：写入缓存
    client.post("/api/analyze/llm", json={
        "lang": "en",
        "items": [{"id": "0", "text": "hello world test segment"}],
    })
    # 阶段一：应命中缓存
    resp = client.post("/api/analyze/local", json={
        "lang": "en", "difficulty": "L2",
        "items": [{"id": "p1", "text": "hello world test segment"}],
    })
    results = resp.json()["results"]
    assert results[0]["cache_hit"] is True


# ---- POST /api/analyze/llm ----------------------------------------------
def test_analyze_llm(client: TestClient) -> None:
    resp = client.post("/api/analyze/llm", json={
        "lang": "en",
        "items": [{"id": "0", "text": "hello world test"}],
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["llm_status"] == "ok"
    assert len(body["results"]) == 1


# ---- POST /api/words/known ----------------------------------------------
def test_add_known_word(client: TestClient) -> None:
    resp = client.post("/api/words/known", json={"lang": "en", "lemma": "shoehorn"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_remove_known_word(client: TestClient) -> None:
    client.post("/api/words/known", json={"lang": "en", "lemma": "shoehorn"})
    resp = client.request("DELETE", "/api/words/known", json={"lang": "en", "lemma": "shoehorn"})
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


# ---- POST /api/bookmarks ------------------------------------------------
def test_add_bookmark(client: TestClient) -> None:
    resp = client.post("/api/bookmarks", json={
        "lang": "en", "term": "footgun", "meaning": "坑己设计",
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True


def test_get_bookmarks(client: TestClient) -> None:
    client.post("/api/bookmarks", json={
        "lang": "en", "term": "footgun", "meaning": "坑己设计",
    })
    resp = client.get("/api/bookmarks")
    assert resp.status_code == 200
    assert len(resp.json()["bookmarks"]) == 1


def test_get_random_bookmark(client: TestClient) -> None:
    client.post("/api/bookmarks", json={
        "lang": "en", "term": "footgun", "meaning": "坑己设计",
    })
    resp = client.get("/api/bookmarks/random")
    assert resp.status_code == 200
    assert resp.json()["bookmark"] is not None


# ---- GET/PATCH /api/settings -------------------------------------------
def test_get_settings(client: TestClient) -> None:
    resp = client.get("/api/settings")
    assert resp.status_code == 200
    assert resp.json()["settings"]["difficulty"] == "L2"


def test_patch_settings(client: TestClient) -> None:
    resp = client.patch("/api/settings", json={"difficulty": "L3"})
    assert resp.status_code == 200
    assert resp.json()["settings"]["difficulty"] == "L3"


# ---- GET /api/user/export -----------------------------------------------
def test_export_user(client: TestClient) -> None:
    resp = client.get("/api/user/export")
    assert resp.status_code == 200
    assert "api_key" not in resp.text.lower()
    assert "YOUR_" not in resp.text


# ---- POST /api/user/import ----------------------------------------------
def test_import_user(client: TestClient) -> None:
    resp = client.post("/api/user/import", json={
        "known_words": [{"lang": "en", "lemma": "test", "created_at": 100}],
        "bookmarks": [],
        "settings": {},
    })
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
