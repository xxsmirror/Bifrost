"""FastAPI 入口：应用工厂、生命周期与最小路由（GET /api/health）。

严格回环监听：默认且仅允许绑定 127.0.0.1（禁止 0.0.0.0）。
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import FastAPI

from bifrost import __version__
from bifrost.config import get_config

logger = logging.getLogger("bifrost")

# src/bifrost/main.py -> 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
LOG_DIR = PROJECT_ROOT / "logs"
LOG_FILE = LOG_DIR / "bifrost.log"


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
    logger.info("Bifrost 关闭")


def create_app() -> FastAPI:
    app = FastAPI(
        title="Bifrost",
        version=__version__,
        description="本地优先的多语言阅读辅助与免费 LLM 路由网关",
        lifespan=lifespan,
    )

    @app.get("/api/health")
    async def health() -> dict[str, object]:
        """健康检查：插件图标状态、桌宠心跳、查看今日省流统计与当前活跃通道。"""
        cfg = get_config()
        active_providers = [
            p.get("name")
            for p in cfg.providers
            if p.get("enabled") and p.get("name")
        ]
        return {
            "status": "ok",
            "version": __version__,
            "difficulty": "L2",
            "active_providers": active_providers,
            "stats": {"cache_hits": 0, "llm_calls": 0},
        }

    return app


app = create_app()
