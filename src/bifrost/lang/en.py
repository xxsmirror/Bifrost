"""英语引擎：本地词形还原 + ECDICT 离线词典 + 词频分级 + 已掌握词过滤。

不引入 NLTK/spaCy，按 spec.md 4.1-4.3 实现轻量词形还原与难度分级。
"""
from __future__ import annotations

import re
from typing import Any

from bifrost.lang.base import BaseLangEngine, WordInfo
from bifrost.storage.dict_repo import DictRepo

_URL_RE = re.compile(r"https?://\S+")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")

# 常见虚词（L0 跳过：冠词/介词/代词/连词/助动词）
_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "of", "at", "by", "for", "with",
    "about", "against", "between", "into", "through", "during", "before", "after",
    "above", "below", "to", "from", "up", "down", "in", "out", "on", "off", "over",
    "under", "again", "further", "then", "once", "here", "there", "when", "where",
    "why", "how", "all", "any", "both", "each", "few", "more", "most", "other",
    "some", "such", "no", "nor", "not", "only", "own", "same", "so", "than", "too",
    "very", "can", "will", "just", "should", "now", "i", "me", "my", "we", "us",
    "our", "you", "your", "he", "him", "his", "she", "her", "it", "its", "they",
    "them", "their", "this", "that", "these", "those", "what", "which", "who",
    "whom", "am", "is", "are", "was", "were", "be", "been", "being", "have",
    "has", "had", "having", "do", "does", "did", "doing", "would", "could",
    "ought", "i'm", "i've", "i'll", "i'd", "you're", "you've", "you'll",
}

# 极简不规则动词/名词小表：变形 -> 原形
_IRREGULAR: dict[str, str] = {
    "went": "go", "gone": "go", "goes": "go",
    "built": "build", "building": "build",
    "ran": "run", "running": "run",
    "mice": "mouse", "men": "man", "women": "woman",
    "children": "child", "feet": "foot", "teeth": "tooth",
    "geese": "goose", "lice": "louse",
    "wore": "wear", "worn": "wear", "wearing": "wear",
    "tore": "tear", "torn": "tear",
    "bore": "bear", "born": "bear",
    "swore": "swear", "sworn": "swear",
    "knew": "know", "known": "know", "knowing": "know",
    "grew": "grow", "grown": "grow", "growing": "grow",
    "threw": "throw", "thrown": "throw", "throwing": "throw",
    "blew": "blow", "blown": "blow",
    "drove": "drive", "driven": "drive",
    "rode": "ride", "ridden": "ride",
    "wrote": "write", "written": "write", "writing": "write",
    "spoke": "speak", "spoken": "speak",
    "broke": "break", "broken": "break", "breaking": "break",
    "chose": "choose", "chosen": "choose",
    "rose": "rise", "risen": "rise",
    "ate": "eat", "eaten": "eat",
    "gave": "give", "given": "give",
    "took": "take", "taken": "take",
    "came": "come", "made": "make", "made": "make",
    "saw": "see", "seen": "see",
    "said": "say", "saying": "say",
    "found": "find", "finding": "find",
    "told": "tell", "telling": "tell",
    "asked": "ask", "asking": "ask",
    "seemed": "seem", "seeming": "seem",
    "helped": "help", "helping": "help",
    "worked": "work", "working": "work",
    "played": "play", "playing": "play",
    "looked": "look", "looking": "look",
    "started": "start", "starting": "start",
    "meant": "mean", "meaning": "mean",
    "kept": "keep", "keeping": "keep",
    "left": "leave", "leaving": "leave",
    "felt": "feel", "feeling": "feel",
    "held": "hold", "holding": "hold",
    "met": "meet", "meeting": "meet",
    "paid": "pay", "paying": "pay",
    "sent": "send", "sending": "send",
    "spent": "spend", "spending": "spend",
    "lost": "lose", "losing": "lose",
    "won": "win", "winning": "win",
    "sat": "sit", "sitting": "sit",
    "stood": "stand", "standing": "stand",
    "understood": "understand", "heard": "hear", "hearing": "hear",
    "thought": "think", "thinking": "think",
    "wanted": "want", "wanting": "want",
    "used": "use", "using": "use",
    "added": "add", "adding": "add",
    "turned": "turn", "turning": "turn",
    "learned": "learn", "learning": "learn",
    "shown": "show", "showing": "show",
    "drawn": "draw", "drawing": "draw",
    "lain": "lie", "lying": "lie",
    "sank": "sink", "sunk": "sink",
    "hung": "hang", "stuck": "stick", "struck": "strike",
    "sung": "sing", "rung": "ring", "swum": "swim",
    "drunk": "drink", "rang": "ring", "clung": "cling",
    "laid": "lay", "lying": "lay",
}


