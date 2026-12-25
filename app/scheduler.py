"""内置调度器：每天在设定时间（可叠加随机分钟波动）执行所有启用账号的签到。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import AppConfig
from .service import CheckinService
from .storage import Database
from .timeutil import jittered_occurrence, parse_hhmm


@dataclass
class ScheduleDecision:
    action: str  # run | catchup | skip | idle
    occurrence_date: str
    run_at: datetime | None = None


def evaluate_schedule(
    now: datetime,
    schedule_time: str,
    last_schedule_date: str,
    catch_up: bool,
    grace_seconds: int = 120,
    *,
    jitter_minutes: int = 0,
    jitter_seed: str = "",
) -> ScheduleDecision:
    """判断当前时刻是否需要触发当日（或最近一次）定时签到。

    - 每天的实际触发时间 = 设定时间 + 当日稳定随机偏移（[-N, +N] 分钟）
    - 正处于实际触发时间点（宽限 grace_seconds 内）→ run
    - 已过实际触发时间且未处理过 → catchup（开启补签）或 skip
    - 该次定时已处理过 → idle（occurrence_date 始终按基准时间所在自然日去重）
    """
    # 仅用于校验时间格式，实际计算在 jittered_occurrence 内完成
    parse_hhmm(schedule_time)

    candidates: list[tuple[datetime, date]] = []
    for day_offset in (-1, 0, 1):
        day = now.date() + timedelta(days=day_offset)
        actual = jittered_occurrence(
            day,
            schedule_time,
            now.tzinfo,
            jitter_minutes=jitter_minutes,
            jitter_seed=jitter_seed,
        )
        if actual <= now:
            candidates.append((actual, day))
    if candidates:
        # 取最近一个已经到点的场次（偏移跨午夜时也能正确落在对应日期）
        occurrence_time, occurrence_day = max(candidates, key=lambda item: item[0])
    else:
        # 理论上不可达（昨天的同一场次必然已过去，±60 分钟内也至多跨一天）
        occurrence_day = now.date()
        occurrence_time = jittered_occurrence(
            occurrence_day,
            schedule_time,
            now.tzinfo,
            jitter_minutes=jitter_minutes,
            jitter_seed=jitter_seed,
        )

    occurrence_date = occurrence_day.isoformat()

    if last_schedule_date and last_schedule_date >= occurrence_date:
        return ScheduleDecision("idle", occurrence_date, occurrence_time)

    missed = (now - occurrence_time).total_seconds() > grace_seconds
    if not missed:
        return ScheduleDecision("run", occurrence_date, occurrence_time)
    if catch_up:
        return ScheduleDecision("catchup", occurrence_date, occurrence_time)
    return ScheduleDecision("skip", occurrence_date, occurrence_time)


class Scheduler:
    def __init__(
        self,
        service: CheckinService,
        db: Database,
        config: AppConfig,
        tick_seconds: float = 15.0,
    ) -> None:
        self.service = service
        self.db = db
        self.config = config
        self.tick_seconds = tick_seconds
        self._stop = asyncio.Event()
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None:
            self._stop.clear()
            self._task = asyncio.create_task(self._loop(), name="natfrp-autosign-scheduler")

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        self.service.log("INFO", "定时调度器已启动")
        while not self._stop.is_set():
            try:
                await self._tick()
            except Exception as exc:  # pragma: no cover - 调度器保活
                self.service.log("ERROR", f"调度器异常：{type(exc).__name__}: {exc}")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.tick_seconds)
            except asyncio.TimeoutError:
                continue

    async def _tick(self) -> None:
        settings = self.service.get_runtime_settings()
        now = datetime.now(ZoneInfo(settings.timezone))
        jitter_seed = self.service.resolve_jitter_seed(settings)
        decision = evaluate_schedule(
            now,
            settings.schedule_time,
            settings.last_schedule_date,
            settings.catch_up,
            jitter_minutes=settings.schedule_jitter_minutes,
            jitter_seed=jitter_seed,
        )
        if decision.action == "idle":
            return

        # 先落库占位，避免同一次定时被重复触发
        self.db.set_settings({"last_schedule_date": decision.occurrence_date})

        jitter_note = ""
        if settings.schedule_jitter_minutes > 0 and decision.run_at is not None:
            jitter_note = (
                f"（随机波动 ±{settings.schedule_jitter_minutes} 分钟，"
                f"本次实际 {decision.run_at.strftime('%H:%M')}）"
            )

        if decision.action == "skip":
            self.service.log(
                "INFO",
                f"已错过定时时间 {settings.schedule_time}{jitter_note} 且未开启「错过补签」，跳过本次",
            )
            return

        if decision.action == "catchup":
            self.service.log(
                "INFO", f"检测到错过定时时间 {settings.schedule_time}{jitter_note}，开始补签"
            )
        else:
            self.service.log(
                "INFO", f"到达每日定时时间 {settings.schedule_time}{jitter_note}，开始执行签到"
            )

        trigger = "schedule" if decision.action == "run" else "catchup"
        await asyncio.to_thread(self.service.run_scheduled_accounts, trigger)