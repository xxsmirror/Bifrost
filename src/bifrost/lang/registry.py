"""语种注册表与回退调度。"""
from __future__ import annotations

from bifrost.lang.base import BaseLangEngine
from bifrost.lang.en import EnEngine
from bifrost.lang.generic import GenericEngine

# 语种 -> 引擎工厂
_ENGINE_FACTORIES = {
    "en": lambda: EnEngine(),
}


def get_engine(lang: str) -> BaseLangEngine:
    """根据语种返回引擎实例；未知语种回退到 GenericEngine。"""
    factory = _ENGINE_FACTORIES.get(lang)
    if factory is not None:
        return factory()
    return GenericEngine(lang)


def register_engine(lang: str, factory) -> None:
    """注册自定义语种引擎（供未来扩展日/韩专用引擎）。"""
    _ENGINE_FACTORIES[lang] = factory
