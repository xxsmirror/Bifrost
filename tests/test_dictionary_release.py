"""dictionary_release.db（entries + lemmas 两表）离线测试。

全部使用 tmp_path 临时建库，严禁触碰 data/ 下的真实词库。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bifrost.api.routes import RouterDeps, create_router
from bifrost.lang.en import EnEngine
from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.dict_repo import DictRepo
from bifrost.storage.user_repo import UserRepo


def _note(
    core_image: str = "",
    nuances: str = "",
    examples: list[dict[str, str]] | None = None,
) -> str:
    return json.dumps(
        {
            "core_image": core_image,
            "register_tone": "中性",
            "nuances": nuances,
            "examples": examples or [],
        },
        ensure_ascii=False,
    )


_ENTRIES = [
    # word, entry_type, level, short_zh, full_zh, note_json
    ("the", "word", "L0", "定冠词", "定冠词", _note()),
    ("is", "word", "L0", "是", "是（be 动词）", _note()),
    ("run", "word", "L0", "跑", "跑；运行", _note()),
    ("ability", "word", "L0", "能力", "能力；才能", _note()),
    ("African", "word", "L0", "非洲人", "非洲人；非洲的", _note()),
    ("abandon", "word", "L1", "放弃", "放弃；抛弃", _note()),
    ("legacy", "word", "L1", "遗产", "遗产；遗留的", _note()),
    ("walk", "word", "L2", "走", "走；步行", _note()),
    (
        "shoehorn",
        "word",
        "L2",
        "硬塞进",
        "硬塞进；勉强纳入",
        _note(
            "硬把东西塞进窄缝。",
            "常搭 into。",
            [{"en": "We shoehorned the old API in.", "zh": "我们硬把旧接口塞了进去。"}],
        ),
    ),
    ("study", "word", "L2", "学习", "学习；研究", _note()),
    ("abstraction", "word", "L2", "抽象", "抽象；抽象概念", _note()),
    ("act up", "phrase", "L2", "出毛病", "机器出故障；人闹脾气", _note("机器突然闹脾气。")),
    ("break out", "phrase", "L2", "爆发", "突然爆发；逃出", _note()),
    ("ASCII", "word", "L3", "字符编码", "美国信息交换标准码", _note("把文字翻译成二进制。")),
    ("deepcut", "word", "L3", "深奥难点", "深奥难点", _note()),
]

_LEMMAS = [
    ("shoehorned", "shoehorn"),
    ("shoehorning", "shoehorn"),
    ("studies", "study"),
    ("abandoned", "abandon"),
    ("running", "run"),
    ("went", "go"),
]

_RELEASE_SCHEMA = """
CREATE TABLE entries (
    word        TEXT    PRIMARY KEY,
    entry_type  TEXT    NOT NULL CHECK(entry_type IN ('word','phrase')),
    level       TEXT    NOT NULL CHECK(level IN ('L0','L1','L2','L3')),
    short_zh    TEXT    NOT NULL,
    full_zh     TEXT    NOT NULL,
    note_json   TEXT    NOT NULL
);
CREATE TABLE lemmas (
    variant     TEXT    PRIMARY KEY,
    lemma       TEXT    NOT NULL
);
CREATE INDEX idx_entries_level ON entries(level);
CREATE INDEX idx_entries_type  ON entries(entry_type);
CREATE INDEX idx_lemmas_lemma  ON lemmas(lemma);
"""


@pytest.fixture
def release_db(tmp_path: Path) -> Path:
    path = tmp_path / "dictionary_release.db"
    conn = sqlite3.connect(str(path))
    conn.executescript(_RELEASE_SCHEMA)
    conn.executemany("INSERT INTO entries VALUES (?,?,?,?,?,?)", _ENTRIES)
    conn.executemany("INSERT INTO lemmas VALUES (?,?)", _LEMMAS)
    conn.commit()
    conn.close()
    return path


@pytest.fixture
def release_repo(release_db: Path) -> DictRepo:
    repo = DictRepo(release_db)
    yield repo
    repo.close()


engine = EnEngine()


# ---- DictRepo：新表结构、大小写、短语、lemmas ---------------------------
def test_release_schema_detected(release_repo: DictRepo) -> None:
    assert release_repo.schema == "release"
    assert release_repo.has_lemmas is True


def test_lookup_empty(release_repo: DictRepo) -> None:
    assert release_repo.lookup([]) == {}


def test_lookup_case_insensitive_uppercase_entries(release_repo: DictRepo) -> None:
    result = release_repo.lookup(["ASCII", "african", "African"])
    assert "ascii" in result
    assert result["ascii"]["short_zh"] == "字符编码"
    assert result["ascii"]["level"] == "L3"
    assert "african" in result
    assert result["african"]["short_zh"] == "非洲人"


def test_lookup_phrase_and_note_json(release_repo: DictRepo) -> None:
    result = release_repo.lookup(["act up", "shoehorn", "missing"])
    assert "act up" in result
    assert result["act up"]["entry_type"] == "phrase"
    assert result["act up"]["short_zh"] == "出毛病"
    assert "missing" not in result

    sh = result["shoehorn"]
    assert sh["full_zh"] == "硬塞进；勉强纳入"
    assert "硬把东西塞进窄缝" in sh["core_image"]
    assert sh["nuances"] == "常搭 into。"
    assert sh["examples"][0]["en"].startswith("We shoehorned")
    assert sh["examples"][0]["zh"] == "我们硬把旧接口塞了进去。"


def test_lemmatize_batch(release_repo: DictRepo) -> None:
    mapping = release_repo.lemmatize(["Shoehorned", "studies", "unknown"])
    assert mapping == {"shoehorned": "shoehorn", "studies": "study"}
    assert release_repo.lemmatize([]) == {}


# ---- 英语引擎：基于 entries.level 的 L0-L3 过滤 --------------------------
def test_l0_marks_all_levels_but_skips_stopwords(release_repo: DictRepo) -> None:
    results = engine.analyze("the ability run shoehorn ASCII", "L0", set(), release_repo)
    lemmas = {r.lemma for r in results}
    assert "the" not in lemmas  # 基础停用词跳过
    assert "ability" in lemmas
    assert "run" in lemmas
    assert "shoehorn" in lemmas
    assert "ascii" in lemmas


def test_l1_skips_l0(release_repo: DictRepo) -> None:
    text = "the run ability abandon shoehorn ASCII"
    results = engine.analyze(text, "L1", set(), release_repo)
    lemmas = {r.lemma for r in results}
    assert "the" not in lemmas
    assert "run" not in lemmas
    assert "ability" not in lemmas
    assert "abandon" in lemmas
    assert "shoehorn" in lemmas
    assert "ascii" in lemmas


def test_l2_skips_l0_and_l1(release_repo: DictRepo) -> None:
    text = "ability abandon legacy shoehorn abstraction ASCII deepcut"
    results = engine.analyze(text, "L2", set(), release_repo)
    lemmas = {r.lemma for r in results}
    assert "ability" not in lemmas
    assert "abandon" not in lemmas
    assert "legacy" not in lemmas
    assert "shoehorn" in lemmas
    assert "abstraction" in lemmas
    assert "ascii" in lemmas
    assert "deepcut" in lemmas


def test_l3_only_marks_l3(release_repo: DictRepo) -> None:
    text = "abandon shoehorn abstraction ASCII deepcut"
    results = engine.analyze(text, "L3", set(), release_repo)
    lemmas = {r.lemma for r in results}
    assert "abandon" not in lemmas
    assert "shoehorn" not in lemmas
    assert "abstraction" not in lemmas
    assert "ascii" in lemmas
    assert "deepcut" in lemmas


def test_known_words_skip_all_levels(release_repo: DictRepo) -> None:
    for level in ("L0", "L1", "L2", "L3"):
        results = engine.analyze("shoehorn ASCII", level, {"shoehorn", "ascii"}, release_repo)
        assert results == []
    # 原文保留大写、known_words 为小写词元时同样跳过
    assert engine.analyze("ASCII", "L3", {"ascii"}, release_repo) == []


def test_lemmas_table_preferred_and_card_fields(release_repo: DictRepo) -> None:
    text = "We shoehorned the legacy studies"
    results = engine.analyze(text, "L2", set(), release_repo)
    by_lemma = {r.lemma: r for r in results}
    assert "shoehorn" in by_lemma
    assert by_lemma["shoehorn"].term == "shoehorned"
    assert by_lemma["shoehorn"].level == "L2"
    assert by_lemma["shoehorn"].short_zh == "硬塞进"
    assert by_lemma["shoehorn"].full_zh == "硬塞进；勉强纳入"
    assert by_lemma["shoehorn"].core_image
    assert by_lemma["shoehorn"].examples
    assert "study" in by_lemma
    assert "legacy" not in by_lemma  # L1 在 L2 档跳过


def test_suffix_fallback_when_lemmas_missing(release_repo: DictRepo) -> None:
    results = engine.analyze("They are walking fast today", "L2", set(), release_repo)
    lemmas = {r.lemma for r in results}
    assert "walk" in lemmas


def test_phrase_entry_marked_and_filtered_by_level(release_repo: DictRepo) -> None:
    text = "My laptop started to act up again today"
    results = engine.analyze(text, "L2", set(), release_repo)
    by_lemma = {r.lemma: r for r in results}
    assert "act up" in by_lemma
    assert by_lemma["act up"].term.lower() == "act up"
    assert by_lemma["act up"].short_zh == "出毛病"
    assert by_lemma["act up"].core_image

    results_l3 = engine.analyze(text, "L3", set(), release_repo)
    assert "act up" not in {r.lemma for r in results_l3}


def test_known_phrase_skipped(release_repo: DictRepo) -> None:
    results = engine.analyze("Things act up again today", "L2", {"act up"}, release_repo)
    assert "act up" not in {r.lemma for r in results}


def test_analyze_batch_matches_single(release_repo: DictRepo) -> None:
    """整批共享词典查询的结果必须与逐段分析完全一致。"""
    texts = [
        "We shoehorned the legacy design and it will act up soon.",
        "the ability run abandon shoehorn ASCII deepcut",
        "They are walking fast today",
    ]
    batch = engine.analyze_batch(texts, "L2", {"legacy"}, release_repo)
    for text, words in zip(texts, batch):
        single = engine.analyze(text, "L2", {"legacy"}, release_repo)
        assert [(w.term, w.lemma, w.short_zh) for w in words] == [
            (w.term, w.lemma, w.short_zh) for w in single
        ]


# ---- API 返回：保留 short_zh / full_zh / 意象 / 例句 ---------------------
class _StubUserRepo:
    def get_known_words(self, lang: str) -> set[str]:
        return set()


class _StubCacheRepo:
    def get_segment(self, text_hash: str, lang: str):
        return None


class _StubLLMRouter:
    active_providers: list[str] = []

    async def close(self) -> None:
        pass


def test_local_api_serializes_flashcard_fields(release_repo: DictRepo) -> None:
    deps = RouterDeps(
        user_repo=_StubUserRepo(),  # type: ignore[arg-type]
        cache_repo=_StubCacheRepo(),  # type: ignore[arg-type]
        dict_repo=release_repo,
        llm_router=_StubLLMRouter(),  # type: ignore[arg-type]
    )
    app = FastAPI()
    app.include_router(create_router(deps))
    client = TestClient(app)

    resp = client.post(
        "/api/analyze/local",
        json={
            "lang": "en",
            "difficulty": "L2",
            "items": [
                {"id": "p1", "text": "We shoehorned the legacy design and it will act up soon."}
            ],
        },
    )
    assert resp.status_code == 200
    words = {
        w["lemma"]: w for w in resp.json()["results"][0]["words"]
    }
    assert "shoehorn" in words
    assert words["shoehorn"]["short_zh"] == "硬塞进"
    assert words["shoehorn"]["level"] == "L2"
    assert words["shoehorn"]["full_zh"] == "硬塞进；勉强纳入"
    assert words["shoehorn"]["core_image"]
    assert words["shoehorn"]["examples"][0]["en"].startswith("We shoehorned")
    assert "act up" in words


class _CountingLLMRouter:
    """统计 LLM 调用次数的离线假路由器。"""

    active_providers: list[str] = ["stub"]

    def __init__(self) -> None:
        self.calls = 0

    async def analyze(self, lang, segments):
        self.calls += 1
        return (
            "stub",
            "ok",
            [{"i": 1, "g": "缓存里的大意", "w": [["shoehorn", "硬塞进", "语境黑话说明"]]}],
        )

    async def close(self) -> None:
        pass


def test_cache_hit_still_applies_difficulty_and_skips_llm(
    release_repo: DictRepo, tmp_path: Path
) -> None:
    """命中 cache.db 后，L0 与 L3 的本地词典结果不同，且都不会再触发 LLM。"""
    user_repo = UserRepo(tmp_path / "user.db")
    cache_repo = CacheRepo(tmp_path / "cache.db")
    router = _CountingLLMRouter()
    deps = RouterDeps(
        user_repo=user_repo,
        cache_repo=cache_repo,
        dict_repo=release_repo,
        llm_router=router,  # type: ignore[arg-type]
    )
    app = FastAPI()
    app.include_router(create_router(deps))
    client = TestClient(app)

    text = "We ability run legacy shoehorn act up ASCII soon."
    # 先走一次 LLM 阶段写入 segment_cache
    write_resp = client.post(
        "/api/analyze/llm",
        json={"lang": "en", "items": [{"id": "1", "text": text}]},
    )
    assert write_resp.json()["llm_status"] == "ok"
    assert router.calls == 1

    # 后续两次 local 请求命中缓存，均不可再触发 LLM
    l0_resp = client.post(
        "/api/analyze/local",
        json={"lang": "en", "difficulty": "L0", "items": [{"id": "p1", "text": text}]},
    )
    l3_resp = client.post(
        "/api/analyze/local",
        json={"lang": "en", "difficulty": "L3", "items": [{"id": "p1", "text": text}]},
    )
    l0 = l0_resp.json()["results"][0]
    l3 = l3_resp.json()["results"][0]

    assert l0["cache_hit"] is True and l3["cache_hit"] is True
    assert l0["gist"] == "缓存里的大意"
    assert l3["gist"] == "缓存里的大意"
    assert router.calls == 1  # 没有新的 LLM 调用

    l0_dict = [w for w in l0["words"] if isinstance(w, dict) and w.get("source") == "dict"]
    l3_dict = [w for w in l3["words"] if isinstance(w, dict) and w.get("source") == "dict"]
    assert len(l0_dict) > len(l3_dict)
    assert len(l3_dict) == 1  # 仅 ASCII（L3）
    assert l3_dict[0]["lemma"] == "ascii"

    # 同一词条优先保留 LLM 的语境释义与 note，不重复出现本地词典版
    shoehorn_entries = [
        w for w in l0["words"]
        if (isinstance(w, list) and w and w[0] == "shoehorn")
        or (isinstance(w, dict) and w.get("lemma") == "shoehorn")
    ]
    assert len(shoehorn_entries) == 1
    assert shoehorn_entries[0] == ["shoehorn", "硬塞进", "语境黑话说明"]

    cache_repo.close()
    user_repo.close()
