"""英语引擎：本地词形还原 + 离线词典分级 + 已掌握词过滤。

优先使用 dictionary_release.db（entries.level 直接分级 + lemmas 词形映射），
兼容旧版 ecdict.db（词频排名分级），不引入 NLTK/spaCy。
"""
from __future__ import annotations

import re
from typing import Any

from bifrost.lang.base import BaseLangEngine, WordInfo
from bifrost.storage.dict_repo import DictRepo

_URL_RE = re.compile(r"https?://\S+")
_INLINE_CODE_RE = re.compile(r"`[^`]*`")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'\-]*")

# L0 跳过的基础停用词（冠词/介词/代词/连词/be 动词等）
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

# 极简不规则动词/名词小表：变形 -> 原形（lemmas 表未命中时的兜底）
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
    "came": "come", "made": "make",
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
    "laid": "lay",
}

# 难度档位顺序：用户档位为 N 时，只标 level >= N 的词条
_LEVEL_INDEX = {"L0": 0, "L1": 1, "L2": 2, "L3": 3}

# 短语/短语动词最多由几个单词组成（用于按需生成 n-gram 查 entries）
_PHRASE_MAX_WORDS = 4


class EnEngine(BaseLangEngine):
    """英语引擎：lemmas 词形还原 + entries.level 分级 + 已掌握词过滤。"""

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

    @staticmethod
    def _suffix_candidates(word: str) -> list[str]:
        """规则后缀剥离候选（保持原始顺序，去重）。"""
        candidates: list[str] = []
        seen: set[str] = set()

        def add(cand: str) -> None:
            if cand and cand != word and cand not in seen:
                seen.add(cand)
                candidates.append(cand)

        if word.endswith("ies") and len(word) > 4:
            add(word[:-3] + "y")
        if word.endswith("ied") and len(word) > 4:
            add(word[:-3] + "y")
        if word.endswith("es") and len(word) > 3:
            add(word[:-2])
        if word.endswith("ed") and len(word) > 3:
            add(word[:-1])          # -e
            add(word[:-2])          # 直接去
        if word.endswith("ing") and len(word) > 4:
            add(word[:-3])          # 直接去
            add(word[:-3] + "e")    # -e
            if len(word) > 5 and word[-4] == word[-5]:  # 双写辅音 running -> run
                add(word[:-4])
        if word.endswith("s") and len(word) > 2:
            add(word[:-1])
        return candidates

    @classmethod
    def _fallback_candidates(cls, word: str) -> list[str]:
        """lemmas 表未命中时的兜底候选：不规则小表 + 后缀规则。"""
        candidates: list[str] = []
        seen: set[str] = set()

        def add(cand: str) -> None:
            if cand and cand != word and cand not in seen:
                seen.add(cand)
                candidates.append(cand)

        if word in _IRREGULAR:
            add(_IRREGULAR[word])
        for cand in cls._suffix_candidates(word):
            add(cand)
        return candidates

    def _lemmatize(
        self,
        word: str,
        dict_lookup: dict[str, dict[str, Any]],
        lemma_map: dict[str, str] | None = None,
    ) -> str:
        """轻量词形还原：原词直查 -> lemmas 表 -> 不规则小表 -> 后缀规则。"""
        if not word:
            return word
        word = word.lower()
        if word in dict_lookup:
            return word
        if lemma_map and word in lemma_map:
            return lemma_map[word]
        if word in _IRREGULAR:
            return _IRREGULAR[word]
        for cand in self._suffix_candidates(word):
            if cand in dict_lookup:
                return cand
            if lemma_map and cand in lemma_map:
                return lemma_map[cand]
            if cand in _IRREGULAR:
                return _IRREGULAR[cand]
        return word

    def _resolve_lemma(
        self,
        token: str,
        lookup: dict[str, dict[str, Any]],
        lemma_map: dict[str, str],
        fallback_candidates: dict[str, list[str]],
    ) -> str | None:
        """解析 token 对应词元；完全无法落到词表则返回 None。"""
        if token in lemma_map:
            mapped = lemma_map[token]
            if mapped in lookup or token not in lookup:
                return mapped
            return token
        if token in lookup:
            return token
        for cand in fallback_candidates.get(token, []):
            if cand in lookup:
                return cand
            if cand in lemma_map and lemma_map[cand] in lookup:
                return lemma_map[cand]
            if cand in _IRREGULAR and _IRREGULAR[cand] in lookup:
                return _IRREGULAR[cand]
        return None

    def _passes_difficulty(
        self, entry: dict[str, Any], lemma: str, token: str, difficulty: str
    ) -> bool:
        """按词条级别/旧版词频判定当前难度档位是否标注。"""
        stopword = lemma in _STOPWORDS or token in _STOPWORDS
        level = entry.get("level") or ""
        if level:
            user_idx = _LEVEL_INDEX.get(difficulty, 2)
            entry_idx = _LEVEL_INDEX.get(level, 0)
            if entry_idx < user_idx:
                return False
            # L0 档位：标出除极少数基础停用词外的所有词
            if difficulty == "L0" and stopword:
                return False
            return True
        # 旧版 ECDICT：按词频排名阈值过滤
        if difficulty == "L0" and stopword:
            return False
        rank = entry.get("rank", 0)
        threshold = self.difficulty_rank_threshold(difficulty)
        if rank and rank <= threshold:
            return False
        return True

    @staticmethod
    def _to_word_info(term: str, lemma: str, entry: dict[str, Any]) -> WordInfo:
        return WordInfo(
            term=term,
            lemma=lemma,
            short_zh=entry.get("short_zh", ""),
            note="",
            source="dict",
            level=entry.get("level", "") or "",
            full_zh=entry.get("full_zh", ""),
            core_image=entry.get("core_image", ""),
            nuances=entry.get("nuances", ""),
            examples=entry.get("examples", []) or [],
        )

    @staticmethod
    def _collect_phrase_spans(tokens: list[str]) -> dict[str, tuple[int, int]]:
        """生成 n-gram 短语候选及其在句中的 token 区间（保持顺序、去重）。"""
        spans: dict[str, tuple[int, int]] = {}
        count = len(tokens)
        for n in range(2, min(_PHRASE_MAX_WORDS, count) + 1):
            for i in range(count - n + 1):
                span = " ".join(tokens[i : i + n])
                if span not in spans:
                    spans[span] = (i, i + n)
        return spans

    def _prepare_phrase_entries(
        self, token_lists: list[list[str]], dict_repo: DictRepo
    ) -> dict[str, dict[str, Any]]:
        """整批一次性查询短语候选（entry_type='phrase'），避免逐段查库。"""
        if getattr(dict_repo, "schema", "") != "release":
            return {}
        all_spans: list[str] = []
        seen: set[str] = set()
        for tokens in token_lists:
            for span in self._collect_phrase_spans(tokens):
                if span not in seen:
                    seen.add(span)
                    all_spans.append(span)
        if not all_spans:
            return {}
        return dict_repo.lookup(all_spans)

    def _analyze_phrases(
        self,
        raw_tokens: list[str],
        tokens: list[str],
        difficulty: str,
        known_lower: set[str],
        seen: set[str],
        phrase_entries: dict[str, dict[str, Any]],
    ) -> list[WordInfo]:
        """使用整批预查的词条标注短语/短语动词（entry_type='phrase'）。"""
        if not phrase_entries:
            return []
        results: list[WordInfo] = []
        for phrase, (start, end) in self._collect_phrase_spans(tokens).items():
            entry = phrase_entries.get(phrase)
            if not entry or entry.get("entry_type") != "phrase":
                continue
            if phrase in known_lower or phrase in seen:
                continue
            if not self._passes_difficulty(entry, phrase, phrase, difficulty):
                continue
            seen.add(phrase)
            results.append(self._to_word_info(" ".join(raw_tokens[start:end]), phrase, entry))
        return results

    def _analyze_tokens(
        self,
        raw_tokens: list[str],
        tokens: list[str],
        difficulty: str,
        known_lower: set[str],
        lookup: dict[str, dict[str, Any]],
        lemma_map: dict[str, str],
        fallback_candidates: dict[str, list[str]],
        phrase_entries: dict[str, dict[str, Any]],
    ) -> list[WordInfo]:
        results: list[WordInfo] = []
        seen: set[str] = set()
        for raw, token in zip(raw_tokens, tokens):
            lemma = self._resolve_lemma(token, lookup, lemma_map, fallback_candidates)
            if lemma is None:
                continue
            # 已掌握词：任何档位一律跳过
            if token in known_lower or lemma in known_lower:
                continue
            if lemma in seen:
                continue
            entry = lookup.get(lemma)
            if entry is None:
                continue
            if not self._passes_difficulty(entry, lemma, token, difficulty):
                continue
            seen.add(lemma)
            results.append(self._to_word_info(raw, lemma, entry))
        results.extend(
            self._analyze_phrases(raw_tokens, tokens, difficulty, known_lower, seen, phrase_entries)
        )
        return results

    def analyze_batch(
        self,
        texts: list[str],
        difficulty: str,
        known_words: set[str],
        dict_repo: DictRepo | None,
    ) -> list[list[WordInfo]]:
        """批量分析多段文本：整批共享词典查询，大幅减少 SQLite 往返次数。"""
        if dict_repo is None:
            return [[] for _ in texts]
        raw_lists = [_WORD_RE.findall(text) for text in texts]
        token_lists = [[w.lower() for w in raw] for raw in raw_lists]
        unique_tokens = list(dict.fromkeys(token for tokens in token_lists for token in tokens))
        if not unique_tokens:
            return [[] for _ in texts]
        known_lower = {w.lower() for w in known_words}

        # 1. 词形还原优先查 lemmas 表（整批一次批量主键查询）
        lemma_map = dict_repo.lemmatize(unique_tokens)

        # 2. 一次性批量查询原词 + lemmas 映射词元
        base_candidates = list(dict.fromkeys(unique_tokens + list(lemma_map.values())))
        lookup = dict_repo.lookup(base_candidates)

        # 3. 仅对词表未覆盖的 token 走不规则表/后缀规则兜底，再按需补查
        fallback_candidates: dict[str, list[str]] = {}
        extra_candidates: list[str] = []
        for token in unique_tokens:
            if token in lookup or token in lemma_map:
                continue
            cands = self._fallback_candidates(token)
            if cands:
                fallback_candidates[token] = cands
                extra_candidates.extend(cands)
        if extra_candidates:
            extra = dict_repo.lookup(list(dict.fromkeys(extra_candidates)))
            lookup.update(extra)

        # 4. 短语/短语动词（entry_type='phrase'）：整批一次性 n-gram 主键查询
        phrase_entries = self._prepare_phrase_entries(token_lists, dict_repo)

        return [
            self._analyze_tokens(
                raw_tokens,
                tokens,
                difficulty,
                known_lower,
                lookup,
                lemma_map,
                fallback_candidates,
                phrase_entries,
            )
            if raw_tokens
            else []
            for raw_tokens, tokens in zip(raw_lists, token_lists)
        ]

    def analyze(
        self,
        text: str,
        difficulty: str,
        known_words: set[str],
        dict_repo: DictRepo | None,
    ) -> list[WordInfo]:
        """分析段落，返回本地词典能标注的难词（spec.md 4.2/4.3）。"""
        return self.analyze_batch([text], difficulty, known_words, dict_repo)[0]
