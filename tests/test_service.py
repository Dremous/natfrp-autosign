from datetime import datetime

import httpx

from app.captcha_gateway import GatewaySolution
from app.config import AppConfig
from app.errors import GatewayError
from app.natfrp import COMMON_HEADERS
from app.security import SecretBox
from app.service import (
    CAPTCHA_RETRY_DELAYS,
    LOGIN_CAPTCHA_TRIES,
    SIGN_CAPTCHA_TRIES,
    CheckinService,
)
from app.storage import Database
from app.timeutil import today_in_tz
from fakes import FakeGateway, FakeNatfrpSite, form_get


def build_service(
    tmp_path,
    site: FakeNatfrpSite,
    *,
    gateway: FakeGateway | None = None,
    max_attempts: int = 3,
    retry_delay: int = 0,
    configure_gateway: bool = True,
    sleeps: list[float] | None = None,
):
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    config = AppConfig(data_dir=data_dir, scheduler_enabled=False)
    box = SecretBox(data_dir / "secret.key")
    db = Database(data_dir / "db.sqlite")
    gw = gateway if gateway is not None else FakeGateway()
    service = CheckinService(
        db,
        box,
        config,
        client_factory=lambda: httpx.Client(
            transport=httpx.MockTransport(site.handler),
            follow_redirects=False,
            headers=dict(COMMON_HEADERS),
        ),
        gateway_factory=lambda url, key, timeout: gw,
        sleep_fn=(sleeps.append if sleeps is not None else (lambda seconds: None)),
        account_delay_sec=0,
    )
    if configure_gateway:
        service.update_settings(
            {
                "gateway_url": "http://gw.local:8000",
                "gateway_api_key": "gateway-secret-key",
                "max_attempts": max_attempts,
                "retry_delay_sec": retry_delay,
                "gateway_timeout": 120,
            }
        )
    return service, db, box, gw


def test_checkin_success_flow(tmp_path) -> None:
    site = FakeNatfrpSite()
    service, db, box, gateway = build_service(tmp_path, site)

    account = service.create_account("主号", "tester", "natfrp-password-123")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "success"
    assert record["reward"] == "1.6 GiB"
    assert record["days"] == 11
    assert record["traffic"] == "11.60 GiB"
    assert record["sign_total"] == "52.10 GiB"
    assert "获得 1.6 GiB 流量" in record["message"]
    assert record["trigger"] == "manual"

    # 登录 + 签到各调用一次 gateway
    assert [call["gt"] for call in gateway.calls] == ["login-gt", "sign-gt"]
    assert [call["version"] for call in gateway.calls] == ["3", "3"]

    login_form = site.login_submissions[0]
    assert form_get(login_form, "username") == "tester"
    assert form_get(login_form, "geetest_id") == "login-challenge"
    assert form_get(login_form, "geetest_challenge") == "login-challenge"
    assert form_get(login_form, "geetest_validate") == "validate-1"
    assert form_get(login_form, "geetest_seccode") == "validate-1|jordan"

    sign_form = site.sign_submissions[0]
    assert form_get(sign_form, "geetest_challenge") == "sign-challenge"
    assert form_get(sign_form, "geetest_validate") == "validate-2"
    assert form_get(sign_form, "geetest_seccode") == "validate-2|jordan"

    updated = db.get_account(account["id"])
    assert updated["last_status"] == "success"
    assert updated["last_reward"] == "1.6 GiB"
    assert updated["last_days"] == 11
    assert updated["last_traffic"] == "11.60 GiB"
    assert updated["signed_date"] == today_in_tz("Asia/Shanghai")

    # 密码落库为密文，可解密；日志不含密码与网关 Key；公开视图不含密文
    assert updated["password_enc"] != "natfrp-password-123"
    assert box.decrypt(updated["password_enc"]) == "natfrp-password-123"
    log_text = "\n".join(row["message"] for row in db.list_logs(limit=500))
    assert "natfrp-password-123" not in log_text
    assert "gateway-secret-key" not in log_text

    public = service.list_accounts_public()[0]
    assert "password_enc" not in public
    assert "password" not in public
    assert public["signed_today"] is True


def test_already_signed_skips_sign(tmp_path) -> None:
    site = FakeNatfrpSite(signed_initial=True)
    service, db, box, gateway = build_service(tmp_path, site)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "already"
    assert record["days"] == 10
    assert record["traffic"] == "10.00 GiB"
    assert "今日已签到" in record["message"]
    assert [call["gt"] for call in gateway.calls] == ["login-gt"]
    assert site.sign_submissions == []


