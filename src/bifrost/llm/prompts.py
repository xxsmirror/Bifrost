"""按语种加载极简压缩提示词与 JSON 解析修复。"""
from __future__ import annotations

import json
import re
from typing import Any

# 英语 System Prompt（spec.md 6.1，约 130 Token）
_EN_SYSTEM_PROMPT = (
    "你是外语社区阅读辅助器。对输入的编号英文段落，仅输出合法 JSON 数组，"
    "严禁输出任何解释或多余文字。\n"
    '每项格式：{"i":编号,"g":"1-2句接地气的大白话，完整概括全段主要意思，不要只翻译第一句",'
    '"w":[["原文词或短语","2-6字贴合语境中文义","可选:若为黑话/隐喻补15字内解释"]]}\n'
    "规则：\n"
    "1. 跳过普通初高中基础词；重点抓生僻词、熟词僻义、俚语、缩写和圈内黑话。\n"
    '2. 每段最多挑 5 个词；若整段无难点词，"w" 可为空数组 []。\n'
    "3. 大意追求通顺好懂、保留语气，不做书面翻译腔。"
)

# 日语 System Prompt（spec.md 6.2）
_JA_SYSTEM_PROMPT = (
    "你是外语社区阅读辅助器。对输入的编号日语段落，仅输出合法 JSON 数组，"
    "严禁输出任何解释或多余文字。\n"
    '每项格式：{"i":编号,"g":"1-2句接地气的大白话，完整概括全段主要意思，不要只翻译第一句",'
    '"w":[["原文词或短语","假名读音·2-6字中文义","可选:若为黑话/隐喻补15字内解释"]]}\n'
    "规则：\n"
    "1. 跳过普通基础词；重点抓生僻词、熟词僻义、俚语、缩写和圈内黑话。\n"
    '2. 每段最多挑 5 个词；若整段无难点词，"w" 可为空数组 []。\n'
    "3. 大意追求通顺好懂、保留语气，不做书面翻译腔。"
)

# 通用 System Prompt（其他语种）
_GENERIC_SYSTEM_PROMPT = (
    "你是外语社区阅读辅助器。对输入的编号段落，仅输出合法 JSON 数组，"
    "严禁输出任何解释或多余文字。\n"
    '每项格式：{"i":编号,"g":"1-2句接地气的大白话，完整概括全段主要意思，不要只翻译第一句",'
    '"w":[["原文词或短语","2-6字贴合语境中文义","可选:若为黑话/隐喻补15字内解释"]]}\n'
    "规则：\n"
    "1. 跳过普通基础词；重点抓生僻词、熟词僻义、俚语、缩写和圈内黑话。\n"
    '2. 每段最多挑 5 个词；若整段无难点词，"w" 可为空数组 []。\n'
    "3. 大意追求通顺好懂、保留语气，不做书面翻译腔。"
)

_PROMPTS: dict[str, str] = {
    "en": _EN_SYSTEM_PROMPT,
    "ja": _JA_SYSTEM_PROMPT,
}


def get_system_prompt(lang: str) -> str:
    """按语种返回极简压缩提示词。"""
    return _PROMPTS.get(lang, _GENERIC_SYSTEM_PROMPT)


def build_user_message(lang: str, segments: list[dict[str, str]]) -> str:
    """构建用户消息：编号段落列表。"""
    lines: list[str] = []
    for i, seg in enumerate(segments):
        lines.append(f"{i + 1}: {seg['text']}")
    return "\n".join(lines)


def build_messages(lang: str, segments: list[dict[str, str]]) -> list[dict[str, str]]:
    """构建完整的 messages 列表。"""
    return [
        {"role": "system", "content": get_system_prompt(lang)},
        {"role": "user", "content": build_user_message(lang, segments)},
    ]


# ---- JSON 解析修复 --------------------------------------------------------
_FENCE_RE = re.compile(r"```(?:json)?\s*(\[.*?\])\s*```", re.DOTALL)
_ARRAY_RE = re.compile(r"\[.*\]", re.DOTALL)


def extract_json_array(text: str) -> list[dict[str, Any]] | None:
    """从模型输出中提取合法 JSON 数组。

    免费 Lite 模型偶尔会输出带 markdown 围栏或多余解释的文本，
    解析器必须具备自动提取与单条降级容错能力。
    """
    if not text:
        return None

    # 1. 尝试直接解析
    try:
        result = json.loads(text)
        if isinstance(result, list):
            return result
    except (json.JSONDecodeError, TypeError):
        pass

    # 2. 提取 markdown 围栏内的 JSON
    m = _FENCE_RE.search(text)
    if m:
        try:
            result = json.loads(m.group(1))
            if isinstance(result, list):
                return result
        except (json.JSONDecodeError, TypeError):
            pass

    # 3. 正则提取第一个 [...] 块
    m = _ARRAY_RE.search(text)
    if m:
        try:
            result = json.loads(m.group(0))
            if isinstance(result, list):
                return result
        except (json.JSONDecodeError, TypeError):
            pass

    return None


def normalize_index(value: Any) -> int | None:
    """将模型输出的 i 字段安全归一化为 int（兼容字符串 "1" 与整数）。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            return int(raw)
        except ValueError:
            return None
    return None


def _clean_words(raw: Any) -> list[list[str]]:
    """校验并清洗 w 字段：仅保留 [原文词/短语, 中文义, 可选说明] 字符串三元组。"""
    if not isinstance(raw, list):
        return []
    cleaned: list[list[str]] = []
    for entry in raw:
        if isinstance(entry, (list, tuple)):
            if len(entry) < 2:
                continue
            term, short_zh = entry[0], entry[1]
            if not isinstance(term, str) or not isinstance(short_zh, str):
                continue
            if not term.strip() or not short_zh.strip():
                continue
            note = entry[2] if len(entry) > 2 else ""
            if not isinstance(note, str):
                note = ""
            cleaned.append([term.strip(), short_zh.strip(), note.strip()])
        elif isinstance(entry, dict):
            term = entry.get("term")
            short_zh = entry.get("short_zh")
            if not isinstance(term, str) or not isinstance(short_zh, str):
                continue
            if not term.strip() or not short_zh.strip():
                continue
            note = entry.get("note", "")
            if not isinstance(note, str):
                note = ""
            cleaned.append([term.strip(), short_zh.strip(), note.strip()])
    return cleaned


def parse_batch_response(
    text: str, expected_count: int
) -> list[dict[str, Any]]:
    """解析批次响应，返回有效条目列表。

    单条解析失败不影响其他条目；返回空列表表示完全失败。
    每项输出统一为 {"i": int, "g": str, "w": list[list[str]]}。
    """
    items = extract_json_array(text)
    if items is None:
        return []

    valid: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        idx = normalize_index(item.get("i"))
        if idx is None:
            continue
        gist = item.get("g", "")
        if not isinstance(gist, str):
            gist = ""
        valid.append({
            "i": idx,
            "g": gist,
            "w": _clean_words(item.get("w")),
        })
    return valid
