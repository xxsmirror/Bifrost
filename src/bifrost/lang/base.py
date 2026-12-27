"""语言引擎抽象基类：所有语种引擎必须实现此接口。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

from bifrost.storage.dict_repo import DictRepo


@dataclass
class WordInfo:
    """单个难词标注结果。"""
    term: str          # 原文词或短语
    lemma: str         # 还原后的词元小写
    short_zh: str      # 2-6 字贴合语境中文义
    note: str = ""     # 黑话/隐喻补充说明（15 字内）
    source: str = "dict"  # dict | slang | cache


class BaseLangEngine(ABC):
    """语言引擎抽象基类。"""

    lang: str = ""

    @abstractmethod
    def is_skip(self, text: str) -> bool:
        """预清洗判定：是否应跳过该段落（0 Token 拦截）。"""
        ...

    @abstractmethod
    def analyze(
        self,
        text: str,
        difficulty: str,
        known_words: set[str],
        dict_repo: DictRepo | None,
    ) -> list[WordInfo]:
        """分析段落，返回本地词典能标注的难词列表（不含 LLM 黑话）。"""
        ...

    @staticmethod
    def difficulty_rank_threshold(difficulty: str) -> int:
        """L0-L3 对应的词频排名跳过阈值。"""
        return {
            "L0": 500,
            "L1": 2000,
            "L2": 5000,
            "L3": 9000,
        }.get(difficulty, 5000)
