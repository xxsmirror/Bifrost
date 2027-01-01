"""审计收口回归测试：数据契约、安全过滤、WebSocket 鉴权、导入事务与配置保护。

100% 离线运行，全部使用 tmp_path 隔离。
"""
from __future__ import annotations

import asyncio
import sqlite3
import time
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi import FastAPI, WebSocketDisconnect
from fastapi.testclient import TestClient

from bifrost import __version__
from bifrost.api.routes import RouterDeps, create_router
from bifrost.config import load_config, reset_config, validate_server_host
from bifrost.events import EventBus
from bifrost.llm.prompts import parse_batch_response
from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.dict_repo import DictRepo
from bifrost.storage.user_repo import UserRepo


class _ScriptedLLMRouter:
    """可编排响应的离线假路由器。"""

    active_providers: list[str] = ["p1"]

    def __init__(self, results: list[dict[str, Any]] | None = None) -> None:
        self.results = results if results is not None else [
            {"i": 1, "g": "大意", "w": [["footgun", "坑己设计", "黑话"], ["shoehorn", "硬塞进", ""]]}
        ]
        self.calls = 0

    async def analyze(self, lang: str, segments: list[dict[str, str]]):
        self.calls += 1
        return ("p1", "ok", self.results)

    async def close(self) -> None:
        return None


def _make_app_client(
    tmp_path: Path,
    router: _ScriptedLLMRouter | None = None,
) -> tuple[TestClient, UserRepo, CacheRepo, RouterDeps]:
    repo = UserRepo(tmp_path / "user.db")
    cache = CacheRepo(tmp_path / "cache.db")
    deps = RouterDeps(
        user_repo=repo,
        cache_repo=cache,
        dict_repo=None,  # type: ignore[arg-type]
        llm_router=(router or _ScriptedLLMRouter()),  # type: ignore[arg-type]
    )
    app = FastAPI()
    app.include_router(create_router(deps))
    return TestClient(app), repo, cache, deps


# ---- 1. bookmarks 持久化 lemma 与 corpus_v1 导出真实 lemma -------------------
def test_bookmark_persists_lemma_and_corpus_export_uses_it(tmp_path: Path) -> None:
    client, repo, cache, _deps = _make_app_client(tmp_path)
    try:
        resp = client.post("/api/bookmarks", json={
            "lang": "en",
            "term": "Shoehorned",
            "lemma": "shoehorn",
            "meaning": "硬塞",
            "context": "ctx1",
            "capture_type": "word",
            "sentence": "They shoehorned it in.",
            "source_url": "https://news.ycombinator.com/item?id=42&token=secret#frag",
        })
        assert resp.status_code == 200
        row = client.get("/api/bookmarks", params={"lang": "en"}).json()["bookmarks"][0]
        assert row["lemma"] == "shoehorn"
        assert row["source_url"] == "https://news.ycombinator.com/item"

        # 纯存句收藏：即使请求传入 lemma 也固定存空串
        repo.add_bookmark(
            "en", "A plain sentence.", "", lemma="ignored", context="ctx2",
            capture_type="sentence", sentence="A plain sentence.",
        )
        # 旧记录 lemma 为空：导出时回退 term.lower()
        repo.add_bookmark(
            "en", "LegacyTerm", "旧义", context="ctx3",
            capture_type="word", sentence="LegacyTerm appears.",
        )
        repo.conn.execute("UPDATE bookmarks SET lemma='' WHERE term='LegacyTerm'")
        repo.conn.commit()

        data = repo.export_corpus()
        by_term = {item["term"]: item for item in data["items"]}
        assert by_term["Shoehorned"]["lemma"] == "shoehorn"
        assert by_term["Shoehorned"]["fingerprint"] == UserRepo.corpus_fingerprint(
            "en", "word", "shoehorn", "They shoehorned it in."
        )
        assert by_term["LegacyTerm"]["lemma"] == "legacyterm"
        assert by_term["A plain sentence."]["lemma"] == ""
    finally:
        cache.close()
        repo.close()


