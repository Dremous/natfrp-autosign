"""进程级配置（环境变量）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .storage import DEFAULT_RECORD_MAX_COUNT, DEFAULT_RECORD_RETENTION_DAYS

ACCESS_LOG_MODES = ("errors", "all", "off")
DEFAULT_ACCESS_LOG = "errors"


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_nonneg_int(name: str, default: int) -> int:
    """读取非负整数环境变量；未设置、非法或负数时回退默认值，0 原样保留。"""
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        return default
    return value if value >= 0 else default


def _env_choice(name: str, default: str, choices: tuple[str, ...]) -> str:
    """读取枚举类环境变量（忽略大小写与首尾空白），未设置或非法时回退默认值。"""
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    return value if value in choices else default


@dataclass
class AppConfig:
    data_dir: Path
    admin_username: str = "admin"
    admin_password: str = ""
    cookie_secure: bool = False
    scheduler_enabled: bool = True
    record_retention_days: int = DEFAULT_RECORD_RETENTION_DAYS
    record_max_count: int = DEFAULT_RECORD_MAX_COUNT
    access_log: str = DEFAULT_ACCESS_LOG

    @classmethod
    def from_env(cls) -> "AppConfig":
        default_data_dir = Path(__file__).resolve().parent.parent / "data"
        data_dir = Path(os.getenv("DATA_DIR", str(default_data_dir))).expanduser()
        return cls(
            data_dir=data_dir,
            admin_username=(os.getenv("ADMIN_USERNAME", "admin").strip() or "admin"),
            admin_password=os.getenv("ADMIN_PASSWORD", ""),
            cookie_secure=_env_flag("COOKIE_SECURE", False),
            scheduler_enabled=_env_flag("SCHEDULER_ENABLED", True),
            record_retention_days=_env_nonneg_int(
                "RECORD_RETENTION_DAYS", DEFAULT_RECORD_RETENTION_DAYS
            ),
            record_max_count=_env_nonneg_int(
                "RECORD_MAX_COUNT", DEFAULT_RECORD_MAX_COUNT
            ),
            access_log=_env_choice("ACCESS_LOG", DEFAULT_ACCESS_LOG, ACCESS_LOG_MODES),
        )