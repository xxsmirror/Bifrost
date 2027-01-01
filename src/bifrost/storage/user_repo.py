"""user.db 仓储：个人核心资产（已掌握词、收藏夹、偏好设置）。

可便携导出：仅导出学习资产与界面偏好，严禁包含 API Key。
导入执行 INSERT OR IGNORE 智能合并（保留已有 + 合并新增）。
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

DEFAULT_SETTINGS = {
    "difficulty": "L2",
    "gist_mode": "subtle",
    "odin_collab_enabled": "false",
}

# 旧库 bookmarks 表缺失列自动补齐（SQLite ALTER TABLE）
_BOOKMARK_MIGRATION_COLUMNS: dict[str, str] = {
    "lemma": "TEXT NOT NULL DEFAULT ''",
    "note": "TEXT NOT NULL DEFAULT ''",
    "context": "TEXT NOT NULL DEFAULT ''",
    "source_host": "TEXT NOT NULL DEFAULT ''",
    "review_cnt": "INTEGER NOT NULL DEFAULT 0",
    "last_review": "INTEGER NOT NULL DEFAULT 0",
    "capture_type": "TEXT NOT NULL DEFAULT 'word'",
    "sentence": "TEXT NOT NULL DEFAULT ''",
    "gist_zh": "TEXT NOT NULL DEFAULT ''",
    "page_title": "TEXT NOT NULL DEFAULT ''",
    "source_url": "TEXT NOT NULL DEFAULT ''",
    "source": "TEXT NOT NULL DEFAULT ''",
}

_BOOKMARK_STRING_FIELDS = (
    "lemma",
    "meaning",
    "note",
    "context",
    "source_host",
    "sentence",
    "gist_zh",
    "page_title",
    "source_url",
    "source",
)
_BOOKMARK_INT_FIELDS = ("review_cnt", "last_review", "created_at")


def _now_ms() -> int:
    """Unix 毫秒时间戳（增量导出游标与 created_at 统一毫秒精度）。"""
    return int(time.time() * 1000)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_non_empty_str(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"invalid or missing required string field: {field}")
    return value.strip()


def _validate_import_payload(
    data: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, str]]:
    """校验导入 JSON 的字段类型与结构，非法时抛 ValueError（由路由转为 400）。"""
    if not isinstance(data, dict):
        raise ValueError("import payload must be a JSON object")

    known_raw = data.get("known_words", [])
    if known_raw is None:
        known_raw = []
    if not isinstance(known_raw, list):
        raise ValueError("known_words must be a list")
    known_items: list[dict[str, Any]] = []
    for idx, item in enumerate(known_raw):
        if not isinstance(item, dict):
            raise ValueError(f"known_words[{idx}] must be an object")
        created_at = item.get("created_at")
        if created_at is not None and not _is_int(created_at):
            raise ValueError(f"known_words[{idx}].created_at must be an integer")
        known_items.append({
            "lang": _require_non_empty_str(item.get("lang"), f"known_words[{idx}].lang"),
            "lemma": _require_non_empty_str(item.get("lemma"), f"known_words[{idx}].lemma"),
            "created_at": created_at,
        })

    bookmarks_raw = data.get("bookmarks", [])
    if bookmarks_raw is None:
        bookmarks_raw = []
    if not isinstance(bookmarks_raw, list):
        raise ValueError("bookmarks must be a list")
    bookmark_items: list[dict[str, Any]] = []
    for idx, item in enumerate(bookmarks_raw):
        if not isinstance(item, dict):
            raise ValueError(f"bookmarks[{idx}] must be an object")
        capture_type = item.get("capture_type", "word")
        if capture_type is None:
            capture_type = "word"
        if not isinstance(capture_type, str) or capture_type not in ("word", "sentence"):
            raise ValueError(f"bookmarks[{idx}].capture_type must be 'word' or 'sentence'")
        entry: dict[str, Any] = {
            "lang": _require_non_empty_str(item.get("lang"), f"bookmarks[{idx}].lang"),
            "term": _require_non_empty_str(item.get("term"), f"bookmarks[{idx}].term"),
            "capture_type": capture_type,
        }
        for field in _BOOKMARK_STRING_FIELDS:
            value = item.get(field, "")
            if value is None:
                value = ""
            if not isinstance(value, str):
                raise ValueError(f"bookmarks[{idx}].{field} must be a string")
            entry[field] = value
        for field in _BOOKMARK_INT_FIELDS:
            value = item.get(field)
            if value is not None and not _is_int(value):
                raise ValueError(f"bookmarks[{idx}].{field} must be an integer")
            entry[field] = value
        if capture_type == "sentence":
            entry["lemma"] = ""
        entry["source_url"] = UserRepo.sanitize_source_url(entry["source_url"])
        bookmark_items.append(entry)

    settings_raw = data.get("settings", {})
    if settings_raw is None:
        settings_raw = {}
    if not isinstance(settings_raw, dict):
        raise ValueError("settings must be an object")
    settings_map: dict[str, str] = {}
    for key, value in settings_raw.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError("settings keys must be non-empty strings")
        if isinstance(value, bool):
            settings_map[key] = "true" if value else "false"
        elif isinstance(value, str):
            settings_map[key] = value
        elif isinstance(value, (int, float)):
            settings_map[key] = str(value)
        else:
            raise ValueError(f"settings[{key}] must be a scalar value")

    return known_items, bookmark_items, settings_map


class UserRepo:
    """user.db 读写仓储。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self._init_schema()
        self._seed_default_settings()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS known_words (
                lang        TEXT NOT NULL,
                lemma       TEXT NOT NULL,
                created_at  INTEGER NOT NULL,
                PRIMARY KEY (lang, lemma)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS bookmarks (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                lang         TEXT NOT NULL,
                term         TEXT NOT NULL,
                lemma        TEXT NOT NULL DEFAULT '',
                meaning      TEXT NOT NULL DEFAULT '',
                capture_type TEXT NOT NULL DEFAULT 'word',
                sentence     TEXT NOT NULL DEFAULT '',
                context      TEXT NOT NULL DEFAULT '',
                gist_zh      TEXT NOT NULL DEFAULT '',
                page_title   TEXT NOT NULL DEFAULT '',
                source_url   TEXT NOT NULL DEFAULT '',
                note         TEXT NOT NULL DEFAULT '',
                source       TEXT NOT NULL DEFAULT '',
                source_host  TEXT NOT NULL DEFAULT '',
                review_cnt   INTEGER NOT NULL DEFAULT 0,
                last_review  INTEGER NOT NULL DEFAULT 0,
                created_at   INTEGER NOT NULL,
                UNIQUE (lang, term, context)
            )
            """
        )
        self._migrate_bookmark_columns(cur)
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        self.conn.commit()

    def _migrate_bookmark_columns(self, cur: sqlite3.Cursor) -> None:
        """兼容旧库：缺失的 bookmarks 列通过 ALTER TABLE 自动补齐。"""
        existing = {
            row[1] for row in cur.execute("PRAGMA table_info(bookmarks)").fetchall()
        }
        for name, ddl in _BOOKMARK_MIGRATION_COLUMNS.items():
            if name not in existing:
                cur.execute(f"ALTER TABLE bookmarks ADD COLUMN {name} {ddl}")

    def _seed_default_settings(self) -> None:
        for key, value in DEFAULT_SETTINGS.items():
            self.conn.execute(
                "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                (key, value),
            )
        self.conn.commit()

    @staticmethod
    def sanitize_source_url(url: str) -> str:
        """剥除 source_url 的 query 与 fragment，仅保留 scheme://host/path。"""
        raw = (url or "").strip()
        if not raw:
            return ""
        try:
            parts = urlsplit(raw)
        except ValueError:
            return raw.split("#", 1)[0].split("?", 1)[0]
        if parts.scheme and parts.netloc:
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        return raw.split("#", 1)[0].split("?", 1)[0]

    # ---- 已掌握词 ----------------------------------------------------------
    def add_known_word(self, lang: str, lemma: str) -> None:
        lemma = lemma.lower()
        self.conn.execute(
            "INSERT OR IGNORE INTO known_words (lang, lemma, created_at) VALUES (?, ?, ?)",
            (lang, lemma, _now_ms()),
        )
        self.conn.commit()

    def remove_known_word(self, lang: str, lemma: str) -> None:
        self.conn.execute(
            "DELETE FROM known_words WHERE lang=? AND lemma=?",
            (lang, lemma.lower()),
        )
        self.conn.commit()

    def is_known(self, lang: str, lemma: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM known_words WHERE lang=? AND lemma=?",
            (lang, lemma.lower()),
        ).fetchone()
        return row is not None

    def get_known_words(self, lang: str) -> set[str]:
        rows = self.conn.execute(
            "SELECT lemma FROM known_words WHERE lang=?", (lang,)
        ).fetchall()
        return {r["lemma"] for r in rows}

    # ---- 设置 --------------------------------------------------------------
    def get_setting(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()

    def get_all_settings(self) -> dict[str, str]:
        rows = self.conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}

    # ---- 收藏夹 ------------------------------------------------------------
    def add_bookmark(
        self,
        lang: str,
        term: str,
        meaning: str = "",
        note: str = "",
        context: str = "",
        source_host: str = "",
        capture_type: str = "word",
        sentence: str = "",
        gist_zh: str = "",
        page_title: str = "",
        source_url: str = "",
        source: str = "",
        lemma: str = "",
    ) -> int:
        if capture_type not in ("word", "sentence"):
            capture_type = "word"
        # 纯存句收藏不绑定词元；词条收藏持久化请求传入的真实 lemma
        lemma_value = "" if capture_type == "sentence" else (lemma or "").strip()
        safe_url = self.sanitize_source_url(source_url)
        self.conn.execute(
            """
            INSERT INTO bookmarks
                (lang, term, lemma, meaning, note, context, source_host, created_at,
                 capture_type, sentence, gist_zh, page_title, source_url, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(lang, term, context) DO UPDATE SET
                lemma=excluded.lemma,
                meaning=excluded.meaning,
                note=excluded.note,
                capture_type=excluded.capture_type,
                sentence=excluded.sentence,
                gist_zh=excluded.gist_zh,
                page_title=excluded.page_title,
                source_url=excluded.source_url,
                source=excluded.source
            """,
            (
                lang,
                term,
                lemma_value,
                meaning,
                note,
                context,
                source_host,
                _now_ms(),
                capture_type,
                sentence,
                gist_zh,
                page_title,
                safe_url,
                source,
            ),
        )
        row = self.conn.execute(
            "SELECT id FROM bookmarks WHERE lang=? AND term=? AND context=?",
            (lang, term, context),
        ).fetchone()
        self.conn.commit()
        return int(row["id"]) if row else 0

    def get_bookmarks(self, lang: str | None = None) -> list[dict[str, Any]]:
        if lang is None:
            rows = self.conn.execute(
                "SELECT * FROM bookmarks ORDER BY created_at DESC"
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM bookmarks WHERE lang=? ORDER BY created_at DESC",
                (lang,),
            ).fetchall()
        return [dict(r) for r in rows]

    def get_random_bookmark(self, lang: str | None = None) -> dict[str, Any] | None:
        if lang is None:
            row = self.conn.execute(
                "SELECT * FROM bookmarks ORDER BY RANDOM() LIMIT 1"
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM bookmarks WHERE lang=? ORDER BY RANDOM() LIMIT 1",
                (lang,),
            ).fetchone()
        return dict(row) if row else None

    # ---- 导入导出（脱敏 + 合并） --------------------------------------------
    def export_json(self) -> dict[str, Any]:
        """导出 user.db 学习资产与界面偏好（严禁包含任何 API Key）。"""
        known = [
            {"lang": r["lang"], "lemma": r["lemma"], "created_at": r["created_at"]}
            for r in self.conn.execute("SELECT * FROM known_words ORDER BY created_at").fetchall()
        ]
        bookmarks = [
            {
                "lang": r["lang"],
                "term": r["term"],
                "lemma": r["lemma"] or "",
                "meaning": r["meaning"],
                "capture_type": r["capture_type"],
                "sentence": r["sentence"],
                "context": r["context"],
                "gist_zh": r["gist_zh"],
                "page_title": r["page_title"],
                "source_url": self.sanitize_source_url(r["source_url"]),
                "note": r["note"],
                "source": r["source"],
                "source_host": r["source_host"],
                "review_cnt": r["review_cnt"],
                "last_review": r["last_review"],
                "created_at": r["created_at"],
            }
            for r in self.conn.execute("SELECT * FROM bookmarks ORDER BY created_at").fetchall()
        ]
        settings = self.get_all_settings()
        return {
            "version": "0.1.0",
            "known_words": known,
            "bookmarks": bookmarks,
            "settings": settings,
        }

    def import_json(self, data: dict[str, Any]) -> dict[str, int]:
        """导入 JSON：保留已有 + 合并新增（INSERT OR IGNORE），返回新增统计。

        先整体校验字段类型（非法抛 ValueError），再在显式事务内写入，异常自动回滚。
        """
        known_items, bookmark_items, settings_map = _validate_import_payload(data)
        now = _now_ms()
        known_added = 0
        bookmarks_added = 0
        settings_updated = 0
        try:
            if not self.conn.in_transaction:
                self.conn.execute("BEGIN")
            cur = self.conn.cursor()
            for item in known_items:
                cur.execute(
                    "INSERT OR IGNORE INTO known_words (lang, lemma, created_at) VALUES (?, ?, ?)",
                    (
                        item["lang"],
                        item["lemma"].lower(),
                        item["created_at"] if item["created_at"] is not None else now,
                    ),
                )
                known_added += cur.rowcount

            for item in bookmark_items:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO bookmarks
                        (lang, term, lemma, meaning, note, context, source_host, review_cnt,
                         last_review, created_at, capture_type, sentence, gist_zh,
                         page_title, source_url, source)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["lang"],
                        item["term"],
                        item["lemma"],
                        item["meaning"],
                        item["note"],
                        item["context"],
                        item["source_host"],
                        item["review_cnt"] if item["review_cnt"] is not None else 0,
                        item["last_review"] if item["last_review"] is not None else 0,
                        item["created_at"] if item["created_at"] is not None else now,
                        item["capture_type"],
                        item["sentence"],
                        item["gist_zh"],
                        item["page_title"],
                        item["source_url"],
                        item["source"],
                    ),
                )
                bookmarks_added += cur.rowcount

            for key, value in settings_map.items():
                row = cur.execute(
                    "SELECT value FROM settings WHERE key=?", (key,)
                ).fetchone()
                existed = row["value"] if row else None
                cur.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )
                if existed != value:
                    settings_updated += 1
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return {
            "known_words_added": known_added,
            "bookmarks_added": bookmarks_added,
            "settings_updated": settings_updated,
        }

    # ---- 通用语料导出（corpus_v1，只读） ------------------------------------
    @staticmethod
    def _corpus_norm(value: str | None) -> str:
        """corpus_v1 指纹归一化：折叠空白、去首尾、转小写。"""
        return re.sub(r"\s+", " ", (value or "").strip()).lower()

    @staticmethod
    def corpus_fingerprint(lang: str, capture_type: str, lemma: str, sentence: str) -> str:
        norm = UserRepo._corpus_norm
        raw = (
            f"{norm(lang)}|{norm(capture_type)}|"
            f"{norm(lemma)}|{norm(sentence)}"
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]

    def export_corpus(self, since_ts_ms: int | None = None) -> dict[str, Any]:
        """按通用语料 schema v1.0 输出 items 与 known_lemmas（只读，不含 API Key）。

        since_ts_ms 为毫秒级增量游标，使用严格大于（>）避免同一毫秒边界重复导出。
        """
        if since_ts_ms is None:
            bookmark_rows = self.conn.execute(
                "SELECT * FROM bookmarks ORDER BY created_at, id"
            ).fetchall()
            known_rows = self.conn.execute(
                "SELECT * FROM known_words ORDER BY created_at, lang, lemma"
            ).fetchall()
        else:
            bookmark_rows = self.conn.execute(
                "SELECT * FROM bookmarks WHERE created_at > ? ORDER BY created_at, id",
                (since_ts_ms,),
            ).fetchall()
            known_rows = self.conn.execute(
                "SELECT * FROM known_words WHERE created_at > ? ORDER BY created_at, lang, lemma",
                (since_ts_ms,),
            ).fetchall()

        items: list[dict[str, Any]] = []
        for r in bookmark_rows:
            capture_type = r["capture_type"] if r["capture_type"] in ("word", "sentence") else "word"
            term = r["term"] or ""
            if capture_type == "sentence":
                # 纯存句收藏的 lemma 固定为空串
                lemma = ""
            else:
                # 优先使用持久化的真实 lemma；旧记录为空时回退 term.lower()
                lemma = (r["lemma"] or "").strip() or term.lower()
            sentence = r["sentence"] or ""
            meaning = r["meaning"] or ""
            if not meaning and capture_type == "sentence":
                meaning = r["gist_zh"] or ""
            items.append({
                "fingerprint": self.corpus_fingerprint(
                    r["lang"], capture_type, lemma, sentence
                ),
                "lang": r["lang"],
                "capture_type": capture_type,
                "term": term,
                "lemma": lemma,
                "sentence": sentence,
                "context": r["context"] or "",
                "translation_zh": meaning,
                "hint": r["note"] or "",
                "provenance": {
                    "source": r["source"] or "",
                    "source_host": r["source_host"] or "",
                    "page_title": r["page_title"] or "",
                    "source_url": self.sanitize_source_url(r["source_url"] or ""),
                    "created_at": r["created_at"],
                },
            })

        known_lemmas = [
            {
                "lang": r["lang"],
                "lemma": r["lemma"],
                "created_at": r["created_at"],
            }
            for r in known_rows
        ]

        exported_at = (
            datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z")
        )
        return {
            "schema_version": "1.0",
            "exported_at": exported_at,
            "producer": "bifrost",
            "items": items,
            "known_lemmas": known_lemmas,
        }

    def close(self) -> None:
        self.conn.close()
