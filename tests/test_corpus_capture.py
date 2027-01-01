"""语料捕获与通用语料导出测试（100% 离线，tmp_path 隔离）。

覆盖：旧库自动迁移、带原句词条收藏、纯存句收藏、导入导出完整性、
corpus_v1 通用导出与 since 增量过滤。
"""
from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bifrost.api.routes import RouterDeps, create_router
from bifrost.storage.user_repo import UserRepo


class _StubCacheRepo:
    def stats(self) -> dict[str, int]:
        return {"segments_cached": 0}

    def get_segment(self, text_hash: str, lang: str) -> dict[str, Any] | None:
        return None

    def set_segment(self, text_hash, lang, gist, words, provider) -> None:
        return None


class _StubLLMRouter:
    def __init__(self) -> None:
        self.active_providers: list[str] = ["p1"]

    async def analyze(self, lang: str, items: list[dict[str, str]]):
        return ("p1", "ok", [])

    async def close(self) -> None:
        return None


@pytest.fixture
def api(tmp_path: Path):
    repo = UserRepo(tmp_path / "user.db")
    deps = RouterDeps(
        user_repo=repo,
        cache_repo=_StubCacheRepo(),
        dict_repo=None,
        llm_router=_StubLLMRouter(),
    )
    app = FastAPI()
    app.include_router(create_router(deps))
    client = TestClient(app)
    yield client, repo
    repo.close()


def test_legacy_db_migrates_bookmark_columns(tmp_path: Path) -> None:
    """旧版 user.db 启动时自动 ALTER TABLE 补齐新列，并保留旧数据。"""
    path = tmp_path / "legacy_user.db"
    conn = sqlite3.connect(str(path))
    conn.execute(
        """
        CREATE TABLE bookmarks (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            lang        TEXT NOT NULL,
            term        TEXT NOT NULL,
            meaning     TEXT NOT NULL,
            note        TEXT DEFAULT '',
            context     TEXT DEFAULT '',
            source_host TEXT DEFAULT '',
            review_cnt  INTEGER DEFAULT 0,
            last_review INTEGER DEFAULT 0,
            created_at  INTEGER NOT NULL,
            UNIQUE (lang, term, context)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO bookmarks (lang, term, meaning, note, context, source_host, created_at)
        VALUES ('en', 'legacy', '旧义', '', 'legacy ctx', 'old.example.com', 123)
        """
    )
    conn.commit()
    conn.close()

    repo = UserRepo(path)
    try:
        cols = {
            row["name"]
            for row in repo.conn.execute("PRAGMA table_info(bookmarks)").fetchall()
        }
        expected = {
            "lemma",
            "capture_type",
            "sentence",
            "context",
            "gist_zh",
            "page_title",
            "source_url",
            "note",
            "source",
        }
        assert expected.issubset(cols)

        legacy = repo.get_bookmarks("en")
        assert len(legacy) == 1
        row = legacy[0]
        assert row["term"] == "legacy"
        assert row["lemma"] == ""
        assert row["capture_type"] == "word"
        assert row["sentence"] == ""
        assert row["context"] == "legacy ctx"
        assert row["gist_zh"] == ""
        assert row["page_title"] == ""
        assert row["source_url"] == ""
        assert row["source"] == ""

        # 迁移后可正常写入带原句的新收藏
        repo.add_bookmark(
            "en",
            "footgun",
            "坑己设计",
            capture_type="word",
            sentence="The abstraction is a maintenance footgun.",
            context="Context before. The abstraction is a maintenance footgun. Context after.",
            gist_zh="抽象层反而埋坑。",
            page_title="HN",
            source_url="https://news.ycombinator.com/item?id=1",
            source="dict",
        )
        assert len(repo.get_bookmarks("en")) == 2
    finally:
        repo.close()


