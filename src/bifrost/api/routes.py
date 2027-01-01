"""HTTP 接口与 WebSocket 端点（浏览器 & 桌宠通用）。

严格回环监听：CORS 仅放行 chrome-extension://、edge-extension:// 与 127.0.0.1/localhost。
"""
from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect

from bifrost import __version__
from bifrost.api.schemas import (
    AnalyzeItem,
    AnalyzeLLMRequest,
    AnalyzeLocalRequest,
    BookmarkRequest,
    KnownWordRequest,
    SettingsUpdate,
)
from bifrost.config import get_config
from bifrost.events import event_bus
from bifrost.lang.registry import get_engine
from bifrost.llm.prompts import normalize_index
from bifrost.llm.router import LLMRouter
from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.dict_repo import DictRepo
from bifrost.storage.user_repo import UserRepo

logger = logging.getLogger("bifrost.api")


@dataclass
class RouterDeps:
    """路由依赖：存储所有 repo 与 router 实例及进程内统计计数器。"""
    user_repo: UserRepo
    cache_repo: CacheRepo
    dict_repo: DictRepo
    llm_router: LLMRouter
    cache_hits: int = 0
    llm_calls: int = 0


def get_deps(app_state: Any) -> RouterDeps:
    """从 app.state 获取依赖。"""
    return app_state


def _parse_since(value: str | None) -> int | None:
    """解析 ISO 时间戳参数为 Unix 毫秒；非法格式返回 400。"""
    if value is None or not value.strip():
        return None
    raw = value.strip()
    if raw.endswith(("Z", "z")):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid since ISO timestamp") from exc
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def _max_items_per_batch() -> int:
    """服务端防呆：单批段落数上限（读取 config batching.max_items_per_batch）。"""
    try:
        value = get_config().batching.get("max_items_per_batch", 10)
        return max(1, int(value))
    except Exception:
        return 10


def _word_identifiers(word: Any) -> set[str]:
    """提取词条的可比较标识（term / lemma 小写）。"""
    ids: set[str] = set()
    if isinstance(word, (list, tuple)):
        if word:
            ids.add(str(word[0]).strip().lower())
    elif isinstance(word, dict):
        for key in ("lemma", "term"):
            value = word.get(key)
            if value:
                ids.add(str(value).strip().lower())
    return ids


def _filter_known_words(words: list[Any], known_lower: set[str]) -> list[Any]:
    """按 known_words 过滤已掌握词（同时匹配 lemma 与 term 小写）。"""
    if not known_lower:
        return list(words)
    return [w for w in words if not (_word_identifiers(w) & known_lower)]


def _match_llm_results(
    items: list[AnalyzeItem], llm_results: list[dict[str, Any]]
) -> list[dict[str, Any] | None]:
    """将模型输出按位置对齐到请求段落，兼容字符串 i 与 0/1 起始偏移。"""
    n = len(items)
    paired: list[tuple[int, dict[str, Any]]] = []
    for r in llm_results or []:
        if not isinstance(r, dict):
            continue
        idx = normalize_index(r.get("i"))
        if idx is None:
            continue
        paired.append((idx, r))
    matched: list[dict[str, Any] | None] = [None] * n
    if not paired:
        return matched
    indices = [idx for idx, _ in paired]
    if all(1 <= idx <= n for idx in indices):
        offset = 1
    elif all(0 <= idx < n for idx in indices):
        offset = 0
    else:
        offset = 1 if any(1 <= idx <= n for idx in indices) else 0
    for idx, result in paired:
        pos = idx - offset
        if 0 <= pos < n and matched[pos] is None:
            matched[pos] = result
    return matched


def _ws_origin_allowed(origin: str | None) -> bool:
    """WebSocket 握手鉴权：放行无 Origin 与浏览器扩展来源，拒绝普通网页来源。"""
    if origin is None or not origin.strip():
        return True
    value = origin.strip().lower()
    return value.startswith(("chrome-extension://", "edge-extension://"))


def _text_hash(lang: str, text: str) -> str:
    """计算段落文本哈希（SHA256(lang + '|' + normalized_text)）。"""
    normalized = " ".join(text.split())
    return hashlib.sha256(f"{lang}|{normalized}".encode("utf-8")).hexdigest()


