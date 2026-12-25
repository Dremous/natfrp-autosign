"""内置调度器：每天在设定时间执行所有启用账号的签到。"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import AppConfig
from .service import CheckinService
from .storage import Database
from .timeutil import parse_hhmm


@dataclass
class ScheduleDecision:
    action: str  # run | catchup | skip | idle
    occurrence_date: str


def evaluate_schedule(
    now: datetime,
    schedule_time: str,
    last_schedule_date: str,
    catch_up: bool,
    grace_seconds: int = 120,
) -> ScheduleDecision:
    """判断当前时刻是否需要触发当日（或最近一次）定时签到。

    - 正处于定时时间点（宽限 grace_seconds 内）→ run
    - 已过定时时间且未处理过 → catchup（开启补签）或 skip
    - 该次定时已处理过 → idle
    """
    hour, minute = parse_hhmm(schedule_time)
    today_occurrence = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    occurrence = today_occurrence if now >= today_occurrence else today_occurrence - timedelta(days=1)
    occurrence_date = occurrence.date().isoformat()

    if last_schedule_date and last_schedule_date >= occurrence_date:
        return ScheduleDecision("idle", occurrence_date)

    missed = (now - occurrence).total_seconds() > grace_seconds
    if not missed:
        return ScheduleDecision("run", occurrence_date)
    if catch_up:
        return ScheduleDecision("catchup", occurrence_date)
    return ScheduleDecision("skip", occurrence_date)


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
        decision = evaluate_schedule(
            now,
            settings.schedule_time,
            settings.last_schedule_date,
            settings.catch_up,
        )
        if decision.action == "idle":
            return

        # 先落库占位，避免同一次定时被重复触发
        self.db.set_settings({"last_schedule_date": decision.occurrence_date})

        if decision.action == "skip":
            self.service.log(
                "INFO",
                f"已错过定时时间 {settings.schedule_time} 且未开启「错过补签」，跳过本次",
            )
            return

        if decision.action == "catchup":
            self.service.log(
                "INFO", f"检测到错过定时时间 {settings.schedule_time}，开始补签"
            )
        else:
            self.service.log(
                "INFO", f"到达每日定时时间 {settings.schedule_time}，开始执行签到"
            )

        trigger = "schedule" if decision.action == "run" else "catchup"
        await asyncio.to_thread(self.service.run_scheduled_accounts, trigger)