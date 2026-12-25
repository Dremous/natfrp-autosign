from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.scheduler import evaluate_schedule
from app.timeutil import jittered_occurrence

TZ = ZoneInfo("Asia/Shanghai")
JITTER = 10
SEED = "test-seed"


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


def actual_on(day: int, hour: int = 8, minute: int = 30) -> datetime:
    return jittered_occurrence(
        date(2026, 12, day),
        f"{hour:02d}:{minute:02d}",
        TZ,
        jitter_minutes=JITTER,
        jitter_seed=SEED,
    )


def test_jitter_runs_at_actual_time() -> None:
    actual = actual_on(25)
    assert abs((actual - dt(8, 30)).total_seconds()) <= JITTER * 60

    # 实际时间之前：昨天的场次已处理过，不提前触发
    before = evaluate_schedule(
        actual - timedelta(seconds=30),
        "08:30",
        "2026-12-24",
        True,
        jitter_minutes=JITTER,
        jitter_seed=SEED,
    )
    assert before.action == "idle"

    on_time = evaluate_schedule(
        actual + timedelta(seconds=10),
        "08:30",
        "2026-12-24",
        True,
        jitter_minutes=JITTER,
        jitter_seed=SEED,
    )
    assert on_time.action == "run"
    assert on_time.occurrence_date == "2026-12-25"
    assert on_time.run_at == actual


def test_jitter_missed_uses_catch_up_and_dedupe() -> None:
    actual = actual_on(25)
    missed = evaluate_schedule(
        actual + timedelta(minutes=5),
        "08:30",
        "",
        True,
        jitter_minutes=JITTER,
        jitter_seed=SEED,
    )
    assert missed.action == "catchup"
    assert missed.occurrence_date == "2026-12-25"

    skipped = evaluate_schedule(
        actual + timedelta(minutes=5),
        "08:30",
        "",
        False,
        jitter_minutes=JITTER,
        jitter_seed=SEED,
    )
    assert skipped.action == "skip"
    assert skipped.occurrence_date == "2026-12-25"

    done = evaluate_schedule(
        actual + timedelta(minutes=5),
        "08:30",
        "2026-12-25",
        True,
        jitter_minutes=JITTER,
        jitter_seed=SEED,
    )
    assert done.action == "idle"


def test_jitter_cross_midnight_belongs_to_base_date() -> None:
    seed = next(
        s
        for s in (f"s{i}" for i in range(500))
        if jittered_occurrence(
            date(2026, 12, 26), "00:05", TZ, jitter_minutes=JITTER, jitter_seed=s
        ).date()
        == date(2026, 12, 25)
    )
    actual = jittered_occurrence(
        date(2026, 12, 26), "00:05", TZ, jitter_minutes=JITTER, jitter_seed=seed
    )
    assert actual.date() == date(2026, 12, 25)

    decision = evaluate_schedule(
        actual + timedelta(seconds=20),
        "00:05",
        "2026-12-25",
        True,
        jitter_minutes=JITTER,
        jitter_seed=seed,
    )
    assert decision.action == "run"
    assert decision.occurrence_date == "2026-12-26"

    # 跨午夜前（仍未到实际触发时间）不提前触发
    early = evaluate_schedule(
        actual - timedelta(minutes=2),
        "00:05",
        "2026-12-25",
        True,
        jitter_minutes=JITTER,
        jitter_seed=seed,
    )
    assert early.action == "idle"