def test_word_bookmark_carries_sentence_and_context(api) -> None:
    """带原句收藏：POST/GET 完整保留原句、上下文、大意与来源。"""
    client, _repo = api
    payload = {
        "lang": "en",
        "term": "footgun",
        "meaning": "坑己设计",
        "note": "埋坑给自己",
        "context": "We tried X. It became a maintenance footgun. Next sentence.",
        "source_host": "news.ycombinator.com",
        "capture_type": "word",
        "sentence": "It became a maintenance footgun.",
        "gist_zh": "抽象层反而埋坑。",
        "page_title": "Hacker News",
        "source_url": "https://news.ycombinator.com/item?id=1",
        "source": "dict",
    }
    resp = client.post("/api/bookmarks", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["id"] > 0

    listed = client.get("/api/bookmarks", params={"lang": "en"}).json()["bookmarks"]
    assert len(listed) == 1
    row = listed[0]
    for key in (
        "capture_type",
        "sentence",
        "context",
        "gist_zh",
        "page_title",
        "note",
        "source",
        "source_host",
    ):
        assert row[key] == payload[key]
    # source_url 入库前剥除 query / fragment
    assert row["source_url"] == "https://news.ycombinator.com/item"


def test_sentence_only_bookmark(api) -> None:
    """纯存句收藏：capture_type=sentence，不依赖词条释义也可完整入库。"""
    client, _repo = api
    sentence = "SQLite is a total no-brainer for read-heavy workloads."
    payload = {
        "lang": "en",
        "term": sentence,
        "lemma": "",
        "meaning": "",
        "note": "",
        "context": sentence + " Another sentence follows.",
        "source_host": "news.ycombinator.com",
        "capture_type": "sentence",
        "sentence": sentence,
        "gist_zh": "读多写少选 SQLite 闭眼上。",
        "page_title": "HN Thread",
        "source_url": "https://news.ycombinator.com/item?id=2",
        "source": "sentence",
    }
    resp = client.post("/api/bookmarks", json=payload)
    assert resp.status_code == 200
    assert resp.json()["ok"] is True

    row = client.get("/api/bookmarks", params={"lang": "en"}).json()["bookmarks"][0]
    assert row["capture_type"] == "sentence"
    assert row["term"] == sentence
    assert row["sentence"] == sentence
    assert row["meaning"] == ""
    assert row["gist_zh"] == payload["gist_zh"]
    assert row["page_title"] == "HN Thread"
    assert row["source_url"] == "https://news.ycombinator.com/item"
    assert row["source"] == "sentence"


def test_user_export_import_full_integrity(tmp_path: Path) -> None:
    """user.db 导出 JSON 包含全部新字段，导入新库后字段一字不差。"""
    src = UserRepo(tmp_path / "src.db")
    src.add_known_word("en", "shoehorn")
    src.add_bookmark(
        "en",
        "footgun",
        "坑己设计",
        note="埋坑",
        context="prev. It became a maintenance footgun. next.",
        source_host="news.ycombinator.com",
        capture_type="word",
        sentence="It became a maintenance footgun.",
        gist_zh="抽象层反而埋坑。",
        page_title="HN",
        source_url="https://news.ycombinator.com/item?id=1",
        source="dict",
    )
    src.add_bookmark(
        "en",
        "A plain sentence.",
        "",
        context="A plain sentence. Following.",
        source_host="example.com",
        capture_type="sentence",
        sentence="A plain sentence.",
        gist_zh="一句大白话。",
        page_title="Example",
        source_url="https://example.com/post",
        source="sentence",
    )
    exported = src.export_json()
    src.close()

    bm_by_term = {b["term"]: b for b in exported["bookmarks"]}
    assert len(bm_by_term) == 2
    for field in (
        "capture_type",
        "sentence",
        "context",
        "gist_zh",
        "page_title",
        "source_url",
        "note",
        "source",
    ):
        assert field in bm_by_term["footgun"]
        assert field in bm_by_term["A plain sentence."]

    dst = UserRepo(tmp_path / "dst.db")
    stats = dst.import_json(exported)
    assert stats["known_words_added"] == 1
    assert stats["bookmarks_added"] == 2
    imported = {b["term"]: b for b in dst.get_bookmarks("en")}
    tracked_fields = (
        "lang",
        "term",
        "lemma",
        "meaning",
        "capture_type",
        "sentence",
        "context",
        "gist_zh",
        "page_title",
        "source_url",
        "note",
        "source",
        "source_host",
        "review_cnt",
        "last_review",
        "created_at",
    )
    for term in ("footgun", "A plain sentence."):
        assert {k: imported[term][k] for k in tracked_fields} == {
            k: bm_by_term[term][k] for k in tracked_fields
        }
    dst.close()

    # 兼容旧版导出（缺少新字段）导入时自动补默认值
    legacy_dst = UserRepo(tmp_path / "legacy_dst.db")
    legacy_dst.import_json({
        "bookmarks": [
            {"lang": "en", "term": "oldword", "meaning": "旧义", "context": "old ctx"},
        ]
    })
    old_row = legacy_dst.get_bookmarks("en")[0]
    assert old_row["capture_type"] == "word"
    assert old_row["sentence"] == ""
    assert old_row["gist_zh"] == ""
    assert old_row["page_title"] == ""
    assert old_row["source_url"] == ""
    legacy_dst.close()


def test_user_export_api_includes_capture_fields(api) -> None:
    client, _repo = api
    client.post("/api/bookmarks", json={
        "lang": "en",
        "term": "once-in-a-blue-moon",
        "meaning": "千载难逢",
        "context": "It happens once-in-a-blue-moon. Rarely.",
        "capture_type": "word",
        "sentence": "It happens once-in-a-blue-moon.",
        "gist_zh": "这事极少发生。",
        "page_title": "T",
        "source_url": "https://example.com/a",
        "source": "llm",
    })
    resp = client.get("/api/user/export")
    assert resp.status_code == 200
    data = resp.json()
    item = data["bookmarks"][0]
    assert item["sentence"] == "It happens once-in-a-blue-moon."
    assert item["gist_zh"] == "这事极少发生。"
    assert item["page_title"] == "T"
    assert item["source_url"] == "https://example.com/a"
    assert "api_key" not in resp.text.lower()


def test_corpus_export_v1_schema_and_fingerprint(api) -> None:
    client, repo = api
    repo.add_known_word("en", "shoehorn")
    repo.add_bookmark(
        "en",
        "footgun",
        "坑己设计",
        context="It became a maintenance footgun. Next.",
        capture_type="word",
        sentence="It became a maintenance footgun.",
        gist_zh="抽象层反而埋坑。",
        page_title="HN",
        source_url="https://news.ycombinator.com/item?id=1",
        source="dict",
    )
    repo.add_bookmark(
        "en",
        "A plain sentence.",
        "",
        context="A plain sentence. Following.",
        capture_type="sentence",
        sentence="A plain sentence.",
        gist_zh="一句大白话。",
        page_title="Example",
        source_url="https://example.com/post",
        source="sentence",
    )

    resp = client.get("/api/corpus/export")
    assert resp.status_code == 200
    data = resp.json()
    assert data["schema_version"] == "1.0"
    assert data["producer"] == "bifrost"
    assert data["exported_at"].endswith("Z")
    assert len(data["items"]) == 2

    word_item = next(i for i in data["items"] if i["term"] == "footgun")
    expected_fp = hashlib.sha256(
        "en|word|footgun|it became a maintenance footgun.".encode("utf-8")
    ).hexdigest()[:16]
    assert word_item["fingerprint"] == expected_fp
    assert len(word_item["fingerprint"]) == 16
    assert word_item["capture_type"] == "word"
    assert word_item["lemma"] == "footgun"
    assert word_item["sentence"] == "It became a maintenance footgun."
    assert word_item["context"].startswith("It became a maintenance footgun.")
    assert word_item["translation_zh"] == "坑己设计"
    assert word_item["hint"] == ""
    assert word_item["provenance"]["source"] == "dict"
    assert word_item["provenance"]["page_title"] == "HN"
    assert word_item["provenance"]["source_url"] == "https://news.ycombinator.com/item"

    sentence_item = next(i for i in data["items"] if i["capture_type"] == "sentence")
    expected_sentence_fp = hashlib.sha256(
        "en|sentence||a plain sentence.".encode("utf-8")
    ).hexdigest()[:16]
    assert sentence_item["fingerprint"] == expected_sentence_fp
    assert sentence_item["lemma"] == ""
    assert sentence_item["term"] == "A plain sentence."
    assert sentence_item["translation_zh"] == "一句大白话。"
    assert sentence_item["provenance"]["source"] == "sentence"

    assert data["known_lemmas"] == [
        {"lang": "en", "lemma": "shoehorn", "created_at": data["known_lemmas"][0]["created_at"]}
    ]


def test_corpus_fingerprint_normalization_is_deterministic() -> None:
    """指纹死公式：空白折叠 + 去首尾 + 小写，且结果确定可复现。"""
    fp = UserRepo.corpus_fingerprint(
        "en", "word", "footgun", "It became a maintenance footgun."
    )
    raw = "en|word|footgun|it became a maintenance footgun."
    assert fp == hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    # 大小写 / 多空白 / 换行完全等价
    assert fp == UserRepo.corpus_fingerprint(
        " EN ", " Word ", "  FootGun  ", " It   became\na   maintenance   footgun. "
    )
    assert fp != UserRepo.corpus_fingerprint(
        "en", "word", "footgun", "It became a maintenance footgun"
    )
    # 纯存句收藏 lemma 固定为空串
    assert UserRepo.corpus_fingerprint(
        "en", "sentence", "", "A plain sentence."
    ) == hashlib.sha256(
        "en|sentence||a plain sentence.".encode("utf-8")
    ).hexdigest()[:16]


def test_corpus_export_since_incremental(api) -> None:
    client, repo = api
    repo.add_known_word("en", "oldlemma")
    repo.add_known_word("en", "newlemma")
    repo.add_bookmark(
        "en", "oldterm", "旧义", context="old", capture_type="word",
        sentence="Old sentence.",
    )
    repo.add_bookmark(
        "en", "newterm", "新义", context="new", capture_type="word",
        sentence="New sentence.",
    )
    # 精确控制 created_at（毫秒）以验证 since 增量边界
    repo.conn.execute(
        "UPDATE bookmarks SET created_at=100000 WHERE term='oldterm'"
    )
    repo.conn.execute(
        "UPDATE bookmarks SET created_at=200000 WHERE term='newterm'"
    )
    repo.conn.execute("UPDATE known_words SET created_at=100000 WHERE lemma='oldlemma'")
    repo.conn.execute("UPDATE known_words SET created_at=200000 WHERE lemma='newlemma'")
    repo.conn.commit()

    resp = client.get(
        "/api/corpus/export", params={"since": "1970-01-01T00:01:50Z"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert [i["lemma"] for i in data["items"]] == ["newterm"]
    assert [k["lemma"] for k in data["known_lemmas"]] == ["newlemma"]
    assert data["since"] == "1970-01-01T00:01:50Z"

    # 非法时间戳返回 400
    bad = client.get("/api/corpus/export", params={"since": "not-a-timestamp"})
    assert bad.status_code == 400
