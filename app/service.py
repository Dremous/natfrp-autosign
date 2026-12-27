"""签到业务层：设置、单账号执行、定时批量执行、记录与日志。"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx

from .captcha_gateway import CaptchaGatewayClient, normalize_gateway_url
from .config import AppConfig
from .errors import (
    BusyError,
    CheckinError,
    ConfigError,
    GatewayError,
    NatfrpError,
    NotFoundError,
    ValidationError,
)
from .natfrp import NatfrpClient, default_client, parse_sign_status
from .security import SecretBox
from .storage import Database
from .timeutil import (
    DEFAULT_JITTER_MINUTES,
    MAX_JITTER_MINUTES,
    compute_next_run,
    extract_reward,
    format_bytes,
    format_gib,
    now_iso,
    parse_hhmm,
    today_in_tz,
)

logger = logging.getLogger("natfrp_autosign")

TRIGGER_LABELS = {"manual": "手动", "schedule": "定时", "catchup": "补签", "retry": "重试"}

# 验证码遇到 50001（极验下发 space 题型、滑块风控 error_113 等）时，单次尝试内最多换几张验证码
LOGIN_CAPTCHA_TRIES = 4
SIGN_CAPTCHA_TRIES = 4
# 每次换验证码前等待秒数（按失败次数递增，最后一次沿用末项）
CAPTCHA_RETRY_DELAYS = (2.0, 4.0, 8.0)


def _captcha_retry_delay(failed_try: int) -> float:
    index = max(0, min(failed_try - 1, len(CAPTCHA_RETRY_DELAYS) - 1))
    return float(CAPTCHA_RETRY_DELAYS[index])


@dataclass
class RuntimeSettings:
    gateway_url: str
    gateway_api_key: str
    schedule_time: str
    schedule_jitter_minutes: int
    schedule_jitter_seed: str
    timezone: str
    max_attempts: int
    retry_delay_sec: int
    catch_up: bool
    gateway_timeout: int
    last_schedule_date: str


@dataclass
class RunResult:
    status: str  # success | already
    message: str
    reward: str = ""
    days: int | None = None
    traffic: str = ""
    sign_total: str = ""


def _to_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, value))


class CheckinService:
    def __init__(
        self,
        db: Database,
        box: SecretBox,
        config: AppConfig,
        *,
        client_factory: Callable[[], httpx.Client] | None = None,
        gateway_factory: Callable[[str, str, float], CaptchaGatewayClient] | None = None,
        sleep_fn: Callable[[float], None] | None = None,
        account_delay_sec: float = 2.0,
    ) -> None:
        self.db = db
        self.box = box
        self.config = config
        self._client_factory = client_factory or default_client
        self._gateway_factory = gateway_factory or (
            lambda url, key, timeout: CaptchaGatewayClient(url, key, timeout)
        )
        self._sleep = sleep_fn or time.sleep
        self._account_delay_sec = account_delay_sec
        self._guard = threading.Lock()
        self._seed_lock = threading.Lock()
        self._account_locks: dict[int, threading.Lock] = {}

    # ── 日志 ─────────────────────────────────────────────────
    def log(self, level: str, message: str, account_id: int | None = None) -> None:
        level = level.upper()
        self.db.add_log(level, message, account_id)
        logger.info("[%s] %s", level, message)

    # ── 设置 ─────────────────────────────────────────────────
    def get_runtime_settings(self) -> RuntimeSettings:
        raw = self.db.get_settings()
        return RuntimeSettings(
            gateway_url=(raw.get("gateway_url") or "").strip(),
            gateway_api_key=self.box.decrypt(raw.get("gateway_api_key_enc") or ""),
            schedule_time=(raw.get("schedule_time") or "08:30").strip() or "08:30",
            schedule_jitter_minutes=_clamp(
                _to_int(raw.get("schedule_jitter_minutes"), DEFAULT_JITTER_MINUTES),
                0,
                MAX_JITTER_MINUTES,
            ),
            schedule_jitter_seed=(raw.get("schedule_jitter_seed") or "").strip(),
            timezone=(raw.get("timezone") or "Asia/Shanghai").strip() or "Asia/Shanghai",
            max_attempts=_clamp(_to_int(raw.get("max_attempts"), 3), 1, 10),
            retry_delay_sec=_clamp(_to_int(raw.get("retry_delay_sec"), 10), 0, 600),
            catch_up=_to_bool(raw.get("catch_up"), True),
            gateway_timeout=_clamp(_to_int(raw.get("gateway_timeout"), 120), 10, 300),
            last_schedule_date=(raw.get("last_schedule_date") or "").strip(),
        )

    def public_settings(self) -> dict[str, Any]:
        settings = self.get_runtime_settings()
        return {
            "gateway_url": settings.gateway_url,
            "gateway_api_key_set": bool(settings.gateway_api_key),
            "schedule_time": settings.schedule_time,
            "schedule_jitter_minutes": settings.schedule_jitter_minutes,
            "timezone": settings.timezone,
            "max_attempts": settings.max_attempts,
            "retry_delay_sec": settings.retry_delay_sec,
            "catch_up": settings.catch_up,
            "gateway_timeout": settings.gateway_timeout,
        }

    def update_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        updates: dict[str, Any] = {}

        if payload.get("gateway_url") is not None:
            url = str(payload["gateway_url"]).strip()
            if url:
                if "://" not in url:
                    url = "http://" + url
                parts = urlsplit(url)
                if parts.scheme not in ("http", "https") or not parts.netloc:
                    raise ValidationError(
                        "captcha-gateway 地址格式不正确，例如 http://192.168.1.10:8000/solve"
                    )
                url = normalize_gateway_url(url)
            updates["gateway_url"] = url

        if payload.get("clear_gateway_api_key"):
            updates["gateway_api_key_enc"] = ""
        elif payload.get("gateway_api_key"):
            key = str(payload["gateway_api_key"]).strip()
            if key:
                updates["gateway_api_key_enc"] = self.box.encrypt(key)

        if payload.get("schedule_time") is not None:
            value = str(payload["schedule_time"]).strip()
            try:
                parse_hhmm(value)
            except ValueError as exc:
                raise ValidationError(str(exc)) from exc
            updates["schedule_time"] = value

        if payload.get("schedule_jitter_minutes") is not None:
            value = _to_int(payload["schedule_jitter_minutes"], -1)
            if not 0 <= value <= MAX_JITTER_MINUTES:
                raise ValidationError(
                    f"随机波动应在 0–{MAX_JITTER_MINUTES} 分钟之间"
                )
            updates["schedule_jitter_minutes"] = value

        if payload.get("timezone") is not None:
            value = str(payload["timezone"]).strip()
            try:
                ZoneInfo(value)
            except Exception as exc:
                raise ValidationError("时区无效，请使用 IANA 时区名，例如 Asia/Shanghai") from exc
            updates["timezone"] = value

        if payload.get("max_attempts") is not None:
            value = _to_int(payload["max_attempts"], -1)
            if not 1 <= value <= 10:
                raise ValidationError("失败重试次数应在 1–10 之间")
            updates["max_attempts"] = value

        if payload.get("retry_delay_sec") is not None:
            value = _to_int(payload["retry_delay_sec"], -1)
            if not 0 <= value <= 600:
                raise ValidationError("重试间隔应在 0–600 秒之间")
            updates["retry_delay_sec"] = value

        if payload.get("gateway_timeout") is not None:
            value = _to_int(payload["gateway_timeout"], -1)
            if not 10 <= value <= 300:
                raise ValidationError("captcha-gateway 超时应在 10–300 秒之间")
            updates["gateway_timeout"] = value

        if payload.get("catch_up") is not None:
            updates["catch_up"] = "1" if _to_bool(payload["catch_up"], True) else "0"

        if updates:
            self.db.set_settings(updates)
        return self.public_settings()

    def resolve_jitter_seed(self, settings: RuntimeSettings, *, active: bool | None = None) -> str:
        """返回安装级随机种子（首次使用时生成并持久化）。

        active 为 None 时按已保存的波动设置判断；预览未保存的波动设置时可显式传 True。
        """
        enabled = settings.schedule_jitter_minutes > 0 if active is None else active
        if not enabled:
            return ""
        if settings.schedule_jitter_seed:
            return settings.schedule_jitter_seed
        with self._seed_lock:
            seed = (self.db.get_settings().get("schedule_jitter_seed") or "").strip()
            if not seed:
                seed = secrets.token_hex(8)
                self.db.set_settings({"schedule_jitter_seed": seed})
            return seed

    def _schedule_payload(
        self,
        schedule_time: str,
        jitter_minutes: int,
        timezone: str,
        catch_up: bool,
    ) -> dict[str, Any]:
        jitter_seed = self.resolve_jitter_seed(
            self.get_runtime_settings(), active=jitter_minutes > 0
        )
        now = datetime.now(ZoneInfo(timezone))
        next_run = compute_next_run(
            now,
            schedule_time,
            jitter_minutes=jitter_minutes,
            jitter_seed=jitter_seed,
        )
        return {
            "time": schedule_time,
            "timezone": timezone,
            "catch_up": catch_up,
            "jitter_minutes": jitter_minutes,
            "next_run_at": next_run.isoformat(),
            "next_run_ts": int(next_run.timestamp()),
        }

    def schedule_info(self) -> dict[str, Any]:
        settings = self.get_runtime_settings()
        return self._schedule_payload(
            settings.schedule_time,
            settings.schedule_jitter_minutes,
            settings.timezone,
            settings.catch_up,
        )

    def preview_schedule(
        self,
        schedule_time: str,
        jitter_minutes: int,
        timezone: str | None = None,
    ) -> dict[str, Any]:
        """按尚未保存的时间/波动/时区预览下一次实际触发时间（不修改设置）。"""
        value = str(schedule_time).strip()
        try:
            parse_hhmm(value)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        if not 0 <= jitter_minutes <= MAX_JITTER_MINUTES:
            raise ValidationError(f"随机波动应在 0–{MAX_JITTER_MINUTES} 分钟之间")
        settings = self.get_runtime_settings()
        tz_name = (timezone or settings.timezone).strip() or settings.timezone
        try:
            ZoneInfo(tz_name)
        except Exception as exc:
            raise ValidationError("时区无效，请使用 IANA 时区名，例如 Asia/Shanghai") from exc
        return self._schedule_payload(value, jitter_minutes, tz_name, settings.catch_up)

    # ── 账号公开视图 ──────────────────────────────────────────
    def list_accounts_public(self) -> list[dict[str, Any]]:
        settings = self.get_runtime_settings()
        today = today_in_tz(settings.timezone)
        items: list[dict[str, Any]] = []
        for account in self.db.list_accounts():
            items.append(self._account_public(account, today))
        return items

    def account_public(self, account_id: int) -> dict[str, Any]:
        account = self.db.get_account(account_id)
        if not account:
            raise NotFoundError("账号不存在")
        today = today_in_tz(self.get_runtime_settings().timezone)
        return self._account_public(account, today)

    @staticmethod
    def _account_public(account: dict[str, Any], today: str) -> dict[str, Any]:
        return {
            "id": account["id"],
            "remark": account["remark"],
            "username": account["username"],
            "enabled": bool(account["enabled"]),
            "created_at": account["created_at"],
            "updated_at": account["updated_at"],
            "last_run_at": account["last_run_at"],
            "last_status": account["last_status"],
            "last_message": account["last_message"],
            "last_reward": account["last_reward"],
            "last_days": account["last_days"],
            "last_traffic": account["last_traffic"],
            "last_sign_total": account["last_sign_total"],
            "signed_date": account["signed_date"],
            "signed_today": bool(
                account["signed_date"] == today
                and account["last_status"] in ("success", "already")
            ),
        }

    # ── 账号 CRUD ────────────────────────────────────────────
    def create_account(self, remark: str, username: str, password: str, enabled: bool = True) -> dict[str, Any]:
        username = (username or "").strip()
        if not username:
            raise ValidationError("natfrp 用户名不能为空")
        if not password:
            raise ValidationError("natfrp 密码不能为空")
        account_id = self.db.create_account(
            (remark or "").strip(), username, self.box.encrypt(password), bool(enabled)
        )
        name = (remark or "").strip() or username
        self.log("INFO", f"添加账号「{name}」", account_id)
        return self.account_public(account_id)

    def update_account(self, account_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        account = self.db.get_account(account_id)
        if not account:
            raise NotFoundError("账号不存在")
        fields: dict[str, Any] = {}
        old_username = account["username"]
        if payload.get("remark") is not None:
            fields["remark"] = str(payload["remark"]).strip()
        if payload.get("username") is not None:
            new_username = str(payload["username"]).strip()
            if not new_username:
                raise ValidationError("natfrp 用户名不能为空")
            fields["username"] = new_username
        if payload.get("password"):
            fields["password_enc"] = self.box.encrypt(str(payload["password"]))
        if payload.get("enabled") is not None:
            fields["enabled"] = 1 if bool(payload["enabled"]) else 0
        if fields:
            self.db.update_account(account_id, **fields)
            if fields.get("username") and fields["username"] != old_username:
                self.db.reset_account_stats(account_id)
            name = fields.get("remark") or account["remark"] or fields.get("username") or old_username
            self.log("INFO", f"更新账号「{name}」", account_id)
        return self.account_public(account_id)

    def delete_account(self, account_id: int) -> None:
        account = self.db.get_account(account_id)
        if not account:
            raise NotFoundError("账号不存在")
        name = account["remark"] or account["username"]
        self.db.delete_account(account_id)
        self.log("INFO", f"删除账号「{name}」")

    # ── 单账号签到 ───────────────────────────────────────────
    def _account_lock(self, account_id: int) -> threading.Lock:
        with self._guard:
            lock = self._account_locks.get(account_id)
            if lock is None:
                lock = threading.Lock()
                self._account_locks[account_id] = lock
            return lock

    def run_account(self, account_id: int, trigger: str = "manual") -> dict[str, Any]:
        lock = self._account_lock(account_id)
        if not lock.acquire(blocking=False):
            raise BusyError("该账号正在签到中，请稍候")
        try:
            return self._run_account_locked(account_id, trigger)
        finally:
            lock.release()

    def _run_account_locked(self, account_id: int, trigger: str) -> dict[str, Any]:
        account = self.db.get_account(account_id)
        if not account:
            raise NotFoundError("账号不存在")

        display_name = account.get("remark") or account.get("username") or f"#{account_id}"
        password = self.box.decrypt(account.get("password_enc"))
        started_at = now_iso()
        started_mono = time.monotonic()
        trigger_label = TRIGGER_LABELS.get(trigger, trigger)
        self.log("INFO", f"账号「{display_name}」开始签到（{trigger_label}触发）", account_id)

        status = "failed"
        message = "未知错误"
        reward = ""
        days: int | None = None
        traffic = ""
        sign_total = ""

        try:
            if not password:
                raise ConfigError("账号密码无法解密或为空，请在「账号」里重新编辑保存密码")
            settings = self.get_runtime_settings()
            last_error: CheckinError | None = None

            for attempt in range(1, settings.max_attempts + 1):
                if attempt > 1:
                    self.log(
                        "INFO",
                        f"账号「{display_name}」第 {attempt}/{settings.max_attempts} 次尝试",
                        account_id,
                    )
                try:
                    result = self._attempt(
                        account["username"], password, settings, account_id, display_name
                    )
                except CheckinError as exc:
                    last_error = exc
                    can_retry = bool(exc.retryable) and attempt < settings.max_attempts
                    self.log(
                        "WARN" if can_retry else "ERROR",
                        f"账号「{display_name}」第 {attempt} 次尝试失败：{exc.message}",
                        account_id,
                    )
                    if can_retry:
                        wait = exc.retry_after if exc.retry_after is not None else settings.retry_delay_sec
                        wait = max(0.0, min(float(wait), 300.0))
                        if wait > 0:
                            self._sleep(wait)
                        continue
                    break
                else:
                    status = result.status
                    message = result.message
                    reward = result.reward
                    days = result.days
                    traffic = result.traffic
                    sign_total = result.sign_total
                    last_error = None
                    break

            if last_error is not None:
                status = "failed"
                message = last_error.message

        except CheckinError as exc:
            message = exc.message
            self.log("ERROR", f"账号「{display_name}」{exc.message}", account_id)
        except Exception as exc:  # pragma: no cover - 兜底保护
            message = f"内部错误：{type(exc).__name__}: {exc}"
            self.log("ERROR", f"账号「{display_name}」执行异常：{type(exc).__name__}: {exc}", account_id)
            logger.exception("unexpected error while running account %s", account_id)

        finished_at = now_iso()
        duration_ms = int((time.monotonic() - started_mono) * 1000)

        record_id = self.db.add_record(
            account_id=account_id,
            account_name=display_name,
            started_at=started_at,
            finished_at=finished_at,
            duration_ms=duration_ms,
            trigger=trigger,
            status=status,
            message=message,
            reward=reward,
            days=days,
            traffic=traffic,
            sign_total=sign_total,
        )

        updates: dict[str, Any] = {
            "last_run_at": finished_at,
            "last_status": status,
            "last_message": message,
            "last_reward": reward,
            "last_days": days,
            "last_traffic": traffic,
            "last_sign_total": sign_total,
        }
        if status in ("success", "already"):
            updates["signed_date"] = today_in_tz(self.get_runtime_settings().timezone)
        if self.db.get_account(account_id):
            self.db.update_account(account_id, **updates)

        if status == "success":
            self.log("SUCCESS", f"账号「{display_name}」签到成功：{message}（{duration_ms / 1000:.1f}s）", account_id)
        elif status == "already":
            self.log("SUCCESS", f"账号「{display_name}」今日已签到（{duration_ms / 1000:.1f}s）", account_id)
        else:
            self.log("ERROR", f"账号「{display_name}」签到失败：{message}（{duration_ms / 1000:.1f}s）", account_id)

        record = self.db.get_record(record_id)
        assert record is not None
        return record

    def _attempt(
        self,
        username: str,
        password: str,
        settings: RuntimeSettings,
        account_id: int,
        display_name: str,
    ) -> RunResult:
        if not settings.gateway_url:
            raise ConfigError("未配置 captcha-gateway 地址，请先在「设置」中填写")

        client = self._client_factory()
        natfrp = NatfrpClient(client)
        gateway = self._gateway_factory(
            settings.gateway_url, settings.gateway_api_key, float(settings.gateway_timeout)
        )

        def log(level: str, text: str) -> None:
            self.log(level, f"账号「{display_name}」{text}", account_id)

        try:
            log("INFO", "正在打开 natfrp 登录入口…")
            natfrp.prime_login_session()

            # 极验登录验证码可能下发 space（3D 空间点选）等暂不支持的题型，或遇到滑块
            # 风控 error_113：网关返回 50001 时换一张新的登录验证码退避重试，而不是直接浪费整轮尝试。
            login_solution = None
            last_gateway_error: GatewayError | None = None
            for login_try in range(1, LOGIN_CAPTCHA_TRIES + 1):
                log("INFO", "正在获取登录验证码配置…")
                gt, challenge = natfrp.fetch_login_captcha()
                log(
                    "INFO",
                    f"正在请求 captcha-gateway 识别登录验证码（challenge {challenge[:8]}…，"
                    f"第 {login_try}/{LOGIN_CAPTCHA_TRIES} 张）",
                )
                try:
                    login_solution = gateway.solve(gt, challenge)
                    break
                except GatewayError as exc:
                    last_gateway_error = exc
                    if not exc.retryable or exc.code != 50001:
                        raise
                    if login_try < LOGIN_CAPTCHA_TRIES:
                        log(
                            "WARN",
                            f"登录验证码未通过（{exc.message}），换一张登录验证码重试…",
                        )
                        self._sleep(_captcha_retry_delay(login_try))
            if login_solution is None:
                detail = last_gateway_error.message if last_gateway_error else "未知原因"
                raise NatfrpError(
                    f"登录验证码连续 {LOGIN_CAPTCHA_TRIES} 张未通过：{detail}",
                    retryable=True,
                    code="login_captcha",
                )

            log("INFO", "登录验证码已通过，正在提交账号密码…")
            natfrp.submit_login(username, password, login_solution.challenge, login_solution.validate)
            natfrp.complete_openid_login()

            info = natfrp.get_user_info()
            state = parse_sign_status(info)
            log(
                "INFO",
                f"登录成功：{state.username or username}，可用流量 {format_bytes(state.available_bytes) or '未知'}",
            )

            if state.signed:
                msg = f"今日已签到，连续签到 {state.days if state.days is not None else '?'} 天"
                return RunResult(
                    "already",
                    msg,
                    days=state.days,
                    traffic=format_bytes(state.available_bytes),
                    sign_total=format_gib(state.sign_total),
                )

            if state.sign_disabled:
                raise ConfigError("natfrp 当前已关闭签到功能（sign.config=false）")

            log("INFO", "今日尚未签到，正在获取签到验证码配置…")
            gt2, challenge2 = natfrp.get_sign_captcha()
            sign_solution = None
            last_sign_gateway_error: GatewayError | None = None
            for sign_try in range(1, SIGN_CAPTCHA_TRIES + 1):
                log(
                    "INFO",
                    f"正在请求 captcha-gateway 识别签到验证码（challenge {challenge2[:8]}…，"
                    f"第 {sign_try}/{SIGN_CAPTCHA_TRIES} 张）",
                )
                try:
                    sign_solution = gateway.solve(gt2, challenge2)
                    break
                except GatewayError as exc:
                    last_sign_gateway_error = exc
                    if not exc.retryable or exc.code != 50001:
                        raise
                    if sign_try < SIGN_CAPTCHA_TRIES:
                        log(
                            "WARN",
                            f"签到验证码未通过（{exc.message}），换一张签到验证码重试…",
                        )
                        self._sleep(_captcha_retry_delay(sign_try))
                        gt2, challenge2 = natfrp.get_sign_captcha()
            if sign_solution is None:
                detail = last_sign_gateway_error.message if last_sign_gateway_error else "未知原因"
                raise NatfrpError(
                    f"签到验证码连续 {SIGN_CAPTCHA_TRIES} 张未通过：{detail}",
                    retryable=True,
                    code="sign_captcha",
                )
            log("INFO", "签到验证码已通过，正在提交签到…")
            sign_message, _payload = natfrp.submit_sign(
                sign_solution.challenge, sign_solution.validate
            )

            info_after = natfrp.get_user_info()
            state_after = parse_sign_status(info_after)
            if not state_after.signed:
                raise NatfrpError(
                    f"签到提交后状态未变更：{sign_message}",
                    retryable=True,
                    code="sign_not_effective",
                )

            reward = extract_reward(sign_message)
            log(
                "INFO",
                f"签到成功：{sign_message}；连续签到 {state_after.days if state_after.days is not None else '?'} 天，"
                f"可用流量 {format_bytes(state_after.available_bytes) or '未知'}",
            )
            return RunResult(
                "success",
                sign_message or "签到成功",
                reward=reward,
                days=state_after.days,
                traffic=format_bytes(state_after.available_bytes),
                sign_total=format_gib(state_after.sign_total),
            )
        finally:
            try:
                client.close()
            except Exception:  # pragma: no cover
                pass

    # ── 定时批量执行 ──────────────────────────────────────────
    def run_scheduled_accounts(self, trigger: str = "schedule") -> list[dict[str, Any]]:
        settings = self.get_runtime_settings()
        today = today_in_tz(settings.timezone)
        accounts = self.db.list_accounts()
        enabled = [account for account in accounts if account["enabled"]]
        if not enabled:
            self.log("INFO", "定时任务：没有已启用的账号")
            return []

        results: list[dict[str, Any]] = []
        for index, account in enumerate(enabled):
            account_id = account["id"]
            name = account["remark"] or account["username"]
            if account.get("signed_date") == today and account.get("last_status") in ("success", "already"):
                self.log("INFO", f"定时任务：账号「{name}」今日已完成，跳过", account_id)
                continue
            try:
                results.append(self.run_account(account_id, trigger))
            except BusyError:
                self.log("WARN", f"定时任务：账号「{name}」正在执行中，跳过", account_id)
            except NotFoundError:
                pass
            if index < len(enabled) - 1 and self._account_delay_sec > 0:
                self._sleep(self._account_delay_sec)
        return results