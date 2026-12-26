import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.main import create_app
from app.timeutil import now_iso


@pytest.fixture
def app_client(tmp_path):
    config = AppConfig(
        data_dir=tmp_path / "data",
        admin_password="admin-secret",
        scheduler_enabled=False,
    )
    app = create_app(config)
    with TestClient(app) as client:
        yield client, app


def login(client: TestClient, username: str = "admin", password: str = "admin-secret"):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def test_health_index_and_static(app_client) -> None:
    client, app = app_client
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    index = client.get("/")
    assert index.status_code == 200
    assert "NatFrp 自动签到" in index.text
    assert "__ASSET_VERSION__" not in index.text
    assert '?v=' in index.text
    assert 'rel="manifest"' in index.text
    assert 'type="module"' in index.text
    assert index.headers["cache-control"] == "no-cache"

    script = client.get("/static/js/app.js")
    assert script.status_code == 200
    assert "./dashboard.js" in script.text

    dashboard = client.get("/static/js/dashboard.js")
    assert dashboard.status_code == 200
    assert "loadOverview" in dashboard.text
    assert "no-cache" in dashboard.headers.get("cache-control", "")

    # 旧单文件脚本已拆分移除
    assert client.get("/static/app.js").status_code == 404

    css = client.get("/static/style.css")
    assert css.status_code == 200
    assert "--accent" in css.text
    assert ".skeleton" in css.text
    assert "prefers-reduced-motion" in css.text
    assert "no-cache" in css.headers.get("cache-control", "")

    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.headers["content-type"].startswith("application/manifest+json")
    icons = [icon["src"] for icon in manifest.json()["icons"]]
    assert "/static/icons/icon-192.png" in icons
    assert "/static/icons/icon-512.png" in icons

    icon = client.get("/static/icons/icon-192.png")
    assert icon.status_code == 200
    assert icon.headers["content-type"] == "image/png"

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "addEventListener('fetch'" in sw.text


def test_auth_required_and_login_flow(app_client) -> None:
    client, app = app_client
    assert client.get("/api/overview").status_code == 401

    status = client.get("/api/auth/status").json()
    assert status["auth_required"] is True
    assert status["logged_in"] is False

    assert login(client, password="wrong").status_code == 401
    ok = login(client)
    assert ok.status_code == 200
    assert ok.json()["ok"] is True

    status = client.get("/api/auth/status").json()
    assert status["logged_in"] is True
    assert status["username"] == "admin"

    overview = client.get("/api/overview")
    assert overview.status_code == 200
    data = overview.json()
    assert data["auth_required"] is True
    assert data["summary"]["accounts"] == 0
    assert data["schedule"]["time"] == "08:30"
    assert data["schedule"]["jitter_minutes"] == 10
    assert data["gateway_configured"] is False

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/overview").status_code == 401


def test_login_rate_limit(app_client) -> None:
    client, app = app_client
    for _ in range(5):
        assert login(client, password="bad").status_code == 401
    blocked = login(client)
    assert blocked.status_code == 429


def test_open_mode_without_admin_password(tmp_path) -> None:
    app = create_app(
        AppConfig(data_dir=tmp_path / "data", admin_password="", scheduler_enabled=False)
    )
    with TestClient(app) as client:
        status = client.get("/api/auth/status").json()
        assert status == {"auth_required": False, "logged_in": True, "username": "admin"}
        overview = client.get("/api/overview")
        assert overview.status_code == 200
        assert overview.json()["auth_required"] is False