# ---- 2. known_words 在缓存命中与 LLM 返回路径均被过滤 ----------------------
def test_known_words_filtered_on_cache_hit_and_llm(tmp_path: Path) -> None:
    router = _ScriptedLLMRouter([
        {
            "i": 1,
            "g": "段落大意",
            "w": [["footgun", "坑己设计", "黑话"], ["ShoeHorn", "硬塞进", ""]],
        }
    ])
    client, repo, cache, _deps = _make_app_client(tmp_path, router)
    try:
        text = "This segment mentions a footgun and a shoehorn clearly."
        llm1 = client.post("/api/analyze/llm", json={
            "lang": "en", "items": [{"id": "p1", "text": text}],
        }).json()
        assert llm1["llm_status"] == "ok"
        assert len(llm1["results"][0]["words"]) == 2

        repo.add_known_word("en", "footgun")
        repo.add_known_word("en", "shoehorn")

        health_before = client.get("/api/health").json()
        assert health_before["version"] == __version__
        assert health_before["stats"] == {"cache_hits": 0, "llm_calls": 1}

        local = client.post("/api/analyze/local", json={
            "lang": "en", "difficulty": "L2",
            "items": [{"id": "p1", "text": text}],
        }).json()["results"][0]
        assert local["cache_hit"] is True
        assert local["words"] == []

        health_after_local = client.get("/api/health").json()
        assert health_after_local["stats"]["cache_hits"] == 1

        llm2 = client.post("/api/analyze/llm", json={
            "lang": "en", "items": [{"id": "p1", "text": text}],
        }).json()
        assert llm2["results"][0]["words"] == []
        assert client.get("/api/health").json()["stats"]["llm_calls"] == 2
    finally:
        cache.close()
        repo.close()


# ---- 3. /api/analyze/llm 字符串 id 映射与模型输出归一化 --------------------
@pytest.mark.parametrize(
    "raw_results,expected_gists",
    [
        (
            [
                {"i": "1", "g": "G1", "w": [["alpha", "甲", ""]]},
                {"i": 2, "g": "G2", "w": [["beta", "乙", "黑话"]]},
            ],
            ["G1", "G2"],
        ),
        (
            [
                {"i": "0", "g": "G1", "w": []},
                {"i": 1, "g": "G2", "w": []},
            ],
            ["G1", "G2"],
        ),
    ],
)
def test_llm_maps_non_numeric_ids_and_string_indices(
    tmp_path: Path, raw_results: list[dict[str, Any]], expected_gists: list[str]
) -> None:
    router = _ScriptedLLMRouter(raw_results)
    client, repo, cache, _deps = _make_app_client(tmp_path, router)
    try:
        resp = client.post("/api/analyze/llm", json={
            "lang": "en",
            "items": [
                {"id": "para-A", "text": "first paragraph text"},
                {"id": "para-B", "text": "second paragraph text"},
            ],
        })
        assert resp.status_code == 200
        results = resp.json()["results"]
        assert [r["id"] for r in results] == ["para-A", "para-B"]
        assert [r["gist"] for r in results] == expected_gists
        if expected_gists == ["G1", "G2"] and raw_results[0]["w"]:
            assert results[0]["words"] == [["alpha", "甲", ""]]
            assert results[1]["words"] == [["beta", "乙", "黑话"]]
    finally:
        cache.close()
        repo.close()


def test_parse_batch_response_normalizes_and_validates_types() -> None:
    raw = (
        '[{"i":"1","g":"大意","w":["bad", ["ok","好","注"], ["", "空"], ["nozh", 3]]},'
        ' {"i":"not-a-number","g":"x","w":[]},'
        ' {"i":0,"g":123,"w":[]}]'
    )
    parsed = parse_batch_response(raw, 2)
    assert len(parsed) == 2
    assert parsed[0] == {"i": 1, "g": "大意", "w": [["ok", "好", "注"]]}
    assert parsed[1] == {"i": 0, "g": "", "w": []}