class EnEngine(BaseLangEngine):
    """英语引擎：轻量词形还原 + ECDICT + 词频分级。"""

    lang = "en"

    def is_skip(self, text: str) -> bool:
        """预清洗判定（spec.md 4.1）。"""
        cleaned = _URL_RE.sub(" ", text)
        cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
        stripped = cleaned.strip()
        if stripped and not re.search(r"[A-Za-z\u4e00-\u9fff]", stripped):
            return True
        if len(stripped) < 12:
            return True
        words = _WORD_RE.findall(cleaned)
        if len(words) < 4:
            return True
        if stripped.startswith(">") and len(stripped) < 20:
            return True
        return False

    def _tokenize(self, text: str) -> list[str]:
        """提取英文单词并小写化。"""
        return [w.lower() for w in _WORD_RE.findall(text)]

    def _lemmatize(self, word: str, dict_lookup: dict[str, dict[str, Any]]) -> str:
        """轻量词形还原（spec.md 4.2），命中即停。"""
        if not word:
            return word
        # 1. 原词小写直接查表
        if word in dict_lookup:
            return word
        # 2. 内置不规则表
        if word in _IRREGULAR:
            return _IRREGULAR[word]
        # 3. 规则后缀剥离
        candidates: list[str] = []
        if word.endswith("ies") and len(word) > 4:
            candidates.append(word[:-3] + "y")
        if word.endswith("ied") and len(word) > 4:
            candidates.append(word[:-3] + "y")
        if word.endswith("es") and len(word) > 3:
            candidates.append(word[:-2])
        if word.endswith("ed") and len(word) > 3:
            candidates.append(word[:-1])          # -e
            candidates.append(word[:-2])          # 直接去
            if len(word) > 4 and word[-3] == word[-4]:  # 双写辅音
                candidates.append(word[:-2])
        if word.endswith("ing") and len(word) > 4:
            candidates.append(word[:-3])          # 直接去
            candidates.append(word[:-3] + "e")    # -e
            if len(word) > 5 and word[-4] == word[-5]:  # 双写辅音
                candidates.append(word[:-3])
        if word.endswith("s") and len(word) > 2:
            candidates.append(word[:-1])
        for cand in candidates:
            if cand in dict_lookup:
                return cand
            if cand in _IRREGULAR:
                return _IRREGULAR[cand]
        return word

    def analyze(
        self,
        text: str,
        difficulty: str,
        known_words: set[str],
        dict_repo: DictRepo | None,
    ) -> list[WordInfo]:
        """分析段落，返回本地词典能标注的难词（spec.md 4.3）。"""
        if dict_repo is None:
            return []
        threshold = self.difficulty_rank_threshold(difficulty)
        tokens = self._tokenize(text)
        if not tokens:
            return []
        lookup = dict_repo.lookup(tokens)
        results: list[WordInfo] = []
        seen: set[str] = set()
        for token in tokens:
            lemma = self._lemmatize(token, lookup)
            # 已掌握词：任何档位一律跳过
            if lemma in known_words:
                continue
            if lemma in seen:
                continue
            entry = lookup.get(lemma)
            if entry is None:
                continue
            rank = entry["rank"]
            # 虚词（L0 跳过）
            if difficulty == "L0" and lemma in _STOPWORDS:
                continue
            # 词频分级：跳过 rank <= threshold 的常见词
            if rank and rank <= threshold:
                continue
            # rank == 0 表示极生僻/未收录，标注
            seen.add(lemma)
            results.append(
                WordInfo(
                    term=token,
                    lemma=lemma,
                    short_zh=entry["short_zh"],
                    note="",
                    source="dict",
                )
            )
        return results
