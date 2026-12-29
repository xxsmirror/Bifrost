"""FastAPI 入口：应用工厂、生命周期与路由挂载。

严格回环监听：默认且仅允许绑定 127.0.0.1（禁止 0.0.0.0）。
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from bifrost import __version__
from bifrost.api.routes import RouterDeps, create_router
from bifrost.config import get_config
from bifrost.llm.router import LLMRouter
from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.dict_repo import DictRepo
from bifrost.storage.user_repo import UserRepo

logger = logging.getLogger("bifrost")

# src/bifrost/main.py -> 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "bifrost.log"
DATA_DIR = PROJECT_ROOT / "data"


def _setup_logging(log_level: str) -> None:
    """配置结构化简明日志：按大小轮转写入 logs/bifrost.log，绝不在日志打印 API Key。"""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger.setLevel(log_level)
    logger.propagate = False
    if logger.handlers:  # 避免重复添加 handler
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    logger.addHandler(console)


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_config()
    _setup_logging(cfg.server.log_level)
    logger.info(
        "Bifrost 启动 v%s，监听 %s:%s，配置来源 %s",
        __version__,
        cfg.server.host,
        cfg.server.port,
        cfg.source_path,
    )
    yield
    # 关闭 LLM 客户端连接
    deps: RouterDeps = app.state.deps
    await deps.llm_router.close()
    logger.info("Bifrost 关闭")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Bifrost",
        version=__version__,
        description="本地优先的多语言阅读辅助与免费 LLM 路由网关",
        lifespan=lifespan,
    )

    # CORS：仅放行浏览器扩展（chrome-extension:// / edge-extension://）与本地回环
    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=(
            r"chrome-extension://.*|"
            r"edge-extension://.*|"
            r"https?://(?:localhost|127\.0\.0\.1)(?::\d+)?"
        ),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # 初始化三库存储
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    user_repo = UserRepo(DATA_DIR / "user.db")
    cache_repo = CacheRepo(DATA_DIR / "cache.db")
    try:
        dict_repo = DictRepo(DATA_DIR / "ecdict.db")
    except FileNotFoundError:
        logger.warning("ecdict.db 未找到，离线词典功能降级为空")
        dict_repo = None  # type: ignore[assignment]

    # 初始化 LLM 路由器
    cfg = get_config()
    llm_router = LLMRouter(
        cfg.providers,
        llm_timeout_seconds=float(cfg.batching.get("llm_timeout_seconds", 8.0)),
    )

    deps = RouterDeps(user_repo, cache_repo, dict_repo, llm_router)
    app.state.deps = deps

    # 挂载 API 路由
    app.include_router(create_router(deps))

    return app


app = create_app()