def test_account_crud_and_secret_handling(app_client) -> None:
    client, app = app_client
    login(client)

    created = client.post(
        "/api/accounts",
        json={"remark": "主号", "username": "tester", "password": "pw-123"},
    )
    assert created.status_code == 201
    account = created.json()
    assert account["remark"] == "主号"
    assert account["username"] == "tester"
    assert "password" not in account
    assert "password_enc" not in account
    account_id = account["id"]

    row = app.state.db.get_account(account_id)
    assert row["password_enc"] != "pw-123"
    assert app.state.box.decrypt(row["password_enc"]) == "pw-123"

    listing = client.get("/api/accounts").json()
    assert len(listing) == 1
    assert listing[0]["id"] == account_id

    # 不传密码 → 原密码保持
    updated = client.put(f"/api/accounts/{account_id}", json={"remark": "NAS", "enabled": False})
    assert updated.status_code == 200
    assert updated.json()["remark"] == "NAS"
    assert updated.json()["enabled"] is False
    row = app.state.db.get_account(account_id)
    assert app.state.box.decrypt(row["password_enc"]) == "pw-123"

    # 修改密码
    updated = client.put(f"/api/accounts/{account_id}", json={"password": "new-pw"})
    assert updated.status_code == 200
    row = app.state.db.get_account(account_id)
    assert app.state.box.decrypt(row["password_enc"]) == "new-pw"

    # 修改用户名 → 清空上次统计
    app.state.db.update_account(
        account_id, last_status="success", signed_date="2026-12-25", last_days=5
    )
    updated = client.put(f"/api/accounts/{account_id}", json={"username": "tester2"})
    assert updated.status_code == 200
    row = app.state.db.get_account(account_id)
    assert row["username"] == "tester2"
    assert row["last_status"] is None
    assert row["signed_date"] is None

    # 参数校验
    assert client.post("/api/accounts", json={"username": "", "password": "x"}).status_code == 400
    assert client.post("/api/accounts", json={"username": "u", "password": ""}).status_code == 400

    assert client.delete(f"/api/accounts/{account_id}").status_code == 200
    assert client.get("/api/accounts").json() == []
    assert client.delete(f"/api/accounts/{account_id}").status_code == 404


def test_settings_validation_and_secret_storage(app_client) -> None:
    client, app = app_client
    login(client)

    response = client.put(
        "/api/settings",
        json={
            "gateway_url": "192.168.1.10:8000",
            "gateway_api_key": "gw-key-secret",
            "schedule_time": "09:15",
            "schedule_jitter_minutes": 20,
            "timezone": "Asia/Shanghai",
            "max_attempts": 4,
            "retry_delay_sec": 15,
            "gateway_timeout": 90,
            "catch_up": False,
        },
    )
    assert response.status_code == 200
    data = response.json()
    assert data["gateway_url"] == "http://192.168.1.10:8000/solve"
    assert data["gateway_api_key_set"] is True
    assert "gateway_api_key" not in data
    assert "gateway_api_key_enc" not in data
    assert data["schedule_time"] == "09:15"
    assert data["schedule_jitter_minutes"] == 20
    assert data["max_attempts"] == 4
    assert data["catch_up"] is False
    assert data["gateway_timeout"] == 90

    raw = app.state.db.get_settings()
    assert raw["gateway_api_key_enc"] != "gw-key-secret"
    assert app.state.box.decrypt(raw["gateway_api_key_enc"]) == "gw-key-secret"

    # 不传 Key → 保持原 Key
    response = client.put("/api/settings", json={"schedule_time": "10:00"})
    assert response.status_code == 200
    assert response.json()["gateway_api_key_set"] is True
    assert response.json()["gateway_url"] == "http://192.168.1.10:8000/solve"

    # 清除 Key
    response = client.put("/api/settings", json={"clear_gateway_api_key": True})
    assert response.status_code == 200
    assert response.json()["gateway_api_key_set"] is False

    # 非法参数
    assert client.put("/api/settings", json={"schedule_time": "25:99"}).status_code == 400
    assert client.put("/api/settings", json={"schedule_jitter_minutes": -1}).status_code == 400
    assert client.put("/api/settings", json={"schedule_jitter_minutes": 61}).status_code == 400
    assert client.put("/api/settings", json={"max_attempts": 99}).status_code == 400
    assert client.put("/api/settings", json={"timezone": "Mars/Olympus"}).status_code == 400
    assert client.put("/api/settings", json={"gateway_url": "ftp://bad"}).status_code == 400


