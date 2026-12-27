"""从开源 ECDICT CSV 裁剪构建只读精简 ecdict.db。

用法（Windows PowerShell）：
    python scripts/build_ecdict.py --csv path/to/ecdict.csv
    python scripts/build_ecdict.py --csv path/to/ecdict.csv --out data/ecdict.db

若未提供 CSV 或 CSV 不存在，则仅创建带正确 schema 的空库（供测试/开发使用）。
严禁在运行时将全表载入内存——本脚本仅流式逐行写入 SQLite。
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from pathlib import Path

# spec.md 3.3 的 dict_en 表结构
_SCHEMA = """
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

# ECDICT CSV 列名 -> dict_en 字段映射
_COL_WORD = "word"
_COL_PHONETIC = "phonetic"
_COL_TRANSLATION = "translation"
_COL_BNC = "bnc"
_COL_FRQ = "frq"
_COL_EXCHANGE = "exchange"


def _clean_translation(translation: str) -> str:
    """清理 translation 字段：去多余空白与换行。"""
    if not translation:
        return ""
    lines = [ln.strip() for ln in translation.splitlines() if ln.strip()]
    cleaned = "；".join(lines)
    return cleaned


def _make_short_zh(full_zh: str, limit: int = 12) -> str:
    """从完整释义截取简短中文义（<= limit 字）。"""
    if not full_zh:
        return "（无释义）"
    # 取第一个分号前的内容
    first = full_zh.split("；")[0].split(";")[0].strip()
    if len(first) > limit:
        first = first[:limit]
    return first or "（无释义）"


def _to_int(value: str | None) -> int:
    try:
        return int(float(value)) if value else 0
    except (ValueError, TypeError):
        return 0


def build(csv_path: Path, out_path: Path) -> dict[str, int]:
    """流式从 CSV 裁剪写入 ecdict.db，返回写入统计。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(out_path))
    conn.execute(_SCHEMA)
    conn.execute("DELETE FROM dict_en")

    count = 0
    if csv_path.exists():
        with csv_path.open("r", encoding="utf-8", errors="replace") as f:
            reader = csv.DictReader(f)
            rows = conn.executemany(
                """
                INSERT OR REPLACE INTO dict_en
                    (word, phonetic, short_zh, full_zh, bnc_rank, frq_rank, exchange)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    (
                        row.get(_COL_WORD, "").strip().lower(),
                        (row.get(_COL_PHONETIC, "") or "").strip(),
                        _make_short_zh(_clean_translation(row.get(_COL_TRANSLATION, ""))),
                        _clean_translation(row.get(_COL_TRANSLATION, "")),
                        _to_int(row.get(_COL_BNC)),
                        _to_int(row.get(_COL_FRQ)),
                        (row.get(_COL_EXCHANGE, "") or "").strip(),
                    )
                    for row in reader
                    if row.get(_COL_WORD, "").strip()
                ),
            )
            count = rows.rowcount if rows.rowcount and rows.rowcount > 0 else 0
    conn.commit()
    total = conn.execute("SELECT COUNT(*) AS c FROM dict_en").fetchone()[0]
    conn.close()
    return {"written": total}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建精简 ecdict.db")
    parser.add_argument("--csv", default="", help="ECDICT CSV 路径（可选）")
    parser.add_argument("--out", default="data/ecdict.db", help="输出 db 路径")
    args = parser.parse_args(argv)

    csv_path = Path(args.csv) if args.csv else Path("data/ecdict.csv")
    out_path = Path(args.out)
    stats = build(csv_path, out_path)
    print(f"[build_ecdict] 写入 {stats['written']} 条词条 -> {out_path}")
    if not csv_path.exists():
        print(f"[build_ecdict] 未找到 CSV（{csv_path}），已创建空 schema 库")
    return 0


if __name__ == "__main__":
    sys.exit(main())
