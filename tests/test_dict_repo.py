"""dict_repo 测试：只读批量主键查询与词频排名。"""
from bifrost.storage.dict_repo import DictRepo


def test_lookup_returns_entries(dict_repo: DictRepo) -> None:
    result = dict_repo.lookup(["shoehorn", "footgun", "missing_word"])
    assert "shoehorn" in result
    assert "footgun" in result
    assert "missing_word" not in result
    assert result["shoehorn"]["short_zh"] == "硬塞进"
    assert result["footgun"]["rank"] == 0  # 未收录


def test_lookup_empty_input(dict_repo: DictRepo) -> None:
    assert dict_repo.lookup([]) == {}


def test_lookup_case_insensitive(dict_repo: DictRepo) -> None:
    result = dict_repo.lookup(["ShoeHorn", "RUN"])
    assert "shoehorn" in result
    assert "run" in result


def test_rank_is_min_of_nonzero(dict_repo: DictRepo) -> None:
    # shoehorn: bnc=6000, frq=6000 -> rank=6000
    assert dict_repo.get_rank("shoehorn") == 6000
    # footgun: bnc=0, frq=0 -> rank=0
    assert dict_repo.get_rank("footgun") == 0


def test_missing_word_rank_zero(dict_repo: DictRepo) -> None:
    assert dict_repo.get_rank("nonexistent_word") == 0
