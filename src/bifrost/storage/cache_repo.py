"""cache.db 仓储：段落级 LLM 分析缓存。

可再生缓存库：删除后不影响用户资产，可自动重建。
所有业务表包含 lang 字段以支持多语言。
"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Any


class CacheRepo:
    """cache.db 读写仓储。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS segment_cache (
                text_hash   TEXT NOT NULL,
                lang        TEXT NOT NULL,
                gist        TEXT NOT NULL,
                words_json  TEXT NOT NULL,
                provider    TEXT NOT NULL,
                created_at  INTEGER NOT NULL,
                PRIMARY KEY (text_hash, lang)
            )
            """
        )
        self.conn.commit()

    # ---- 段落缓存 ----------------------------------------------------------
    def get_segment(self, text_hash: str, lang: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT gist, words_json, provider FROM segment_cache WHERE text_hash=? AND lang=?",
            (text_hash, lang),
        ).fetchone()
        if row is None:
            return None
        try:
            words = json.loads(row["words_json"])
        except (json.JSONDecodeError, TypeError):
            words = []
        return {
            "gist": row["gist"],
            "words": words,
            "provider": row["provider"],
        }

    def set_segment(
        self,
        text_hash: str,
        lang: str,
        gist: str,
        words: list[list[str]],
        provider: str,
    ) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO segment_cache
                (text_hash, lang, gist, words_json, provider, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (text_hash, lang, gist, json.dumps(words, ensure_ascii=False), provider, int(time.time())),
        )
        self.conn.commit()

    # ---- 统计 --------------------------------------------------------------
    def stats(self) -> dict[str, int]:
        seg_count = self.conn.execute("SELECT COUNT(*) AS c FROM segment_cache").fetchone()["c"]
        return {"segments_cached": seg_count}

    def close(self) -> None:
        self.conn.close()
