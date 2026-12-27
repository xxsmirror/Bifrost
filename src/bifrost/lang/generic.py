"""通用轻装引擎：日/韩等语种第一版先走纯 LLM 爆破。

暂不实现本地词形还原与离线词典查询，仅做基础预清洗跳过。
"""
from __future__ import annotations

import re

from bifrost.lang.base import BaseLangEngine, WordInfo
from bifrost.storage.dict_repo import DictRepo

_URL_RE = re.compile(r"https?://\S+")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")


class GenericEngine(BaseLangEngine):
    """日/韩等通用引擎（第一版仅预清洗，其余交给 LLM）。"""

    def __init__(self, lang: str) -> None:
        self.lang = lang

    def is_skip(self, text: str) -> bool:
        cleaned = _URL_RE.sub(" ", text)
        cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
        stripped = cleaned.strip()
        if len(stripped) < 12:
            return True
        if stripped.startswith(">") and len(stripped) < 20:
            return True
        return False

    def analyze(
        self,
        text: str,
        difficulty: str,
        known_words: set[str],
        dict_repo: DictRepo | None,
    ) -> list[WordInfo]:
        # 通用引擎第一版不查本地词典，返回空列表，交给 LLM
        return []
