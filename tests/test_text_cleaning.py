"""文本预清洗与跳过规则测试（spec.md 4.1）。"""
from bifrost.lang.en import EnEngine

engine = EnEngine()


def test_skip_short_text() -> None:
    assert engine.is_skip("This.") is True


def test_skip_plus_one() -> None:
    assert engine.is_skip("+1") is True


def test_skip_lol() -> None:
    assert engine.is_skip("lol") is True


def test_skip_agreed() -> None:
    assert engine.is_skip("Agreed 100%") is True


def test_skip_pure_number() -> None:
    assert engine.is_skip("12345") is True


def test_skip_pure_symbol() -> None:
    assert engine.is_skip("!!!???") is True


def test_skip_quote_line() -> None:
    assert engine.is_skip("> quoted text here") is True


def test_skip_url_only() -> None:
    text = "https://example.com/very/long/path/here"
    assert engine.is_skip(text) is True


def test_not_skip_normal_text() -> None:
    text = "We tried to shoehorn a legacy ORM into this microservice, and it quickly turned into a maintenance footgun."
    assert engine.is_skip(text) is False


def test_inline_code_stripped() -> None:
    text = "see `code_block` here for more details about the implementation"
    assert engine.is_skip(text) is False


def test_skip_few_words() -> None:
    # 单词数少于 4（长度足够但词数不足）
    assert engine.is_skip("Hello world today") is True
