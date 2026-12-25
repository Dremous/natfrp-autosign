from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.timeutil import (
    compute_next_run,
    daily_jitter_minutes,
    extract_reward,
    format_bytes,
    format_gib,
    jittered_occurrence,
    parse_hhmm,
)

TZ = ZoneInfo("Asia/Shanghai")


def test_parse_hhmm_ok() -> None:
    assert parse_hhmm("08:30") == (8, 30)
    assert parse_hhmm(" 23:59 ") == (23, 59)
    assert parse_hhmm("00:00") == (0, 0)


@pytest.mark.parametrize("bad", ["8:30", "24:00", "12:60", "", "abc", "08:3"])
def test_parse_hhmm_bad(bad: str) -> None:
    with pytest.raises(ValueError):
        parse_hhmm(bad)


def test_compute_next_run() -> None:
    now = datetime(2026, 12, 25, 8, 0, 0, tzinfo=TZ)
    assert compute_next_run(now, "08:30") == datetime(2026, 12, 25, 8, 30, tzinfo=TZ)

    now_at = datetime(2026, 12, 25, 8, 30, 0, tzinfo=TZ)
    assert compute_next_run(now_at, "08:30") == datetime(2026, 12, 26, 8, 30, tzinfo=TZ)

    now_late = datetime(2026, 12, 25, 9, 0, 0, tzinfo=TZ)
    assert compute_next_run(now_late, "08:30") == datetime(2026, 12, 26, 8, 30, tzinfo=TZ)


def test_jitter_zero_matches_plain_time() -> None:
    assert daily_jitter_minutes("2026-12-25", "08:30", 0, "seed") == 0
    assert jittered_occurrence(
        date(2026, 12, 25), "08:30", TZ, jitter_minutes=0, jitter_seed="seed"
    ) == datetime(2026, 12, 25, 8, 30, tzinfo=TZ)


def test_daily_jitter_is_bounded_and_stable() -> None:
    first = daily_jitter_minutes("2026-12-25", "08:30", 10, "seed-1")
    assert first == daily_jitter_minutes("2026-12-25", "08:30", 10, "seed-1")
    assert -10 <= first <= 10

    offsets = {
        daily_jitter_minutes(f"2026-12-{day:02d}", "08:30", 10, "seed-1")
        for day in range(1, 21)
    }
    assert all(-10 <= value <= 10 for value in offsets)
    assert len(offsets) > 1  # 不同日期偏移不同，不会每天落在同一分钟

    seed_offsets = {
        daily_jitter_minutes("2026-12-25", "08:30", 10, f"seed-{i}")
        for i in range(30)
    }
    assert len(seed_offsets) > 1


def test_compute_next_run_with_jitter_uses_actual_time() -> None:
    target = jittered_occurrence(
        date(2026, 12, 25), "08:30", TZ, jitter_minutes=15, jitter_seed="seed"
    )
    assert datetime(2026, 12, 25, 8, 15, tzinfo=TZ) <= target <= datetime(2026, 12, 25, 8, 45, tzinfo=TZ)

    assert (
        compute_next_run(
            target - timedelta(seconds=1),
            "08:30",
            jitter_minutes=15,
            jitter_seed="seed",
        )
        == target
    )
    next_target = jittered_occurrence(
        date(2026, 12, 26), "08:30", TZ, jitter_minutes=15, jitter_seed="seed"
    )
    assert (
        compute_next_run(target, "08:30", jitter_minutes=15, jitter_seed="seed")
        == next_target
    )


def test_compute_next_run_with_jitter_across_midnight() -> None:
    # 00:05 向前波动超过 5 分钟才会跨到前一天
    seed = next(
        s
        for s in (f"seed-{i}" for i in range(500))
        if daily_jitter_minutes("2026-12-26", "00:05", 10, s) < -5
    )
    target = jittered_occurrence(
        date(2026, 12, 26), "00:05", TZ, jitter_minutes=10, jitter_seed=seed
    )
    assert target.date() == date(2026, 12, 25)
    assert (
        compute_next_run(
            target - timedelta(minutes=1),
            "00:05",
            jitter_minutes=10,
            jitter_seed=seed,
        )
        == target
    )


def test_format_bytes() -> None:
    assert format_bytes(None) == ""
    assert format_bytes(0) == "0 B"
    assert format_bytes(1024) == "1.00 KiB"
    assert format_bytes(10 * 1024**3) == "10.00 GiB"
    assert format_bytes(int(11.6 * 1024**3)) == "11.60 GiB"


def test_format_gib() -> None:
    assert format_gib(52.1) == "52.10 GiB"
    assert format_gib(None) == ""


def test_extract_reward() -> None:
    assert extract_reward("运气不错，获得 1.6 GiB 流量。") == "1.6 GiB"
    assert extract_reward("获得 512 MiB 流量") == "512 MiB"
    assert extract_reward("签到成功") == ""
    assert extract_reward("") == ""