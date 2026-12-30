"""API 请求/响应模型定义。"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class AnalyzeLocalRequest(BaseModel):
    lang: str = "en"
    difficulty: str = "L2"
    items: list[dict[str, str]]  # [{"id": "p1", "text": "..."}]


class AnalyzeLLMRequest(BaseModel):
    lang: str = "en"
    items: list[dict[str, str]]  # [{"id": "p1", "text": "..."}]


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
    difficulty: str | None = None
    theme: str | None = None
    gist_mode: str | None = None
    odin_collab_enabled: bool | None = None
