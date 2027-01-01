"""API 请求/响应模型定义。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AnalyzeItem(BaseModel):
    """单个分析段落：id 与 text 均必填且为非空字符串。"""
    id: str = Field(min_length=1)
    text: str = Field(min_length=1)


class AnalyzeLocalRequest(BaseModel):
    lang: str = "en"
    difficulty: str = "L2"
    items: list[AnalyzeItem]


class AnalyzeLLMRequest(BaseModel):
    lang: str = "en"
    items: list[AnalyzeItem]


class KnownWordRequest(BaseModel):
    lang: str = "en"
    lemma: str


class BookmarkRequest(BaseModel):
    lang: str = "en"
    term: str
    lemma: str = ""
    meaning: str = ""
    note: str = ""
    context: str = ""
    source_host: str = ""
    capture_type: Literal["word", "sentence"] = "word"
    sentence: str = ""
    gist_zh: str = ""
    page_title: str = ""
    source_url: str = ""
    source: str = ""


class SettingsUpdate(BaseModel):
    difficulty: Literal["L0", "L1", "L2", "L3"] | None = None
    gist_mode: Literal["show", "subtle", "alt_hold", "hide"] | None = None
    odin_collab_enabled: bool | None = None
