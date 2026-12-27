"""英语引擎测试：词形还原、L0-L3 分级、已掌握词过滤。"""
from bifrost.lang.en import EnEngine

engine = EnEngine()


# ---- 词形还原 -----------------------------------------------------------
def test_lemmatize_irregular() -> None:
    assert engine._lemmatize("went", {}) == "go"
    assert engine._lemmatize("mice", {}) == "mouse"
    assert engine._lemmatize("built", {}) == "build"


def test_lemmatize_suffix_ing() -> None:
    assert engine._lemmatize("running", {"run": {}}) == "run"
    assert engine._lemmatize("making", {"make": {}}) == "make"


def test_lemmatize_suffix_ies() -> None:
    assert engine._lemmatize("studies", {"study": {}}) == "study"


def test_lemmatize_suffix_ed() -> None:
    assert engine._lemmatize("used", {"use": {}}) == "use"


def test_lemmatize_unknown() -> None:
    assert engine._lemmatize("xyzabc", {}) == "xyzabc"


# ---- L0-L3 难度分级 -----------------------------------------------------
def test_analyze_l0(dict_repo) -> None:
    text = "the run shoehorn footgun leaky"
    # L0: rank<=500 跳过 the(1), run(100)；标注 shoehorn(6000), footgun(0), leaky(7000)
    results = engine.analyze(text, "L0", set(), dict_repo)
    lemmas = {r.lemma for r in results}
    assert "the" not in lemmas
    assert "run" not in lemmas
    assert "shoehorn" in lemmas
    assert "footgun" in lemmas
    assert "leaky" in lemmas


def test_analyze_l1(dict_repo) -> None:
    text = "the run shoehorn footgun leaky"
    # L1: rank<=2000 跳过 the, run
    results = engine.analyze(text, "L1", set(), dict_repo)
    lemmas = {r.lemma for r in results}
    assert "the" not in lemmas
    assert "run" not in lemmas
    assert "shoehorn" in lemmas


def test_analyze_l2(dict_repo) -> None:
    text = "the run shoehorn leaky boilerplate"
    # L2: rank<=5000 跳过 the, run；标注 shoehorn(6000), leaky(7000), boilerplate(8000)
    results = engine.analyze(text, "L2", set(), dict_repo)
    lemmas = {r.lemma for r in results}
    assert "the" not in lemmas
    assert "run" not in lemmas
    assert "shoehorn" in lemmas
    assert "leaky" in lemmas
    assert "boilerplate" in lemmas


def test_analyze_l3(dict_repo) -> None:
    text = "the run shoehorn leaky deepcut"
    # L3: rank<=9000 跳过 the, run, shoehorn(6000), leaky(7000)；标注 deepcut(9500)
    results = engine.analyze(text, "L3", set(), dict_repo)
    lemmas = {r.lemma for r in results}
    assert "the" not in lemmas
    assert "run" not in lemmas
    assert "shoehorn" not in lemmas
    assert "leaky" not in lemmas
    assert "deepcut" in lemmas


# ---- 已掌握词过滤 -------------------------------------------------------
def test_analyze_known_words_filtered(dict_repo) -> None:
    text = "shoehorn footgun"
    known = {"shoehorn"}
    results = engine.analyze(text, "L2", known, dict_repo)
    lemmas = {r.lemma for r in results}
    assert "shoehorn" not in lemmas  # 已掌握词跳过
    assert "footgun" in lemmas


def test_analyze_known_words_all_levels(dict_repo) -> None:
    text = "shoehorn footgun leaky"
    known = {"shoehorn", "leaky"}
    for level in ("L0", "L1", "L2", "L3"):
        results = engine.analyze(text, level, known, dict_repo)
        lemmas = {r.lemma for r in results}
        assert "shoehorn" not in lemmas
        assert "leaky" not in lemmas


def test_analyze_no_dict_repo() -> None:
    results = engine.analyze("some text", "L2", set(), None)
    assert results == []


def test_analyze_dedup(dict_repo) -> None:
    text = "shoehorn shoehorn shoehorn"
    results = engine.analyze(text, "L2", set(), dict_repo)
    lemmas = [r.lemma for r in results]
    assert lemmas.count("shoehorn") == 1
