from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.timeutil import (
    compute_next_run,
    extract_reward,
    format_bytes,
    format_gib,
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