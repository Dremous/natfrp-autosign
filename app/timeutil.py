"""时间与流量格式化小工具。"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    """当前 UTC 时间，ISO 8601（秒精度）。"""
    return now_utc().isoformat(timespec="seconds")


def parse_hhmm(value: str) -> tuple[int, int]:
    match = _HHMM_RE.match((value or "").strip())
    if not match:
        raise ValueError("时间格式应为 HH:MM（例如 08:30）")
    return int(match.group(1)), int(match.group(2))


def today_in_tz(tz_name: str, now: datetime | None = None) -> str:
    tz = ZoneInfo(tz_name)
    current = (now or now_utc()).astimezone(tz)
    return current.strftime("%Y-%m-%d")


def compute_next_run(now: datetime, schedule_time: str) -> datetime:
    """给定带时区的当前时间，计算下一次定时签到时间。"""
    hour, minute = parse_hhmm(schedule_time)
    candidate = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= now:
        candidate = candidate + timedelta(days=1)
    return candidate


def format_bytes(num_bytes: int | float | None) -> str:
    """把字节数格式化为 GiB 等可读字符串（二进制单位）。"""
    if num_bytes is None:
        return ""
    try:
        value = float(num_bytes)
    except (TypeError, ValueError):
        return ""
    if value < 0:
        return ""
    units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
    index = 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    if index == 0:
        return f"{int(value)} B"
    return f"{value:.2f} {units[index]}"


def format_gib(value: float | int | None) -> str:
    """签到累计流量：接口给的单位就是 GiB。"""
    if value is None:
        return ""
    try:
        return f"{float(value):.2f} GiB"
    except (TypeError, ValueError):
        return ""


_REWARD_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(TiB|GiB|MiB|KiB|TB|GB|MB|KB)\b", re.IGNORECASE
)


def extract_reward(message: str) -> str:
    """从签到返回文案里提取奖励流量，例如 '运气不错，获得 1.6 GiB 流量。' -> '1.6 GiB'。"""
    if not message:
        return ""
    match = _REWARD_RE.search(message)
    if not match:
        return ""
    return f"{match.group(1)} {match.group(2)}"