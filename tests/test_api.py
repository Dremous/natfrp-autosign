import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import AppConfig
from app.main import create_app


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

    script = client.get("/static/app.js")
    assert script.status_code == 200
    assert "loadOverview" in script.text

    css = client.get("/static/style.css")
    assert css.status_code == 200
    assert "--accent" in css.text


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
    assert response.json()["ok"] is True
    assert called["url"] == "http://gw.local:8000"