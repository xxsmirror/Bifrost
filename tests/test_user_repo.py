"""user_repo 测试：已掌握词、收藏夹、设置、脱敏导出与合并导入。"""
import json

from bifrost.storage.user_repo import UserRepo


def test_known_words_roundtrip(user_repo: UserRepo) -> None:
    user_repo.add_known_word("en", "shoehorn")
    assert user_repo.is_known("en", "shoehorn") is True
    assert user_repo.is_known("en", "ShoeHorn") is True  # 大小写不敏感
    user_repo.remove_known_word("en", "shoehorn")
    assert user_repo.is_known("en", "shoehorn") is False


def test_get_known_words(user_repo: UserRepo) -> None:
    user_repo.add_known_word("en", "shoehorn")
    user_repo.add_known_word("en", "footgun")
    known = user_repo.get_known_words("en")
    assert known == {"shoehorn", "footgun"}


def test_default_settings(user_repo: UserRepo) -> None:
    settings = user_repo.get_all_settings()
    assert settings["difficulty"] == "L2"
    assert settings["theme"] == "auto"
    assert settings["gist_mode"] == "subtle"


def test_set_setting(user_repo: UserRepo) -> None:
    user_repo.set_setting("difficulty", "L3")
    assert user_repo.get_setting("difficulty") == "L3"


def test_bookmarks(user_repo: UserRepo) -> None:
    user_repo.add_bookmark("en", "footgun", "坑己设计", note="坑己设计", context="原文")
    bms = user_repo.get_bookmarks("en")
    assert len(bms) == 1
    assert bms[0]["term"] == "footgun"


def test_random_bookmark(user_repo: UserRepo) -> None:
    user_repo.add_bookmark("en", "footgun", "坑己设计", context="原文")
    bm = user_repo.get_random_bookmark("en")
    assert bm is not None
    assert bm["term"] == "footgun"


def test_export_no_api_key(user_repo: UserRepo) -> None:
    user_repo.add_known_word("en", "shoehorn")
    user_repo.add_bookmark("en", "footgun", "坑", context="原文")
    data = user_repo.export_json()
    serialized = json.dumps(data, ensure_ascii=False)
    # 脱敏：不含任何 API Key 痕迹
    assert "api_key" not in serialized.lower()
    assert "YOUR_" not in serialized
    assert "authorization" not in serialized.lower()
    assert data["known_words"][0]["lemma"] == "shoehorn"
    assert len(data["bookmarks"]) == 1


def test_import_merge_keeps_existing(user_repo: UserRepo) -> None:
    # 已存在 shoehorn，导入应保留且不重复
    user_repo.add_known_word("en", "shoehorn")
    data = {
        "known_words": [
            {"lang": "en", "lemma": "shoehorn", "created_at": 100},
            {"lang": "en", "lemma": "footgun", "created_at": 200},
        ],
        "bookmarks": [
            {"lang": "en", "term": "footgun", "meaning": "坑", "context": "原文"},
        ],
        "settings": {"difficulty": "L3"},
    }
    stats = user_repo.import_json(data)
    assert stats["known_words_added"] == 1  # 只有 footgun 新增
    assert stats["bookmarks_added"] == 1
    assert user_repo.is_known("en", "shoehorn")
    assert user_repo.is_known("en", "footgun")
    assert user_repo.get_setting("difficulty") == "L3"
    # 不重复
    assert len(user_repo.get_known_words("en")) == 2


def test_import_merge_idempotent(user_repo: UserRepo) -> None:
    data = {
        "known_words": [{"lang": "en", "lemma": "shoehorn", "created_at": 100}],
    }
    first = user_repo.import_json(data)
    second = user_repo.import_json(data)
    assert first["known_words_added"] == 1
    assert second["known_words_added"] == 0  # 再次导入不新增
