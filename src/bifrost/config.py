"""配置加载：从 config/providers.yaml 读取运行参数与环境变量覆盖。

配置驱动原则：所有模型通道、代理地址、超时、并发上限均在此集中读取，
业务代码严禁硬编码模型名、URL 或端口号。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# src/bifrost/config.py -> 项目根目录
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "providers.yaml"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config" / "providers.example.yaml"

# 默认仅允许绑定回环地址；显式设置该环境变量为 1 才允许非回环监听
ALLOW_NON_LOOPBACK_ENV = "BIFROST_ALLOW_NON_LOOPBACK"
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_loopback_host(host: str | None) -> bool:
    """判断是否为回环地址（127.0.0.1 / localhost / ::1）。"""
    value = (host or "").strip().lower()
    if value.startswith("[") and value.endswith("]"):
        value = value[1:-1]
    return value in LOOPBACK_HOSTS


def allow_non_loopback() -> bool:
    """是否显式允许非回环监听（BIFROST_ALLOW_NON_LOOPBACK=1）。"""
    return os.environ.get(ALLOW_NON_LOOPBACK_ENV, "").strip() == "1"


def validate_server_host(host: str | None) -> str:
    """校验监听地址：默认强制回环，非回环需显式开启环境变量。"""
    value = (host or "").strip()
    if not value:
        raise ValueError("server.host 不能为空")
    if not is_loopback_host(value) and not allow_non_loopback():
        raise ValueError(
            f"禁止绑定非回环地址 {value!r}：默认仅允许 127.0.0.1 / localhost / ::1；"
            f"若确需局域网监听请设置环境变量 {ALLOW_NON_LOOPBACK_ENV}=1"
        )
    return value


def _parse_bool(value: Any, default: bool = False) -> bool:
    """健壮布尔解析：避免 YAML 字符串 "false" 被 bool() 误判为 True。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return default


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 18420
    log_level: str = "INFO"


@dataclass
class OdinConfig:
    """可选 Odin（Huginn）协同端点配置：零强依赖，未配置时不启用。"""
    enabled: bool = False
    base_url: str = ""
    api_key: str = ""
    model: str = "bifrost-huginn"
    proxy: str = ""
    timeout_seconds: float = 4.0
    cooldown_seconds: float = 30.0


@dataclass
class AppConfig:
    server: ServerConfig = field(default_factory=ServerConfig)
    batching: dict[str, Any] = field(default_factory=dict)
    providers: list[dict[str, Any]] = field(default_factory=list)
    odin: OdinConfig = field(default_factory=OdinConfig)
    source_path: Path | None = None


def _resolve_config_path() -> Path:
    """优先使用环境变量 BIFROST_CONFIG，其次真实配置，最后回退到示例模板。"""
    env_path = os.environ.get("BIFROST_CONFIG")
    if env_path:
        return Path(env_path)
    if DEFAULT_CONFIG_PATH.exists():
        return DEFAULT_CONFIG_PATH
    return EXAMPLE_CONFIG_PATH


def load_config() -> AppConfig:
    path = _resolve_config_path()
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")
    with path.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    server_raw = raw.get("server", {}) or {}
    server = ServerConfig(
        host=validate_server_host(str(server_raw.get("host", "127.0.0.1"))),
        port=int(server_raw.get("port", 18420)),
        log_level=str(server_raw.get("log_level", "INFO")),
    )

    providers: list[dict[str, Any]] = []
    for p in raw.get("providers", []) or []:
        item = dict(p)
        max_tokens = item.get("max_tokens", 4096)
        item["max_tokens"] = int(max_tokens) if max_tokens is not None else 4096
        extra_body = item.get("extra_body")
        item["extra_body"] = dict(extra_body) if isinstance(extra_body, dict) else {}
        if "enabled" in item:
            item["enabled"] = _parse_bool(item.get("enabled"), default=False)
        providers.append(item)

    odin_raw = raw.get("odin") or raw.get("huginn") or {}
    odin = OdinConfig(
        enabled=_parse_bool(odin_raw.get("enabled", False), default=False),
        base_url=str(odin_raw.get("base_url", "") or "").strip(),
        api_key=str(odin_raw.get("api_key", "") or "").strip(),
        model=str(odin_raw.get("model", "bifrost-huginn") or "").strip() or "bifrost-huginn",
        proxy=str(odin_raw.get("proxy", "") or "").strip(),
        timeout_seconds=float(odin_raw.get("timeout_seconds", 4.0)),
        cooldown_seconds=float(odin_raw.get("cooldown_seconds", 30.0)),
    )

    return AppConfig(
        server=server,
        batching=raw.get("batching", {}) or {},
        providers=providers,
        odin=odin,
        source_path=path,
    )


_config: AppConfig | None = None


def get_config() -> AppConfig:
    """惰性加载并缓存全局配置。"""
    global _config
    if _config is None:
        _config = load_config()
    return _config


def reset_config() -> None:
    """重置缓存（主要供测试使用）。"""
    global _config
    _config = None
