"""进程级配置（环境变量）。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class AppConfig:
    data_dir: Path
    admin_username: str = "admin"
    admin_password: str = ""
    cookie_secure: bool = False
    scheduler_enabled: bool = True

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
        )