def test_sign_not_effective_retries_then_fails(tmp_path) -> None:
    site = FakeNatfrpSite(signed_after=False)
    service, db, box, gateway = build_service(tmp_path, site, max_attempts=2)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert "签到提交后状态未变更" in record["message"]
    assert len(gateway.calls) == 4  # 每次尝试：登录验证码 + 签到验证码
    assert len(site.sign_submissions) == 2
    assert db.get_account(account["id"])["last_status"] == "failed"


def test_login_captcha_rate_limited_is_not_retried(tmp_path) -> None:
    site = FakeNatfrpSite(login_captcha_error="操作频繁, 请 24 小时后重试")
    service, db, box, gateway = build_service(tmp_path, site, max_attempts=3)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert "频率限制" in record["message"]
    assert "24 小时" in record["message"]
    assert gateway.calls == []
    assert site.login_submissions == []


def test_wrong_password_fails_fast(tmp_path) -> None:
    site = FakeNatfrpSite(login_response={"success": False, "message": "用户名或密码错误"})
    service, db, box, gateway = build_service(tmp_path, site, max_attempts=3)

    account = service.create_account("", "tester", "bad-pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert "用户名或密码错误" in record["message"]
    assert len(gateway.calls) == 1
    assert len(site.login_submissions) == 1


def test_gateway_recognition_error_retries_with_new_captcha(tmp_path) -> None:
    site = FakeNatfrpSite()
    sign_error = GatewayError(
        "captcha-gateway 未能识别验证码（50001）：playwright slide failed: error_113",
        retryable=True,
        code=50001,
    )
    gateway = FakeGateway(
        plan=[
            GatewaySolution(challenge="login-challenge", validate="login-validate"),
            *[sign_error for _ in range(SIGN_CAPTCHA_TRIES)],
            GatewaySolution(challenge="login-challenge", validate="login-validate-2"),
            GatewaySolution(challenge="sign-challenge", validate="sign-validate-2"),
        ]
    )
    service, db, box, _gateway = build_service(tmp_path, site, gateway=gateway, max_attempts=3)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "success"
    assert len(gateway.calls) == 1 + SIGN_CAPTCHA_TRIES + 2
    assert [call["gt"] for call in gateway.calls] == (
        ["login-gt"] + ["sign-gt"] * SIGN_CAPTCHA_TRIES + ["login-gt", "sign-gt"]
    )
    assert form_get(site.login_submissions[-1], "geetest_validate") == "login-validate-2"
    assert form_get(site.sign_submissions[-1], "geetest_validate") == "sign-validate-2"


def test_gateway_non_retryable_error_stops_immediately(tmp_path) -> None:
    site = FakeNatfrpSite()
    gateway = FakeGateway(
        plan=[GatewayError("captcha-gateway 拒绝了 API Key（40101）", retryable=False, code=40101)]
    )
    service, db, box, _gateway = build_service(tmp_path, site, gateway=gateway, max_attempts=3)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert "API Key" in record["message"]
    assert len(gateway.calls) == 1


def test_login_captcha_switches_challenge_on_50001(tmp_path) -> None:
    """登录验证码遇到 50001（如极验下发 space 题型）时换一张重试，不消耗整轮尝试。"""
    site = FakeNatfrpSite()
    gateway = FakeGateway(
        plan=[
            GatewayError(
                "captcha-gateway 未能识别验证码（50001）：solve failed: 不支持的验证码题型 pic_type=space",
                retryable=True,
                code=50001,
            ),
            GatewaySolution(challenge="login-challenge", validate="login-validate-2"),
            GatewaySolution(challenge="sign-challenge", validate="sign-validate-2"),
        ]
    )
    service, db, box, _gateway = build_service(tmp_path, site, gateway=gateway, max_attempts=1)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "success"
    assert [call["gt"] for call in gateway.calls] == ["login-gt", "login-gt", "sign-gt"]
    assert len(site.login_submissions) == 1
    assert form_get(site.login_submissions[-1], "geetest_validate") == "login-validate-2"
    assert form_get(site.sign_submissions[-1], "geetest_validate") == "sign-validate-2"
    updated = db.get_account(account["id"])
    assert updated["last_status"] == "success"


def test_login_captcha_exhausts_tries_without_spending_attempts(tmp_path) -> None:
    site = FakeNatfrpSite()
    gateway = FakeGateway(
        plan=[
            GatewayError(
                "captcha-gateway 未能识别验证码（50001）：solve failed: 不支持的验证码题型 pic_type=space",
                retryable=True,
                code=50001,
            )
            for _ in range(LOGIN_CAPTCHA_TRIES)
        ]
    )
    service, db, box, _gateway = build_service(tmp_path, site, gateway=gateway, max_attempts=1)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert f"登录验证码连续 {LOGIN_CAPTCHA_TRIES} 张未通过" in record["message"]
    assert "space" in record["message"]
    assert len(gateway.calls) == LOGIN_CAPTCHA_TRIES
    assert site.login_submissions == []
    assert site.sign_submissions == []


def test_login_captcha_non_50001_gateway_error_not_switched(tmp_path) -> None:
    """限流/鉴权等非 50001 错误不换验证码，直接按原重试逻辑处理。"""
    site = FakeNatfrpSite()
    gateway = FakeGateway(
        plan=[GatewayError("captcha-gateway 请求频率超限（42901）", retryable=True, code=42901)]
    )
    service, db, box, _gateway = build_service(tmp_path, site, gateway=gateway, max_attempts=1)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert "42901" in record["message"]
    assert len(gateway.calls) == 1
    assert site.login_submissions == []


def test_sign_captcha_switches_challenge_on_50001_and_backoff(tmp_path) -> None:
    """签到验证码遇到 50001（如滑块风控 error_113）时换一张签到验证码，并按 2/4/8 秒退避。"""
    site = FakeNatfrpSite()
    sleeps: list[float] = []
    gateway = FakeGateway(
        plan=[
            GatewaySolution(challenge="login-challenge", validate="login-validate"),
            GatewayError(
                "captcha-gateway 未能识别验证码（50001）：playwright slide failed: error_113",
                retryable=True,
                code=50001,
            ),
            GatewayError(
                "captcha-gateway 未能识别验证码（50001）：playwright slide failed: error_113",
                retryable=True,
                code=50001,
            ),
            GatewayError(
                "captcha-gateway 未能识别验证码（50001）：playwright slide failed: error_113",
                retryable=True,
                code=50001,
            ),
            GatewaySolution(challenge="sign-challenge", validate="sign-validate-2"),
        ]
    )
    service, db, box, _gateway = build_service(
        tmp_path, site, gateway=gateway, max_attempts=1, sleeps=sleeps
    )

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "success"
    assert [call["gt"] for call in gateway.calls] == ["login-gt", "sign-gt", "sign-gt", "sign-gt", "sign-gt"]
    sign_gets = [
        path
        for method, path in site.requests
        if method == "GET" and path.startswith("www.natfrp.com/cgi/v4/user/sign")
    ]
    assert len(sign_gets) == SIGN_CAPTCHA_TRIES
    assert len(site.sign_submissions) == 1
    assert form_get(site.sign_submissions[-1], "geetest_validate") == "sign-validate-2"
    assert sleeps == [2.0, 4.0, 8.0]
    assert sleeps == list(CAPTCHA_RETRY_DELAYS)


def test_login_captcha_retry_backoff_delays(tmp_path) -> None:
    site = FakeNatfrpSite()
    sleeps: list[float] = []
    gateway = FakeGateway(
        plan=[
            GatewayError(
                "captcha-gateway 未能识别验证码（50001）：error_113",
                retryable=True,
                code=50001,
            ),
            GatewayError(
                "captcha-gateway 未能识别验证码（50001）：error_113",
                retryable=True,
                code=50001,
            ),
            GatewaySolution(challenge="login-challenge", validate="login-validate-3"),
            GatewaySolution(challenge="sign-challenge", validate="sign-validate-3"),
        ]
    )
    service, db, box, _gateway = build_service(
        tmp_path, site, gateway=gateway, max_attempts=1, sleeps=sleeps
    )

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "success"
    assert [call["gt"] for call in gateway.calls] == ["login-gt", "login-gt", "login-gt", "sign-gt"]
    assert sleeps == [2.0, 4.0]


def test_sign_captcha_exhausts_tries_without_spending_attempts(tmp_path) -> None:
    site = FakeNatfrpSite()
    gateway = FakeGateway(
        plan=[
            GatewaySolution(challenge="login-challenge", validate="login-validate"),
            *[
                GatewayError(
                    "captcha-gateway 未能识别验证码（50001）：playwright slide failed: error_113",
                    retryable=True,
                    code=50001,
                )
                for _ in range(SIGN_CAPTCHA_TRIES)
            ],
        ]
    )
    service, db, box, _gateway = build_service(tmp_path, site, gateway=gateway, max_attempts=1)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert f"签到验证码连续 {SIGN_CAPTCHA_TRIES} 张未通过" in record["message"]
    assert "error_113" in record["message"]
    assert len(gateway.calls) == 1 + SIGN_CAPTCHA_TRIES
    assert site.sign_submissions == []


def test_sign_captcha_non_50001_gateway_error_not_switched(tmp_path) -> None:
    site = FakeNatfrpSite()
    gateway = FakeGateway(
        plan=[
            GatewaySolution(challenge="login-challenge", validate="login-validate"),
            GatewayError("captcha-gateway 请求频率超限（42901）", retryable=True, code=42901),
        ]
    )
    service, db, box, _gateway = build_service(tmp_path, site, gateway=gateway, max_attempts=1)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert "42901" in record["message"]
    assert [call["gt"] for call in gateway.calls] == ["login-gt", "sign-gt"]
    sign_gets = [
        path
        for method, path in site.requests
        if method == "GET" and path.startswith("www.natfrp.com/cgi/v4/user/sign")
    ]
    assert len(sign_gets) == 1
    assert site.sign_submissions == []


def test_sign_captcha_supports_jsonp(tmp_path) -> None:
    site = FakeNatfrpSite(sign_jsonp=True)
    service, db, box, gateway = build_service(tmp_path, site)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "success"
    assert [call["gt"] for call in gateway.calls] == ["login-gt", "sign-gt"]


def test_missing_gateway_url_fails_without_network(tmp_path) -> None:
    site = FakeNatfrpSite()
    service, db, box, gateway = build_service(tmp_path, site, configure_gateway=False)

    account = service.create_account("", "tester", "pw")
    record = service.run_account(account["id"], "manual")

    assert record["status"] == "failed"
    assert "未配置 captcha-gateway 地址" in record["message"]
    assert site.requests == []
    assert gateway.calls == []


def test_scheduled_run_skips_accounts_done_today(tmp_path) -> None:
    site = FakeNatfrpSite(signed_initial=True)
    service, db, box, gateway = build_service(tmp_path, site)

    account = service.create_account("", "tester", "pw")
    first = service.run_account(account["id"], "manual")
    assert first["status"] == "already"
    request_count = len(site.requests)

    results = service.run_scheduled_accounts("schedule")
    assert results == []
    assert len(site.requests) == request_count


def test_scheduled_run_skips_disabled_accounts(tmp_path) -> None:
    site = FakeNatfrpSite()
    service, db, box, gateway = build_service(tmp_path, site)

    service.create_account("", "tester", "pw", enabled=False)
    results = service.run_scheduled_accounts("schedule")
    assert results == []
    assert site.requests == []
    assert gateway.calls == []


def test_update_account_requires_username_and_resets_stats(tmp_path) -> None:
    site = FakeNatfrpSite()
    service, db, box, gateway = build_service(tmp_path, site)

    account = service.create_account("备注", "user-a", "pw-a")
    db.update_account(account["id"], last_status="success", signed_date="2026-12-25", last_days=5)

    updated = service.update_account(account["id"], {"username": "user-b"})
    assert updated["username"] == "user-b"
    assert updated["last_status"] is None
    assert updated["signed_date"] is None

    # 不传密码时保持原密码
    assert box.decrypt(db.get_account(account["id"])["password_enc"]) == "pw-a"

    updated = service.update_account(account["id"], {"password": "pw-b"})
    assert box.decrypt(db.get_account(account["id"])["password_enc"]) == "pw-b"
    assert updated["username"] == "user-b"


def test_schedule_info_jitter_seed_and_range(tmp_path) -> None:
    site = FakeNatfrpSite()
    service, db, box, gateway = build_service(tmp_path, site)

    saved = service.update_settings({"schedule_time": "08:30", "schedule_jitter_minutes": 15})
    assert saved["schedule_jitter_minutes"] == 15
    assert "schedule_jitter_seed" not in saved

    info = service.schedule_info()
    assert info["jitter_minutes"] == 15
    next_run = datetime.fromisoformat(info["next_run_at"])
    base = next_run.replace(hour=8, minute=30, second=0, microsecond=0)
    assert abs((next_run - base).total_seconds()) <= 15 * 60 + 1

    # 首次访问后生成安装级种子并持久化；再次计算同一天偏移稳定
    raw = db.get_settings()
    seed = raw.get("schedule_jitter_seed", "")
    assert len(seed) == 16
    assert service.schedule_info()["next_run_at"] == info["next_run_at"]
    assert db.get_settings()["schedule_jitter_seed"] == seed

    # 关闭波动（0）后恢复准点
    saved = service.update_settings({"schedule_jitter_minutes": 0})
    assert saved["schedule_jitter_minutes"] == 0
    next_plain = datetime.fromisoformat(service.schedule_info()["next_run_at"])
    assert (next_plain.hour, next_plain.minute, next_plain.second) == (8, 30, 0)