def test_analyze_llm_batch_size_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("bifrost.api.routes._max_items_per_batch", lambda: 2)
    client, repo, cache, _deps = _make_app_client(tmp_path)
    try:
        resp = client.post("/api/analyze/llm", json={
            "lang": "en",
            "items": [{"id": f"p{i}", "text": f"text {i}"} for i in range(3)],
        })
        assert resp.status_code == 400
    finally:
        cache.close()
        repo.close()


# ---- 4. WebSocket 鉴权与慢客户端不阻塞广播 --------------------------------
def test_ws_events_origin_auth(tmp_path: Path) -> None:
    client, repo, cache, _deps = _make_app_client(tmp_path)
    try:
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect(
                "/ws/events", headers={"origin": "https://evil.example"}
            ) as ws:
                ws.receive_text()

        with client.websocket_connect("/ws/events") as ws:
            assert ws is not None
        with client.websocket_connect(
            "/ws/events", headers={"origin": "chrome-extension://abcdef"}
        ) as ws:
            assert ws is not None
        with client.websocket_connect(
            "/ws/events", headers={"origin": "edge-extension://abcdef"}
        ) as ws:
            assert ws is not None
    finally:
        cache.close()
        repo.close()


class _SlowWS:
    def __init__(self) -> None:
        self.accepted = False

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, data: dict[str, Any]) -> None:
        await asyncio.sleep(5)


class _FastWS:
    def __init__(self) -> None:
        self.messages: list[dict[str, Any]] = []

    async def accept(self) -> None:
        return None

    async def send_json(self, data: dict[str, Any]) -> None:
        self.messages.append(data)


@pytest.mark.asyncio
async def test_broadcast_slow_subscriber_timeout_does_not_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("bifrost.events._SEND_TIMEOUT", 0.05)
    bus = EventBus()
    slow = _SlowWS()
    fast = _FastWS()
    await bus.subscribe(slow)  # type: ignore[arg-type]
    await bus.subscribe(fast)  # type: ignore[arg-type]

    start = time.monotonic()
    await bus.broadcast({"type": "ping"})
    elapsed = time.monotonic() - start

    assert elapsed < 1.0
    assert fast.messages == [{"type": "ping"}]
    assert slow not in bus._subscribers  # type: ignore[operator]
    assert fast in bus._subscribers  # type: ignore[operator]


# ---- 5. import_json 校验、布尔设置转字符串与事务回滚 -----------------------
def test_import_json_rejects_bad_data_with_400(tmp_path: Path) -> None:
    client, repo, cache, _deps = _make_app_client(tmp_path)
    try:
        resp = client.post("/api/user/import", json={
            "known_words": [{"lang": "en", "lemma": "ok"}, {"lang": "en"}],
        })
        assert resp.status_code == 400
        assert repo.get_known_words("en") == set()

        resp2 = client.post("/api/user/import", json={
            "bookmarks": [{"lang": "en", "term": "x", "capture_type": "bad"}],
        })
        assert resp2.status_code == 400
    finally:
        cache.close()
        repo.close()


def test_import_json_converts_boolean_settings_to_strings(tmp_path: Path) -> None:
    repo = UserRepo(tmp_path / "user.db")
    try:
        repo.import_json({
            "settings": {"flag_on": True, "flag_off": False, "num": 1},
        })
        assert repo.get_setting("flag_on") == "true"
        assert repo.get_setting("flag_off") == "false"
        assert repo.get_setting("num") == "1"
        assert all(isinstance(v, str) for v in repo.get_all_settings().values())
    finally:
        repo.close()


