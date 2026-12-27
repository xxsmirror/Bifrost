"""黄金样本验证（spec.md 6.3）：端到端确认本地引擎行为。"""
from bifrost.lang.en import EnEngine


def test_golden_sample_p2_skipped() -> None:
    """段落 2 'This. +1' 被预清洗拦截，不发给 LLM。"""
    engine = EnEngine()
    assert engine.is_skip("This. +1") is True


def test_golden_sample_p1_local_words(dict_repo) -> None:
    """段落 1 本地词典标注 shoehorn/footgun/leaky/boilerplate（L2）。"""
    engine = EnEngine()
    text = (
        "We tried to shoehorn a legacy ORM into this microservice, and it "
        "quickly turned into a maintenance footgun. Honestly, the abstraction "
        "is too leaky to justify the boilerplate."
    )
    results = engine.analyze(text, "L2", set(), dict_repo)
    lemmas = {r.lemma for r in results}
    assert "shoehorn" in lemmas
    assert "footgun" in lemmas
    assert "leaky" in lemmas
    assert "boilerplate" in lemmas


def test_golden_sample_p3_local_empty(dict_repo) -> None:
    """段落 3 本地词典无标注（YMMV/no-brainer 交给 LLM 黑话爆破）。"""
    engine = EnEngine()
    text = "YMMV, though — if you're mostly read-heavy, SQLite is a total no-brainer."
    results = engine.analyze(text, "L2", set(), dict_repo)
    # 本地词典不含 YMMV/no-brainer/SQLite，应返回空
    assert results == []
