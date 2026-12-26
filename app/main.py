"""FastAPI 入口：暴露 WebUI 静态资源与 /api 接口。"""

from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time as time_module
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import __version__
from .captcha_gateway import gateway_origin
from .config import AppConfig
from .errors import BusyError, NotFoundError, ValidationError
from .scheduler import Scheduler
from .security import SecretBox, SessionSigner
from .service import CheckinService
from .storage import Database
from .timeutil import now_iso, today_in_tz

SESSION_COOKIE = "natfrp_autosign_session"


def compute_asset_version(static_dir: Path) -> str:
    """按静态资源内容计算版本号，用于 index.html 的 ?v= 参数，发版后自动失效旧缓存。"""
    digest = hashlib.sha256()
    if static_dir.is_dir():
        for path in sorted(p for p in static_dir.rglob("*") if p.is_file()):
            rel = path.relative_to(static_dir).as_posix()
            digest.update(rel.encode("utf-8"))
            digest.update(b"\0")
            try:
                digest.update(path.read_bytes())
            except OSError:
                continue
            digest.update(b"\0")
    return digest.hexdigest()[:10]


class LoginPayload(BaseModel):
    username: str = ""
    password: str = ""


class AccountCreatePayload(BaseModel):
    remark: str = ""
    username: str
    password: str
    enabled: bool = True


class AccountUpdatePayload(BaseModel):
    remark: str | None = None
    username: str | None = None
    password: str | None = None
    enabled: bool | None = None


class SettingsPayload(BaseModel):
    gateway_url: str | None = None
    gateway_api_key: str | None = None
    clear_gateway_api_key: bool = False
    schedule_time: str | None = None
    schedule_jitter_minutes: int | None = None
    timezone: str | None = None
    max_attempts: int | None = None
    retry_delay_sec: int | None = None
    gateway_timeout: int | None = None
    catch_up: bool | None = None


def _safe_equals(left: str, right: str) -> bool:
    return hmac.compare_digest(left.encode("utf-8"), right.encode("utf-8"))


class AccessLogFilter(logging.Filter):
    """过滤 uvicorn.access：errors 模式只保留 4xx/5xx 并静默 /api/health；off 全关。"""

    def __init__(self, mode: str = "errors") -> None:
        super().__init__("natfrp-access-log")
        self.mode = mode

    def filter(self, record: logging.LogRecord) -> bool:
        if self.mode == "all":
            return True
        if self.mode == "off":
            return False
        args = record.args
        # 标准 HTTP 访问日志参数：(client_addr, method, path, http_version, status_code)
        if not isinstance(args, tuple) or len(args) < 5:
            return True
        path = str(args[2] or "")
        status = args[4]
        if path.startswith("/api/health"):
            return False
        return isinstance(status, int) and status >= 400


def configure_access_log(mode: str) -> None:
    """按 ACCESS_LOG 模式配置 uvicorn.access 过滤器（重复调用不会叠加）。"""
    access_logger = logging.getLogger("uvicorn.access")
    for existing in list(access_logger.filters):
        if isinstance(existing, AccessLogFilter):
            access_logger.removeFilter(existing)
    if mode == "all":
        return
    access_logger.addFilter(AccessLogFilter(mode))


