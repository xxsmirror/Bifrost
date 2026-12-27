"""Bifrost 存储层：三库物理分离（user.db / cache.db / ecdict.db）。

严禁混表：user.db 仅存个人资产，cache.db 仅存可再生缓存，
ecdict.db 严格只读按需查询。
"""
from bifrost.storage.user_repo import UserRepo
from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.dict_repo import DictRepo

__all__ = ["UserRepo", "CacheRepo", "DictRepo"]
