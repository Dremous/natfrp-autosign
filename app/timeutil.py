"""时间与流量格式化小工具。"""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

# 定时签到随机分钟波动：默认 ±10 分钟，最大 ±60 分钟
DEFAULT_JITTER_MINUTES = 10
MAX_JITTER_MINUTES = 60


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


def daily_jitter_minutes(
    occurrence_date: str,
    schedule_time: str,
    jitter_minutes: int,
    jitter_seed: str,
) -> int:
    """把 (种子, 日期, 设定时间, 波动范围) 稳定散列到 [-N, +N] 分钟。

    同一天内结果固定：服务重启、刷新页面都不会改变当天偏移。
    """
    if jitter_minutes <= 0:
        return 0
    raw = f"{jitter_seed}|{occurrence_date}|{schedule_time}|{jitter_minutes}".encode("utf-8")
    digest = hashlib.sha256(raw).digest()
    span = 2 * jitter_minutes + 1
    return int.from_bytes(digest[:8], "big") % span - jitter_minutes


def jittered_occurrence(
    occurrence_day: date,
    schedule_time: str,
    tz: tzinfo | None,
    *,
    jitter_minutes: int = 0,
    jitter_seed: str = "",
) -> datetime:
    """某一天（基准时间所在自然日）实际触发的带时区时间 = HH:MM + 当日随机偏移。"""
    hour, minute = parse_hhmm(schedule_time)
    base = datetime(
        occurrence_day.year,
        occurrence_day.month,
        occurrence_day.day,
        hour,
        minute,
        tzinfo=tz,
    )
    offset = daily_jitter_minutes(
        occurrence_day.isoformat(), schedule_time, jitter_minutes, jitter_seed
    )
    return base + timedelta(minutes=offset)


def compute_next_run(
    now: datetime,
    schedule_time: str,
    *,
    jitter_minutes: int = 0,
    jitter_seed: str = "",
) -> datetime:
    """给定带时区的当前时间，计算下一次定时签到（含随机波动）的实际时间。"""
    tz = now.tzinfo
    # 偏移可能跨午夜，前后各多看一天
    for day_offset in (-1, 0, 1, 2):
        day = now.date() + timedelta(days=day_offset)
        candidate = jittered_occurrence(
            day,
            schedule_time,
            tz,
            jitter_minutes=jitter_minutes,
            jitter_seed=jitter_seed,
        )
        if candidate > now:
            return candidate
    # 理论上不可达：最多提前/延后 60 分钟，两天内必有下一场
    raise ValueError(f"无法计算下一次定时时间：{schedule_time} ±{jitter_minutes} 分钟")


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