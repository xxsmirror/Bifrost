"""Bifrost 语言引擎层：语言无关核心，多语种扩展点。"""
from bifrost.lang.base import BaseLangEngine, WordInfo
from bifrost.lang.registry import get_engine, register_engine

__all__ = ["BaseLangEngine", "WordInfo", "get_engine", "register_engine"]