def create_router(deps: RouterDeps) -> APIRouter:
    """创建 API 路由实例。"""
    router = APIRouter()


    # ---- GET /api/health -------------------------------------------------
    @router.get("/api/health")
    async def health() -> dict[str, Any]:
        """健康检查：插件图标状态、桌宠心跳、查看今日省流统计。"""
        return {
            "status": "ok",
            "version": __version__,
            "difficulty": deps.user_repo.get_setting("difficulty") or "L2",
            "active_providers": deps.llm_router.active_providers,
            "mode": getattr(deps.llm_router, "mode", "standalone"),
            "odin_available": bool(getattr(deps.llm_router, "odin_available", False)),
            "stats": {
                "cache_hits": deps.cache_hits,
                "llm_calls": deps.llm_calls,
            },
        }


    # ---- POST /api/analyze/local -----------------------------------------
    @router.post("/api/analyze/local")
    async def analyze_local(req: AnalyzeLocalRequest) -> dict[str, Any]:
        """阶段一：毫秒级离线爆破（本地词典 + 已掌握词过滤 + 缓存命中）。"""
        engine = get_engine(req.lang)
        known = deps.user_repo.get_known_words(req.lang)
        known_lower = {w.strip().lower() for w in known if w and w.strip()}
        results: list[dict[str, Any]] = []

        # 先整批查词（整批共享 SQLite 往返），再逐段合并缓存
        skipped_flags = [engine.is_skip(item.text) for item in req.items]
        active_texts = [
            item.text
            for item, skipped in zip(req.items, skipped_flags)
            if not skipped
        ]
        batch_fn = getattr(engine, "analyze_batch", None)
        if callable(batch_fn):
            active_words = batch_fn(active_texts, req.difficulty, known, deps.dict_repo)
        else:
            active_words = [
                engine.analyze(text, req.difficulty, known, deps.dict_repo)
                for text in active_texts
            ]
        active_iter = iter(active_words)

        for item, skipped in zip(req.items, skipped_flags):
            item_id = item.id
            text = item.text

            # 预清洗跳过
            if skipped:
                results.append({"id": item_id, "skipped": True, "cache_hit": False, "gist": "", "words": []})
                continue

            # 无论是否命中缓存，都按最新 difficulty 执行本地词典查词
            local_words = _filter_known_words(
                [
                    {
                        "term": w.term,
                        "lemma": w.lemma,
                        "short_zh": w.short_zh,
                        "note": w.note,
                        "source": w.source,
                        "level": w.level,
                        "full_zh": w.full_zh,
                        "core_image": w.core_image,
                        "nuances": w.nuances,
                        "examples": w.examples,
                    }
                    for w in next(active_iter)
                ],
                known_lower,
            )

            # 查缓存：命中时合并 LLM 缓存的 gist/words，但绝不跳过本地词典
            thash = _text_hash(req.lang, text)
            cached = deps.cache_repo.get_segment(thash, req.lang)
            if cached is not None:
                deps.cache_hits += 1
                cached_words = list(cached.get("words") or [])
                llm_keys: set[str] = set()
                for cw in cached_words:
                    llm_keys |= _word_identifiers(cw)
                merged_words = list(cached_words)
                for lw in local_words:
                    if lw["lemma"].lower() in llm_keys or lw["term"].lower() in llm_keys:
                        continue  # 同一词条优先保留 LLM 的语境释义/黑话说明
                    merged_words.append(lw)
                results.append({
                    "id": item_id,
                    "skipped": False,
                    "cache_hit": True,
                    "gist": cached["gist"],
                    "words": _filter_known_words(merged_words, known_lower),
                })
                continue

            results.append({
                "id": item_id,
                "skipped": False,
                "cache_hit": False,
                "gist": "",
                "words": local_words,
            })

        return {"results": results}


    # ---- POST /api/analyze/llm -------------------------------------------
    @router.post("/api/analyze/llm")
    async def analyze_llm(req: AnalyzeLLMRequest) -> dict[str, Any]:
        """阶段二：异步微批补全黑话与大意。"""
        if not req.items:
            return {"provider": "", "llm_status": "ok", "results": []}

        max_items = _max_items_per_batch()
        if len(req.items) > max_items:
            raise HTTPException(
                status_code=400,
                detail=f"too many items in batch (max {max_items})",
            )

        segments = [{"id": item.id, "text": item.text} for item in req.items]
        provider, status, llm_results = await deps.llm_router.analyze(req.lang, segments)
        if status == "ok":
            deps.llm_calls += 1

        matched = _match_llm_results(req.items, llm_results)

        # 写入缓存（保持原始 LLM 词条，用户已掌握词仅在响应阶段过滤）
        if status == "ok":
            for item, r in zip(req.items, matched):
                if r is None:
                    continue
                words = r.get("w") if isinstance(r.get("w"), list) else []
                deps.cache_repo.set_segment(
                    _text_hash(req.lang, item.text),
                    req.lang,
                    str(r.get("g") or ""),
                    words,
                    provider,
                )

        # 合并结果并按 known_words 统一过滤
        known = deps.user_repo.get_known_words(req.lang)
        known_lower = {w.strip().lower() for w in known if w and w.strip()}
        results: list[dict[str, Any]] = []
        for item, r in zip(req.items, matched):
            if r is not None:
                words = r.get("w") if isinstance(r.get("w"), list) else []
                results.append({
                    "id": item.id,
                    "gist": str(r.get("g") or ""),
                    "words": _filter_known_words(words, known_lower),
                })
            else:
                results.append({"id": item.id, "gist": "", "words": []})

        return {"provider": provider, "llm_status": status, "results": results}


    # ---- POST /api/words/known -------------------------------------------
    @router.post("/api/words/known")
    async def add_known_word(req: KnownWordRequest) -> dict[str, Any]:
        """标记"认识了"：写入 user.db 并广播 word_known 事件。"""
        deps.user_repo.add_known_word(req.lang, req.lemma)
        total = len(deps.user_repo.get_known_words(req.lang))
        await event_bus.broadcast({
            "type": "word_known",
            "lang": req.lang,
            "lemma": req.lemma,
            "total_known": total,
        })
        return {"ok": True, "total_known": total}


    # ---- DELETE /api/words/known -----------------------------------------
    @router.delete("/api/words/known")
    async def remove_known_word(req: KnownWordRequest) -> dict[str, Any]:
        """撤销"认识了"。"""
        deps.user_repo.remove_known_word(req.lang, req.lemma)
        return {"ok": True}


    # ---- POST /api/bookmarks ---------------------------------------------
    @router.post("/api/bookmarks")
    async def add_bookmark(req: BookmarkRequest) -> dict[str, Any]:
        """星标收藏好词好句（强制连带原句与来源上下文）。"""
        bid = deps.user_repo.add_bookmark(
            req.lang,
            req.term,
            req.meaning,
            req.note,
            req.context,
            req.source_host,
            capture_type=req.capture_type,
            sentence=req.sentence,
            gist_zh=req.gist_zh,
            page_title=req.page_title,
            source_url=req.source_url,
            source=req.source,
            lemma=req.lemma,
        )
        await event_bus.broadcast({
            "type": "bookmark_added",
            "lang": req.lang,
            "term": req.term,
        })
        return {"ok": True, "id": bid}


    # ---- GET /api/bookmarks ----------------------------------------------
    @router.get("/api/bookmarks")
    async def get_bookmarks(lang: str | None = None) -> dict[str, Any]:
        """获取收藏列表。"""
        return {"bookmarks": deps.user_repo.get_bookmarks(lang)}


    # ---- GET /api/bookmarks/random ---------------------------------------
    @router.get("/api/bookmarks/random")
    async def get_random_bookmark(lang: str | None = None) -> dict[str, Any]:
        """随机抽查一条收藏（供桌宠复习）。"""
        bm = deps.user_repo.get_random_bookmark(lang)
        return {"bookmark": bm}


    # ---- GET /api/settings -----------------------------------------------
    @router.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        """读取用户偏好设置。"""
        return {"settings": deps.user_repo.get_all_settings()}


    # ---- PATCH /api/settings ---------------------------------------------
    @router.patch("/api/settings")
    async def update_settings(req: SettingsUpdate) -> dict[str, Any]:
        """全局切换难度、大意显隐方式。"""
        updates: dict[str, str] = {}
        if req.difficulty is not None:
            deps.user_repo.set_setting("difficulty", req.difficulty)
            updates["difficulty"] = req.difficulty
        if req.gist_mode is not None:
            deps.user_repo.set_setting("gist_mode", req.gist_mode)
            updates["gist_mode"] = req.gist_mode
        if req.odin_collab_enabled is not None:
            value = "true" if req.odin_collab_enabled else "false"
            deps.user_repo.set_setting("odin_collab_enabled", value)
            setter = getattr(deps.llm_router, "set_odin_collab_enabled", None)
            if callable(setter):
                setter(req.odin_collab_enabled)
            updates["odin_collab_enabled"] = value
        return {"ok": True, "settings": updates}


    # ---- GET /api/user/export --------------------------------------------
    @router.get("/api/user/export")
    async def export_user() -> dict[str, Any]:
        """导出 user.db 纯 JSON 备份（严禁包含 API Key）。"""
        return deps.user_repo.export_json()


    # ---- POST /api/user/import -------------------------------------------
    @router.post("/api/user/import")
    async def import_user(body: dict[str, Any]) -> dict[str, Any]:
        """导入 JSON：保留已有 + 合并新增（INSERT OR IGNORE）。"""
        try:
            stats = deps.user_repo.import_json(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"ok": True, "stats": stats}


    # ---- GET /api/corpus/export ------------------------------------------
    @router.get("/api/corpus/export")
    async def export_corpus(
        since: str | None = Query(default=None, description="可选 ISO 时间戳，增量导出"),
    ) -> dict[str, Any]:
        """通用只读语料导出（schema_version=1.0），供下游学习项目直接消费。"""
        since_ts_ms = _parse_since(since)
        data = deps.user_repo.export_corpus(since_ts_ms)
        if since is not None:
            data["since"] = since
        return data


    # ---- WebSocket /ws/events --------------------------------------------
    @router.websocket("/ws/events")
    async def ws_events(ws: WebSocket) -> None:
        """WebSocket 事件总线：供桌宠等外部端订阅（握手校验 Origin）。"""
        if not _ws_origin_allowed(ws.headers.get("origin")):
            await ws.close(code=1008)
            return
        await event_bus.subscribe(ws)
        try:
            while True:
                # 保持连接，接收客户端心跳（可忽略内容）
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await event_bus.unsubscribe(ws)


    return router
