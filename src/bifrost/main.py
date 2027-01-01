"""FastAPI 入口：应用工厂、生命周期与路由挂载。

严格回环监听：默认且仅允许绑定 127.0.0.1（禁止 0.0.0.0）。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from bifrost import __version__
from bifrost.api.routes import RouterDeps, create_router
from bifrost.config import get_config, validate_server_host
from bifrost.llm.router import LLMRouter
from bifrost.storage.cache_repo import CacheRepo
from bifrost.storage.dict_repo import DictRepo
from bifrost.storage.user_repo import UserRepo

logger = logging.getLogger("bifrost")

# src/bifrost/main.py -> 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = PROJECT_ROOT / "data"
PID_FILENAME = "bifrost.pid"


def _resolve_data_dir() -> Path:
    """允许通过 BIFROST_DATA_DIR 覆盖数据目录（测试隔离用）。"""
    env_dir = os.environ.get("BIFROST_DATA_DIR")
    return Path(env_dir) if env_dir else DATA_DIR


def _resolve_log_dir() -> Path:
    """日志写入 data/logs/（随 BIFROST_DATA_DIR 隔离）。"""
    return _resolve_data_dir() / "logs"


def _setup_logging(log_level: str) -> None:
    """配置结构化简明日志：按大小轮转写入 data/logs/bifrost.log，绝不在日志打印 API Key。"""
    log_dir = _resolve_log_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    logger.setLevel(log_level)
    logger.propagate = False
    if logger.handlers:  # 避免重复添加 handler
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file_handler = RotatingFileHandler(
        log_dir / "bifrost.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    logger.addHandler(file_handler)
    # pythonw.exe 无控制台时 sys.stderr 为 None，仅在有流时挂载控制台输出
    if sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(fmt)
        logger.addHandler(console)


def _write_pid_file() -> Path | None:
    """后台常驻时写入 data/bifrost.pid，供静默停止脚本精准结束进程。"""
    pid_path = _resolve_data_dir() / PID_FILENAME
    try:
        pid_path.write_text(str(os.getpid()), encoding="utf-8")
        return pid_path
    except OSError as exc:
        logger.warning("写入 PID 文件失败: %s", exc)
        return None


def _remove_pid_file(pid_path: Path | None) -> None:
    if pid_path is None:
        return
    try:
        if pid_path.exists() and pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
            pid_path.unlink()
    except OSError:
        pass


def _cli_host_arg() -> str | None:
    """从 uvicorn 启动参数中读取 --host（供回环监听硬性校验）。"""
    argv = sys.argv
    for i, arg in enumerate(argv):
        if arg == "--host" and i + 1 < len(argv):
            return argv[i + 1]
        if arg.startswith("--host="):
            return arg.split("=", 1)[1]
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = get_config()
    validate_server_host(cfg.server.host)
    cli_host = _cli_host_arg()
    if cli_host:
        validate_server_host(cli_host)
    _setup_logging(cfg.server.log_level)
    logger.info(
        "Bifrost 启动 v%s，监听 %s:%s，配置来源 %s",
        __version__,
        cfg.server.host,
        cfg.server.port,
        cfg.source_path,
    )
    deps: RouterDeps = app.state.deps
    pid_path = _write_pid_file()
    if deps.dict_repo is not None:
        logger.info(
            "离线词典已加载: %s (schema=%s, entries=%d)",
            deps.dict_repo.path,
            deps.dict_repo.schema,
            deps.dict_repo.entry_count,
        )
    else:
        logger.warning("离线词典未加载，本地词典标注将为空")
    if deps.llm_router.odin_configured:
        logger.info(
            "Odin 协同已配置（model=%s），当前模式=%s",
            deps.llm_router._odin.model,
            deps.llm_router.mode,
        )
    try:
        yield
    finally:
        # 关闭 LLM 客户端连接
        await deps.llm_router.close()
        # 显式释放三库 SQLite 连接
        for repo in (deps.user_repo, deps.cache_repo, deps.dict_repo):
            if repo is None:
                continue
            try:
                repo.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("关闭存储连接失败: %s", exc)
        _remove_pid_file(pid_path)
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
    data_dir = _resolve_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    user_repo = UserRepo(data_dir / "user.db")
    cache_repo = CacheRepo(data_dir / "cache.db")
    # 优先加载大模型清洗后的 dictionary_release.db，旧版 ecdict.db 兜底
    dict_repo = None
    for dict_name in ("dictionary_release.db", "ecdict.db"):
        dict_path = data_dir / dict_name
        if not dict_path.exists():
            continue
        try:
            dict_repo = DictRepo(dict_path)
            break
        except (ValueError, sqlite3.Error, OSError) as exc:
            logger.warning("离线词典 %s 打开失败: %s", dict_name, exc)
    if dict_repo is None:
        logger.warning("离线词典未找到，离线词典功能降级为空")

    # 初始化 LLM 路由器
    cfg = get_config()
    llm_router = LLMRouter(
        cfg.providers,
        llm_timeout_seconds=float(cfg.batching.get("llm_timeout_seconds", 8.0)),
        odin=cfg.odin,
    )
    llm_router.set_odin_collab_enabled(
        str(user_repo.get_setting("odin_collab_enabled") or "false").strip().lower() == "true"
    )

    deps = RouterDeps(user_repo, cache_repo, dict_repo, llm_router)
    app.state.deps = deps

    # 挂载 API 路由
    app.include_router(create_router(deps))

    return app


app = create_app()