def test_import_json_rolls_back_on_mid_transaction_error(tmp_path: Path) -> None:
    repo = UserRepo(tmp_path / "user.db")
    try:
        repo.conn.execute(
            """
            CREATE TRIGGER fail_boom BEFORE INSERT ON bookmarks
            WHEN NEW.term = 'boom'
            BEGIN
                SELECT RAISE(ABORT, 'boom');
            END;
            """
        )
        repo.conn.commit()
        with pytest.raises(Exception):
            repo.import_json({
                "known_words": [{"lang": "en", "lemma": "rollbackword"}],
                "bookmarks": [{"lang": "en", "term": "boom"}],
            })
        assert repo.get_known_words("en") == set()
        assert repo.get_bookmarks("en") == []
    finally:
        repo.close()


def test_settings_update_enum_validation(tmp_path: Path) -> None:
    client, repo, cache, _deps = _make_app_client(tmp_path)
    try:
        assert client.patch("/api/settings", json={"difficulty": "L9"}).status_code == 422
        assert client.patch("/api/settings", json={"gist_mode": "bad"}).status_code == 422
        ok = client.patch("/api/settings", json={"difficulty": "L3", "gist_mode": "hide"})
        assert ok.status_code == 200
        assert ok.json()["settings"] == {"difficulty": "L3", "gist_mode": "hide"}
    finally:
        cache.close()
        repo.close()


# ---- 6. source_url 脱敏、非回环 host 保护与配置布尔解析 -------------------
def test_source_url_sanitization() -> None:
    assert UserRepo.sanitize_source_url(
        "https://example.com/a/b?token=1#frag"
    ) == "https://example.com/a/b"
    assert UserRepo.sanitize_source_url("https://example.com/a?x=1") == "https://example.com/a"
    assert UserRepo.sanitize_source_url("https://example.com") == "https://example.com"
    assert UserRepo.sanitize_source_url("") == ""


def _write_cfg(tmp_path: Path, data: dict[str, Any]) -> Path:
    path = tmp_path / "providers.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


def test_non_loopback_host_blocked_by_default_and_env_allows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = _write_cfg(tmp_path, {"server": {"host": "0.0.0.0"}, "providers": []})
    monkeypatch.setenv("BIFROST_CONFIG", str(cfg_path))
    monkeypatch.delenv("BIFROST_ALLOW_NON_LOOPBACK", raising=False)
    reset_config()
    try:
        with pytest.raises(ValueError):
            load_config()
        with pytest.raises(ValueError):
            validate_server_host("192.168.1.10")
        assert validate_server_host("127.0.0.1") == "127.0.0.1"
        assert validate_server_host("localhost") == "localhost"
        assert validate_server_host("::1") == "::1"

        monkeypatch.setenv("BIFROST_ALLOW_NON_LOOPBACK", "1")
        cfg = load_config()
        assert cfg.server.host == "0.0.0.0"
    finally:
        reset_config()


def test_config_parses_string_false_booleans(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_path = _write_cfg(
        tmp_path,
        {
            "server": {"host": "127.0.0.1"},
            "providers": [{"name": "p1", "enabled": "false", "base_url": "http://x"}],
            "odin": {"enabled": "false", "base_url": "http://h"},
        },
    )
    monkeypatch.setenv("BIFROST_CONFIG", str(cfg_path))
    reset_config()
    try:
        cfg = load_config()
        assert cfg.odin.enabled is False
        assert cfg.providers[0]["enabled"] is False
    finally:
        reset_config()


def test_dict_repo_handles_space_and_hash_in_path(tmp_path: Path) -> None:
    folder = tmp_path / "dict dir#1"
    folder.mkdir()
    path = folder / "my dict.db"
    conn = sqlite3.connect(str(path))
    DictRepo.ensure_schema(conn)
    conn.execute(
        "INSERT INTO dict_en VALUES ('hello', '', '你好', '你好', 10, 10, '')"
    )
    conn.commit()
    conn.close()

    repo = DictRepo(path)
    try:
        result = repo.lookup(["hello"])
        assert "hello" in result
        assert result["hello"]["short_zh"] == "你好"
    finally:
        repo.close()