def test_manual_checkin_records_and_logs(app_client, monkeypatch) -> None:
    client, app = app_client
    login(client)
    account = client.post("/api/accounts", json={"username": "tester", "password": "pw"}).json()

    def fake_run(account_id, trigger="manual"):
        assert account_id == account["id"]
        assert trigger == "manual"
        record_id = app.state.db.add_record(
            account_id=account_id,
            account_name="tester",
            started_at="2026-12-25T00:00:00+00:00",
            finished_at="2026-12-25T00:00:02+00:00",
            duration_ms=2000,
            trigger=trigger,
            status="success",
            message="运气不错，获得 1.6 GiB 流量。",
            reward="1.6 GiB",
            days=12,
            traffic="11.60 GiB",
            sign_total="52.10 GiB",
        )
        return app.state.db.get_record(record_id)

    monkeypatch.setattr(app.state.service, "run_account", fake_run)
    response = client.post(f"/api/accounts/{account['id']}/checkin")
    assert response.status_code == 200
    record = response.json()
    assert record["status"] == "success"
    assert record["reward"] == "1.6 GiB"

    records = client.get("/api/records").json()
    assert records["total"] == 1
    assert records["items"][0]["status"] == "success"
    assert client.get("/api/records", params={"status": "failed"}).json()["total"] == 0

    app.state.db.add_log("INFO", "hello log", account["id"])
    logs = client.get("/api/logs").json()["items"]
    assert logs and logs[-1]["message"] == "hello log"
    assert client.delete("/api/logs").json()["ok"] is True
    assert client.get("/api/logs").json()["items"] == []


def test_manual_checkin_busy_and_not_found(app_client, monkeypatch) -> None:
    client, app = app_client
    login(client)
    account = client.post("/api/accounts", json={"username": "tester", "password": "pw"}).json()

    def busy_run(account_id, trigger="manual"):
        from app.errors import BusyError

        raise BusyError("该账号正在签到中，请稍候")

    monkeypatch.setattr(app.state.service, "run_account", busy_run)
    assert client.post(f"/api/accounts/{account['id']}/checkin").status_code == 409

    monkeypatch.undo()
    assert client.post("/api/accounts/999/checkin").status_code == 404


def test_gateway_test_endpoint(app_client, monkeypatch) -> None:
    client, app = app_client
    login(client)
    assert client.post("/api/gateway/test").status_code == 400

    client.put("/api/settings", json={"gateway_url": "http://gw.local:8000/solve"})
    called = {}

    def fake_get(url, timeout=8.0, follow_redirects=True):
        called["url"] = url
        return httpx.Response(200, request=httpx.Request("GET", url))

    monkeypatch.setattr("app.main.httpx.get", fake_get)
    response = client.post("/api/gateway/test")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is True
    assert called["url"] == "http://gw.local:8000"
    assert data["url"] == "http://gw.local:8000"
    assert isinstance(data["latency_ms"], int)
    assert "http://gw.local:8000" in data["message"]
    assert "ms" in data["message"]


def test_gateway_test_unreachable_reports_url(app_client, monkeypatch) -> None:
    client, app = app_client
    login(client)
    client.put("/api/settings", json={"gateway_url": "http://gw.local:8000/solve"})

    def fake_get(url, timeout=8.0, follow_redirects=True):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr("app.main.httpx.get", fake_get)
    response = client.post("/api/gateway/test")
    assert response.status_code == 200
    data = response.json()
    assert data["ok"] is False
    assert data["url"] == "http://gw.local:8000"
    assert data["latency_ms"] is None
    assert "http://gw.local:8000" in data["message"]


