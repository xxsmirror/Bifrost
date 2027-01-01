"""dict_repo.py — 只读精简离线英语词典仓储。

优先适配 data/dictionary_release.db（entries + lemmas 两表），
同时兼容旧版 ecdict.db（dict_en 单表）。

严格只读：按需使用 WHERE word IN (?, ?, ...) 批量主键查询，
严禁在启动时将全表载入 Python 内存。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

# 单次 SQL IN 的参数分片大小，避免触及 SQLite 变量上限
_CHUNK_SIZE = 400


def _chunks(items: list[str], size: int = _CHUNK_SIZE) -> list[list[str]]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _parse_note_json(raw: Any) -> dict[str, Any]:
    """安全解析 entries.note_json（含 core_image / nuances / examples 等）。"""
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


class DictRepo:
    """离线词典只读查询仓储（release: entries/lemmas；legacy: dict_en）。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"dict db not found: {self.path}")
        # 只读打开，避免误写；路径转义防止 Windows 空格 / # / ? 导致 URI 打开失败
        quoted_path = quote(self.path.as_posix(), safe="/:")
        self.conn = sqlite3.connect(
            f"file:{quoted_path}?mode=ro", uri=True, check_same_thread=False
        )
        self.conn.row_factory = sqlite3.Row
        self.schema = self._detect_schema()
        self.has_lemmas = self._has_table("lemmas")
        self.entry_count = self._count_entries()

    def _count_entries(self) -> int:
        """统计词条总数（只做 COUNT，不把全表加载进内存）。"""
        table = "entries" if self.schema == "release" else "dict_en"
        row = self.conn.execute(f"SELECT COUNT(*) AS c FROM {table}").fetchone()
        return int(row[0]) if row else 0

    def _has_table(self, name: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
        ).fetchone()
        return row is not None

    def _detect_schema(self) -> str:
        if self._has_table("entries"):
            return "release"
        if self._has_table("dict_en"):
            return "legacy"
        raise ValueError(f"未识别的词典表结构: {self.path}（缺少 entries / dict_en）")

    @staticmethod
    def ensure_schema(conn: sqlite3.Connection) -> None:
        """创建旧版 dict_en 表结构（供 build_ecdict.py 与测试使用）。"""
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS dict_en (
                word        TEXT PRIMARY KEY,
                phonetic    TEXT DEFAULT '',
                short_zh    TEXT NOT NULL,
                full_zh     TEXT NOT NULL,
                bnc_rank    INTEGER DEFAULT 0,
                frq_rank    INTEGER DEFAULT 0,
                exchange    TEXT DEFAULT ''
            )
            """
        )
        conn.commit()

    def lookup(self, words: list[str]) -> dict[str, dict[str, Any]]:
        """批量主键查询：返回 {小写词形: 词条信息}。"""
        if not words:
            return {}
        if self.schema == "release":
            return self._lookup_release(words)
        return self._lookup_legacy(words)

    def _query_release_rows(self, candidates: list[str]) -> list[sqlite3.Row]:
        rows: list[sqlite3.Row] = []
        for chunk in _chunks(candidates):
            placeholders = ",".join("?" for _ in chunk)
            rows.extend(
                self.conn.execute(
                    f"SELECT word, entry_type, level, short_zh, full_zh, note_json "
                    f"FROM entries WHERE word IN ({placeholders})",
                    chunk,
                ).fetchall()
            )
        return rows

    def _lookup_release(self, words: list[str]) -> dict[str, dict[str, Any]]:
        # 两段式大小写兼容：先查原词/小写（覆盖绝大多数词条），未命中的单词再补查首字母大写/全大写
        primary: list[str] = []
        seen: set[str] = set()
        for raw in words:
            word = raw.strip()
            if not word:
                continue
            for cand in (word, word.lower()):
                if cand not in seen:
                    seen.add(cand)
                    primary.append(cand)
        if not primary:
            return {}
        result: dict[str, dict[str, Any]] = {}

        def absorb(rows: list[sqlite3.Row]) -> None:
            for row in rows:
                note = _parse_note_json(row["note_json"])
                examples: list[dict[str, str]] = []
                examples_raw = note.get("examples")
                if isinstance(examples_raw, list):
                    for ex in examples_raw:
                        if isinstance(ex, dict):
                            examples.append({
                                "en": str(ex.get("en", "") or ""),
                                "zh": str(ex.get("zh", "") or ""),
                            })
                result[row["word"].lower()] = {
                    "word": row["word"],
                    "entry_type": row["entry_type"],
                    "level": row["level"],
                    "short_zh": row["short_zh"],
                    "full_zh": row["full_zh"],
                    "core_image": str(note.get("core_image", "") or ""),
                    "register_tone": str(note.get("register_tone", "") or ""),
                    "nuances": str(note.get("nuances", "") or ""),
                    "examples": examples,
                    "rank": 0,
                }

        absorb(self._query_release_rows(primary))

        # 仅对未命中的单个单词补查保留大写的词条（如 ASCII / African）；短语统一小写存储，跳过补查
        fallback: list[str] = []
        fallback_seen: set[str] = set()
        for raw in words:
            word = raw.strip()
            if not word or " " in word:
                continue
            if word.lower() in result:
                continue
            low = word.lower()
            for cand in (low.capitalize(), low.upper()):
                if cand not in seen and cand not in fallback_seen:
                    fallback_seen.add(cand)
                    fallback.append(cand)
        if fallback:
            absorb(self._query_release_rows(fallback))
        return result

    def _lookup_legacy(self, words: list[str]) -> dict[str, dict[str, Any]]:
        lowered = sorted({w.lower() for w in words if w})
        if not lowered:
            return {}
        result: dict[str, dict[str, Any]] = {}
        for chunk in _chunks(lowered):
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT word, phonetic, short_zh, full_zh, bnc_rank, frq_rank, exchange "
                f"FROM dict_en WHERE word IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                bnc = row["bnc_rank"] or 0
                frq = row["frq_rank"] or 0
                # rank = min(非零的 bnc_rank, frq_rank)，0 表示极生僻/未收录
                rank = min(r for r in (bnc, frq) if r > 0) if (bnc > 0 or frq > 0) else 0
                result[row["word"]] = {
                    "word": row["word"],
                    "entry_type": "word",
                    "level": "",
                    "phonetic": row["phonetic"],
                    "short_zh": row["short_zh"],
                    "full_zh": row["full_zh"],
                    "core_image": "",
                    "register_tone": "",
                    "nuances": "",
                    "examples": [],
                    "bnc_rank": bnc,
                    "frq_rank": frq,
                    "rank": rank,
                    "exchange": row["exchange"],
                }
        return result

    def lemmatize(self, words: list[str]) -> dict[str, str]:
        """批量查询 lemmas 表（variant -> lemma）；旧版词典返回空映射。"""
        if self.schema != "release" or not self.has_lemmas or not words:
            return {}
        variants = sorted({w.lower() for w in words if w})
        if not variants:
            return {}
        result: dict[str, str] = {}
        for chunk in _chunks(variants):
            placeholders = ",".join("?" for _ in chunk)
            rows = self.conn.execute(
                f"SELECT variant, lemma FROM lemmas WHERE variant IN ({placeholders})",
                chunk,
            ).fetchall()
            for row in rows:
                result[row["variant"].lower()] = row["lemma"]
        return result

    def get_rank(self, word: str) -> int:
        """获取单词频排名（仅旧版 dict_en 有词频数据，release 库返回 0）。"""
        if self.schema != "legacy":
            return 0
        row = self.conn.execute(
            "SELECT bnc_rank, frq_rank FROM dict_en WHERE word=?", (word.lower(),)
        ).fetchone()
        if row is None:
            return 0
        bnc = row["bnc_rank"] or 0
        frq = row["frq_rank"] or 0
        return min(r for r in (bnc, frq) if r > 0) if (bnc > 0 or frq > 0) else 0

    def close(self) -> None:
        self.conn.close()
