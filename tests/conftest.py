"""pytest 共享 fixtures：临时数据库隔离（严禁污染 data/ 真实文件）。"""
from __future__ import annotations

import atexit
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

import pytest

# 在任何模块导入 bifrost.main 前隔离数据目录，严禁触碰真实 data/ 文件
_CONFTEST_DATA_DIR = Path(tempfile.mkdtemp(prefix="bifrost-test-data-"))
os.environ.setdefault("BIFROST_DATA_DIR", str(_CONFTEST_DATA_DIR))
atexit.register(shutil.rmtree, _CONFTEST_DATA_DIR, ignore_errors=True)

from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.dict_repo import DictRepo
from bifrost.storage.user_repo import UserRepo

# 测试用 dict_en 词条（覆盖 L0-L3 各档位与未收录词）
_TEST_DICT_ROWS = [
    # word, phonetic, short_zh, full_zh, bnc_rank, frq_rank, exchange
    ("the", "", "定冠词", "定冠词", 1, 1, ""),
    ("is", "", "是", "是", 5, 5, ""),
    ("run", "/rʌn/", "跑", "跑；运行", 100, 100, ""),
    ("go", "/ɡoʊ/", "去", "去；走", 50, 50, ""),
    ("shoe", "/ʃuː/", "鞋", "鞋", 200, 200, ""),
    ("study", "/ˈstʌdi/", "学习", "学习；研究", 300, 300, ""),
    ("shoehorn", "/ˈʃuːhɔːn/", "硬塞进", "硬塞进；勉强纳入", 6000, 6000, ""),
    ("leaky", "/ˈliːki/", "漏的", "漏的；泄漏的", 7000, 7000, ""),
    ("boilerplate", "/ˈbɔɪlərpeɪt/", "模板代码", "模板代码", 8000, 8000, ""),
    ("footgun", "", "坑己设计", "坑己设计", 0, 0, ""),
    ("deepcut", "", "深奥难点", "深奥难点", 9500, 9500, ""),
]

_DICT_SCHEMA = """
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


@pytest.fixture
def dict_db(tmp_path: Path) -> Path:
    """创建带测试词条的临时 ecdict.db。"""
    path = tmp_path / "ecdict.db"
    conn = sqlite3.connect(str(path))
    conn.execute(_DICT_SCHEMA)
    conn.executemany(
        "INSERT OR REPLACE INTO dict_en VALUES (?,?,?,?,?,?,?)", _TEST_DICT_ROWS
    )
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def dict_repo(dict_db: Path) -> DictRepo:
    """DictRepo 实例（只读打开临时 ecdict.db）。"""
    repo = DictRepo(dict_db)
    yield repo
    repo.close()


@pytest.fixture
def user_db(tmp_path: Path) -> Path:
    """创建临时 user.db。"""
    path = tmp_path / "user.db"
    UserRepo(path)  # 触发 schema 创建
    return path


@pytest.fixture
def user_repo(user_db: Path) -> UserRepo:
    """UserRepo 实例。"""
    repo = UserRepo(user_db)
    yield repo
    repo.close()


@pytest.fixture
def cache_db(tmp_path: Path) -> Path:
    """创建临时 cache.db。"""
    path = tmp_path / "cache.db"
    CacheRepo(path)
    return path


@pytest.fixture
def cache_repo(cache_db: Path) -> CacheRepo:
    """CacheRepo 实例。"""
    repo = CacheRepo(cache_db)
    yield repo
    repo.close()