def create_app(config: AppConfig | None = None) -> FastAPI:
    config = config or AppConfig.from_env()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    configure_access_log(config.access_log)

    config.data_dir.mkdir(parents=True, exist_ok=True)
    box = SecretBox(config.data_dir / "secret.key")
    signer = SessionSigner(config.data_dir / "session.key")
    db = Database(
        config.data_dir / "natfrp-autosign.db",
        record_retention_days=config.record_retention_days,
        record_max_count=config.record_max_count,
    )
    removed_records = db.cleanup_records()
    if removed_records:
        logging.getLogger(__name__).info(
            "启动清理：已删除 %d 条历史签到记录", removed_records
        )
    service = CheckinService(db, box, config)
    scheduler = Scheduler(service, db, config) if config.scheduler_enabled else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if scheduler is not None:
            scheduler.start()
        try:
            yield
        finally:
            if scheduler is not None:
                await scheduler.stop()
            db.close()

    app = FastAPI(
        title="natfrp-autosign",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.config = config
    app.state.db = db
    app.state.box = box
    app.state.signer = signer
    app.state.service = service
    app.state.scheduler = scheduler

    # ── 全局异常 → JSON ──────────────────────────────────────
    @app.exception_handler(ValidationError)
    async def _handle_validation(_request: Request, exc: ValidationError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(NotFoundError)
    async def _handle_not_found(_request: Request, exc: NotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(BusyError)
    async def _handle_busy(_request: Request, exc: BusyError) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    # ── 登录限速（内存） ──────────────────────────────────────
    login_failures: dict[str, list[float]] = {}
    failures_lock = threading.Lock()

    def _check_login_rate(ip: str) -> None:
        now = time_module.time()
        with failures_lock:
            recent = [stamp for stamp in login_failures.get(ip, []) if now - stamp < 300]
            login_failures[ip] = recent
            if len(recent) >= 5:
                raise HTTPException(status_code=429, detail="登录失败次数过多，请 5 分钟后再试")

    def _record_login_failure(ip: str) -> None:
        with failures_lock:
            login_failures.setdefault(ip, []).append(time_module.time())

    def _clear_login_failures(ip: str) -> None:
        with failures_lock:
            login_failures.pop(ip, None)

    def _current_user(request: Request) -> str | None:
        token = request.cookies.get(SESSION_COOKIE)
        return signer.verify(token) if token else None

    def require_auth(request: Request) -> str:
        if not config.admin_password:
            return "open"
        user = _current_user(request)
        if not user:
            raise HTTPException(status_code=401, detail="未登录或登录已过期")
        return user

    # ── 公开接口 ─────────────────────────────────────────────
    public = APIRouter(prefix="/api")

    @public.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__, "time": now_iso()}

    @public.get("/auth/status")
    def auth_status(request: Request) -> dict[str, Any]:
        if not config.admin_password:
            return {
                "auth_required": False,
                "logged_in": True,
                "username": config.admin_username,
            }
        user = _current_user(request)
        return {
            "auth_required": True,
            "logged_in": bool(user),
            "username": user if user else None,
        }

    @public.post("/auth/login")
    def auth_login(payload: LoginPayload, request: Request, response: Response) -> dict[str, Any]:
        if not config.admin_password:
            return {"ok": True, "auth_required": False, "username": config.admin_username}
        ip = request.client.host if request.client else "unknown"
        _check_login_rate(ip)
        ok = _safe_equals(payload.username.strip(), config.admin_username) and _safe_equals(
            payload.password, config.admin_password
        )
        if not ok:
            _record_login_failure(ip)
            raise HTTPException(status_code=401, detail="用户名或密码错误")
        _clear_login_failures(ip)
        token = signer.issue(config.admin_username)
        response.set_cookie(
            key=SESSION_COOKIE,
            value=token,
            max_age=signer.ttl_seconds,
            httponly=True,
            samesite="lax",
            secure=config.cookie_secure,
            path="/",
        )
        return {"ok": True, "auth_required": True, "username": config.admin_username}

    @public.post("/auth/logout")
    def auth_logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    # ── 需要登录的接口 ────────────────────────────────────────
    protected = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

    @protected.get("/overview")
    def overview() -> dict[str, Any]:
        accounts = service.list_accounts_public()
        recent_records, records_total = db.list_records(limit=8)
        settings = service.get_runtime_settings()
        today = today_in_tz(settings.timezone)
        return {
            "accounts": accounts,
            "summary": {
                "accounts": len(accounts),
                "enabled": sum(1 for item in accounts if item["enabled"]),
                "signed_today": sum(1 for item in accounts if item["signed_today"]),
                "today": today,
            },
            "schedule": service.schedule_info(),
            "gateway_configured": bool(settings.gateway_url),
            "recent_records": recent_records,
            "records_total": records_total,
            "server_time": now_iso(),
            "version": __version__,
            "auth_required": bool(config.admin_password),
        }

    @protected.get("/accounts")
    def list_accounts() -> list[dict[str, Any]]:
        return service.list_accounts_public()

    @protected.post("/accounts", status_code=201)
    def create_account(payload: AccountCreatePayload) -> dict[str, Any]:
        return service.create_account(
            payload.remark, payload.username, payload.password, payload.enabled
        )

    @protected.put("/accounts/{account_id}")
    def update_account(account_id: int, payload: AccountUpdatePayload) -> dict[str, Any]:
        return service.update_account(account_id, payload.model_dump())

    @protected.delete("/accounts/{account_id}")
    def delete_account(account_id: int) -> dict[str, Any]:
        service.delete_account(account_id)
        return {"ok": True}

    @protected.post("/accounts/{account_id}/checkin")
    def checkin_account(account_id: int) -> dict[str, Any]:
        return service.run_account(account_id, "manual")

    @protected.get("/records")
    def list_records(
        account_id: int | None = None,
        status: str | None = None,
        since: str | None = None,
        q: str | None = None,
        limit: int = Query(20, ge=1, le=200),
        offset: int = Query(0, ge=0),
    ) -> dict[str, Any]:
        items, total = db.list_records(
            account_id=account_id,
            status=status,
            limit=limit,
            offset=offset,
            since=(since or "").strip() or None,
            q=(q or "").strip() or None,
        )
        return {"items": items, "total": total}

    @protected.get("/logs")
    def list_logs(
        level: str | None = None,
        after_id: int | None = None,
        q: str | None = None,
        limit: int = Query(200, ge=1, le=500),
    ) -> dict[str, Any]:
        return {
            "items": db.list_logs(
                level=level,
                after_id=after_id,
                limit=limit,
                q=(q or "").strip() or None,
            )
        }

    @protected.delete("/logs")
    def clear_logs() -> dict[str, Any]:
        db.clear_logs()
        return {"ok": True}

    @protected.get("/settings")
    def get_settings() -> dict[str, Any]:
        return service.public_settings()

    @protected.put("/settings")
    def put_settings(payload: SettingsPayload) -> dict[str, Any]:
        return service.update_settings(payload.model_dump())

    @protected.get("/schedule/preview")
    def schedule_preview(
        schedule_time: str,
        jitter_minutes: int = Query(10, ge=0, le=60),
        timezone: str | None = None,
    ) -> dict[str, Any]:
        return service.preview_schedule(schedule_time, jitter_minutes, timezone)

    @protected.post("/gateway/test")
    def test_gateway() -> dict[str, Any]:
        settings = service.get_runtime_settings()
        if not settings.gateway_url:
            raise HTTPException(status_code=400, detail="请先填写并保存 captcha-gateway 地址")
        origin = gateway_origin(settings.gateway_url)
        if not origin:
            return {"ok": False, "status_code": None, "message": "captcha-gateway 地址格式不正确"}
        started = time_module.monotonic()
        try:
            resp = httpx.get(origin, timeout=8.0, follow_redirects=True)
        except httpx.HTTPError as exc:
            return {
                "ok": False,
                "status_code": None,
                "url": origin,
                "latency_ms": None,
                "message": f"无法连接 {origin}：{type(exc).__name__}: {exc}",
            }
        latency_ms = int((time_module.monotonic() - started) * 1000)
        return {
            "ok": resp.status_code < 500,
            "status_code": resp.status_code,
            "url": origin,
            "latency_ms": latency_ms,
            "message": f"已连接到 {origin}（HTTP {resp.status_code}，{latency_ms} ms）",
        }

    app.include_router(public)
    app.include_router(protected)

    # ── 静态 WebUI ───────────────────────────────────────────
    static_dir = Path(__file__).resolve().parent / "static"
    asset_version = compute_asset_version(static_dir)
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.middleware("http")
    async def static_cache_control(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            # 始终向服务端校验（命中 ETag 时返回 304），配合 index.html 的 ?v=hash 避免发版后旧缓存
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.get("/", include_in_schema=False)
    def index() -> HTMLResponse:
        html = (static_dir / "index.html").read_text(encoding="utf-8")
        html = html.replace("__ASSET_VERSION__", asset_version)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest() -> JSONResponse:
        return JSONResponse(
            {
                "name": "NatFrp 自动签到",
                "short_name": "NatFrp 签到",
                "description": "SakuraFrp 每日自动签到管理后台",
                "lang": "zh-CN",
                "start_url": "/",
                "scope": "/",
                "display": "standalone",
                "background_color": "#0a0f1e",
                "theme_color": "#0a0f1e",
                "icons": [
                    {
                        "src": "/static/icons/icon-192.png",
                        "sizes": "192x192",
                        "type": "image/png",
                        "purpose": "any",
                    },
                    {
                        "src": "/static/icons/icon-512.png",
                        "sizes": "512x512",
                        "type": "image/png",
                        "purpose": "any maskable",
                    },
                ],
            },
            media_type="application/manifest+json",
        )

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> FileResponse:
        return FileResponse(
            str(static_dir / "sw.js"),
            media_type="application/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon() -> Response:
        return Response(status_code=204)

    return app


# 启动方式：uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080