def test_schedule_preview_endpoint(app_client) -> None:
    client, app = app_client
    assert client.get(
        "/api/schedule/preview", params={"schedule_time": "08:30"}
    ).status_code == 401

    login(client)
    saved_before = client.get("/api/settings").json()
    response = client.get(
        "/api/schedule/preview",
        params={"schedule_time": "09:15", "jitter_minutes": 20, "timezone": "Asia/Shanghai"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["time"] == "09:15"
    assert data["jitter_minutes"] == 20
    assert data["timezone"] == "Asia/Shanghai"
    assert data["next_run_at"]
    assert isinstance(data["next_run_ts"], int)

    # 预览不应修改已保存的定时设置
    saved_after = client.get("/api/settings").json()
    assert saved_after["schedule_time"] == saved_before["schedule_time"]
    assert saved_after["schedule_jitter_minutes"] == saved_before["schedule_jitter_minutes"]
    assert saved_after["timezone"] == saved_before["timezone"]

    zero = client.get(
        "/api/schedule/preview",
        params={"schedule_time": "07:00", "jitter_minutes": 0},
    )
    assert zero.status_code == 200
    assert zero.json()["jitter_minutes"] == 0
    assert zero.json()["timezone"] == "Asia/Shanghai"

    assert client.get(
        "/api/schedule/preview", params={"schedule_time": "25:99"}
    ).status_code == 400
    assert client.get(
        "/api/schedule/preview",
        params={"schedule_time": "08:30", "timezone": "Mars/Olympus"},
    ).status_code == 400
    assert client.get(
        "/api/schedule/preview", params={"schedule_time": "08:30", "jitter_minutes": -1}
    ).status_code == 422
    assert client.get(
        "/api/schedule/preview", params={"schedule_time": "08:30", "jitter_minutes": 61}
    ).status_code == 422


def test_records_and_logs_filters(app_client) -> None:
    client, app = app_client
    login(client)
    db = app.state.db
    db.add_record(
        account_id=1,
        account_name="alpha",
        started_at="2026-12-20T01:00:00+00:00",
        finished_at="2026-12-20T01:00:02+00:00",
        duration_ms=1500,
        trigger="schedule",
        status="success",
        message="获得 1.6 GiB 流量",
        reward="1.6 GiB",
        days=3,
    )
    db.add_record(
        account_id=2,
        account_name="beta",
        started_at="2026-12-24T10:00:00+00:00",
        finished_at="2026-12-24T10:00:05+00:00",
        duration_ms=5200,
        trigger="manual",
        status="failed",
        message="验证码识别失败",
    )
    db.add_record(
        account_id=1,
        account_name="alpha",
        started_at="2026-12-25T02:00:00+00:00",
        finished_at="2026-12-25T02:00:03+00:00",
        duration_ms=3000,
        trigger="catchup",
        status="already",
        message="今日已签到 100%",
        reward="100%",
        days=4,
    )

    assert client.get("/api/records").json()["total"] == 3
    assert client.get("/api/records", params={"q": "alpha"}).json()["total"] == 2
    assert client.get("/api/records", params={"q": "验证码"}).json()["total"] == 1
    assert client.get("/api/records", params={"q": "1.6 GiB"}).json()["total"] == 1
    # LIKE 通配符按字面匹配
    assert client.get("/api/records", params={"q": "%"}).json()["total"] == 1
    assert client.get("/api/records", params={"q": "_"}).json()["total"] == 0
    assert client.get("/api/records", params={"q": "   "}).json()["total"] == 3

    since = "2026-12-24T00:00:00+00:00"
    assert client.get("/api/records", params={"since": since}).json()["total"] == 2
    combined = client.get("/api/records", params={"since": since, "q": "alpha"}).json()
    assert combined["total"] == 1
    assert combined["items"][0]["status"] == "already"
    assert client.get("/api/records").json()["items"][0]["account_name"] == "alpha"

    db.add_log("INFO", "login ok", 1)
    db.add_log("ERROR", "captcha failed 100%", 1)
    db.add_log("WARN", "retry later", 1)
    logs = client.get("/api/logs", params={"q": "captcha"}).json()["items"]
    assert len(logs) == 1
    assert logs[0]["level"] == "ERROR"
    logs = client.get("/api/logs", params={"q": "100%"}).json()["items"]
    assert len(logs) == 1
    logs = client.get("/api/logs", params={"q": "%"}).json()["items"]
    assert len(logs) == 1
    assert client.get("/api/logs", params={"q": "_"}).json()["items"] == []
    warn_logs = client.get("/api/logs", params={"level": "WARN"}).json()["items"]
    assert len(warn_logs) == 1
    assert warn_logs[0]["message"] == "retry later"


def test_record_cleanup_config_env(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("RECORD_RETENTION_DAYS", raising=False)
    monkeypatch.delenv("RECORD_MAX_COUNT", raising=False)
    config = AppConfig.from_env()
    assert config.record_retention_days == 90
    assert config.record_max_count == 5000

    monkeypatch.setenv("RECORD_RETENTION_DAYS", "0")
    monkeypatch.setenv("RECORD_MAX_COUNT", "123")
    config = AppConfig.from_env()
    assert config.record_retention_days == 0
    assert config.record_max_count == 123

    monkeypatch.setenv("RECORD_RETENTION_DAYS", "-5")
    monkeypatch.setenv("RECORD_MAX_COUNT", "abc")
    config = AppConfig.from_env()
    assert config.record_retention_days == 90
    assert config.record_max_count == 5000


def test_records_cleanup_on_startup(tmp_path) -> None:
    data_dir = tmp_path / "data"

    def add(db, started_at: str):
        return db.add_record(
            account_id=1,
            account_name="tester",
            started_at=started_at,
            finished_at=started_at,
            duration_ms=1000,
            trigger="schedule",
            status="success",
            message="ok",
        )

    app1 = create_app(
        AppConfig(
            data_dir=data_dir,
            admin_password="admin-secret",
            scheduler_enabled=False,
        )
    )
    old_id = add(app1.state.db, "2020-01-01T00:00:00+00:00")
    fresh_id = add(app1.state.db, now_iso())
    app1.state.db.close()

    # 两项都设为 0：关闭自动清理，记录全部保留
    app_keep = create_app(
        AppConfig(
            data_dir=data_dir,
            admin_password="admin-secret",
            scheduler_enabled=False,
            record_retention_days=0,
            record_max_count=0,
        )
    )
    assert app_keep.state.db.list_records(limit=10)[1] == 2
    app_keep.state.db.close()

    # 启动时按 30 天保留清理超期记录
    app2 = create_app(
        AppConfig(
            data_dir=data_dir,
            admin_password="admin-secret",
            scheduler_enabled=False,
            record_retention_days=30,
            record_max_count=0,
        )
    )
    with TestClient(app2) as client:
        login(client)
        data = client.get("/api/records").json()
        assert data["total"] == 1
        assert data["items"][0]["id"] == fresh_id
        assert app2.state.db.get_record(old_id) is None
        overview = client.get("/api/overview").json()
        assert overview["records_total"] == 1


def test_records_cleanup_on_startup_by_max_count(tmp_path) -> None:
    data_dir = tmp_path / "data"
    app1 = create_app(
        AppConfig(
            data_dir=data_dir,
            admin_password="admin-secret",
            scheduler_enabled=False,
            record_retention_days=0,
            record_max_count=0,
        )
    )
    ids = []
    for i in range(4):
        ids.append(
            app1.state.db.add_record(
                account_id=1,
                account_name="tester",
                started_at=f"2026-12-2{i}T00:00:00+00:00",
                finished_at=f"2026-12-2{i}T00:00:01+00:00",
                duration_ms=1000,
                trigger="schedule",
                status="success",
                message="ok",
            )
        )
    app1.state.db.close()

    app2 = create_app(
        AppConfig(
            data_dir=data_dir,
            admin_password="admin-secret",
            scheduler_enabled=False,
            record_retention_days=0,
            record_max_count=2,
        )
    )
    with TestClient(app2) as client:
        login(client)
        data = client.get("/api/records").json()
        assert data["total"] == 2
        assert sorted(item["id"] for item in data["items"]) == ids[-2:]
