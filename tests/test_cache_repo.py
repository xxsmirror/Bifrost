"""cache_repo 测试：段落缓存读写。"""
from bifrost.storage.cache_repo import CacheRepo


def test_segment_cache_roundtrip(cache_repo: CacheRepo) -> None:
    words = [["shoehorn", "硬塞进", ""], ["footgun", "坑己设计", "坑己设计"]]
    cache_repo.set_segment("hash1", "en", "大意", words, "zhipu_glm_flash")
    got = cache_repo.get_segment("hash1", "en")
    assert got is not None
    assert got["gist"] == "大意"
    assert got["provider"] == "zhipu_glm_flash"
    assert got["words"] == words


def test_segment_cache_miss(cache_repo: CacheRepo) -> None:
    assert cache_repo.get_segment("nope", "en") is None


def test_segment_cache_overwrite(cache_repo: CacheRepo) -> None:
    cache_repo.set_segment("h", "en", "old", [], "p1")
    cache_repo.set_segment("h", "en", "new", [], "p2")
    got = cache_repo.get_segment("h", "en")
    assert got["gist"] == "new"
    assert got["provider"] == "p2"


def test_stats(cache_repo: CacheRepo) -> None:
    cache_repo.set_segment("h1", "en", "g", [], "p")
    stats = cache_repo.stats()
    assert stats["segments_cached"] == 1
