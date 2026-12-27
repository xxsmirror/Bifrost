"""build_ecdict 测试：离线构建精简 ecdict.db。"""
import csv
import sqlite3
from pathlib import Path

from scripts.build_ecdict import build


def test_build_empty_schema(tmp_path: Path) -> None:
    out = tmp_path / "ecdict.db"
    stats = build(Path("nonexistent.csv"), out)
    assert stats["written"] == 0
    assert out.exists()
    conn = sqlite3.connect(str(out))
    tables = {
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    conn.close()
    assert "dict_en" in tables


def test_build_from_csv(tmp_path: Path) -> None:
    csv_path = tmp_path / "ecdict.csv"
    rows = [
        {
            "word": "ShoeHorn",
            "phonetic": "/ˈʃuːhɔːn/",
            "translation": "硬塞进；勉强纳入",
            "bnc": "6000",
            "frq": "6000",
            "exchange": "shoehorns:",
        },
        {
            "word": "footgun",
            "phonetic": "",
            "translation": "坑己设计",
            "bnc": "",
            "frq": "",
            "exchange": "",
        },
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=["word", "phonetic", "translation", "bnc", "frq", "exchange"],
        )
        writer.writeheader()
        writer.writerows(rows)

    out = tmp_path / "out.db"
    stats = build(csv_path, out)
    assert stats["written"] == 2

    conn = sqlite3.connect(str(out))
    row = conn.execute(
        "SELECT word, short_zh, full_zh, bnc_rank, frq_rank FROM dict_en WHERE word='shoehorn'"
    ).fetchone()
    conn.close()
    assert row is not None
    assert row[0] == "shoehorn"  # 小写化
    assert row[1] == "硬塞进"  # short_zh 取首个分号前
    assert row[2] == "硬塞进；勉强纳入"
    assert row[3] == 6000
    assert row[4] == 6000
