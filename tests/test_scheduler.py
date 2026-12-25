from datetime import datetime
from zoneinfo import ZoneInfo

from app.scheduler import evaluate_schedule

TZ = ZoneInfo("Asia/Shanghai")


def dt(hour: int, minute: int, second: int = 0, day: int = 25) -> datetime:
    return datetime(2026, 12, day, hour, minute, second, tzinfo=TZ)


def test_on_time_triggers_run() -> None:
    decision = evaluate_schedule(dt(8, 30, 5), "08:30", "", True)
    assert decision.action == "run"
    assert decision.occurrence_date == "2026-12-25"


def test_within_grace_triggers_run_even_without_catch_up() -> None:
    decision = evaluate_schedule(dt(8, 31, 30), "08:30", "", False)
    assert decision.action == "run"


def test_missed_with_catch_up() -> None:
    decision = evaluate_schedule(dt(9, 0), "08:30", "", True)
    assert decision.action == "catchup"
    assert decision.occurrence_date == "2026-12-25"


def test_missed_without_catch_up_skips() -> None:
    decision = evaluate_schedule(dt(9, 0), "08:30", "", False)
    assert decision.action == "skip"


def test_already_handled_is_idle() -> None:
    decision = evaluate_schedule(dt(9, 0), "08:30", "2026-12-25", True)
    assert decision.action == "idle"


def test_before_schedule_uses_yesterday_occurrence() -> None:
    with_catch_up = evaluate_schedule(dt(8, 0), "08:30", "", True)
    assert with_catch_up.action == "catchup"
    assert with_catch_up.occurrence_date == "2026-12-24"

    without_catch_up = evaluate_schedule(dt(8, 0), "08:30", "", False)
    assert without_catch_up.action == "skip"
    assert without_catch_up.occurrence_date == "2026-12-24"


def test_last_handled_today_no_rerun_before_schedule() -> None:
    decision = evaluate_schedule(dt(8, 0), "08:30", "2026-12-25", True)
    assert decision.action == "idle"


def test_after_midnight_does_not_rerun_yesterday() -> None:
    decision = evaluate_schedule(datetime(2026, 12, 26, 0, 10, tzinfo=TZ), "08:30", "2026-12-25", True)
    assert decision.action == "idle"
    assert decision.occurrence_date == "2026-12-25"