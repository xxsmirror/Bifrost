"""dict_repo.py — ecdict.db 只读精简离线英语词典仓储。

严格只读：按需使用 WHERE word IN (?, ?, ...) 批量主键查询，
严禁在启动时将全表载入 Python 内存。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any


class DictRepo:
    """ecdict.db 只读查询仓储。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        if not self.path.exists():
            raise FileNotFoundError(f"ecdict.db not found: {self.path}")
        # 只读打开，避免误写
        self.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row

    @staticmethod
    def ensure_schema(conn: sqlite3.Connection) -> None:
        """创建 dict_en 表结构（供 build_ecdict.py 与测试使用）。"""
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
        """批量主键查询：返回 {word: {phonetic, short_zh, full_zh, rank, ...}}。"""
        if not words:
            return {}
        # 去重并小写化
        lowered = sorted({w.lower() for w in words if w})
        placeholders = ",".join("?" for _ in lowered)
        rows = self.conn.execute(
            f"SELECT word, phonetic, short_zh, full_zh, bnc_rank, frq_rank, exchange "
            f"FROM dict_en WHERE word IN ({placeholders})",
            lowered,
        ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            bnc = row["bnc_rank"] or 0
            frq = row["frq_rank"] or 0
            # rank = min(非零的 bnc_rank, frq_rank)，0 表示极生僻/未收录
            rank = min(r for r in (bnc, frq) if r > 0) if (bnc > 0 or frq > 0) else 0
            result[row["word"]] = {
                "phonetic": row["phonetic"],
                "short_zh": row["short_zh"],
                "full_zh": row["full_zh"],
                "bnc_rank": bnc,
                "frq_rank": frq,
                "rank": rank,
                "exchange": row["exchange"],
            }
        return result

    def get_rank(self, word: str) -> int:
        """获取单词条频排名（用于难度分级快速判定）。"""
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
