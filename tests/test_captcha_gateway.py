import httpx
import pytest

from app.captcha_gateway import CaptchaGatewayClient, gateway_origin, normalize_gateway_url
from app.errors import ConfigError, GatewayError


def make_client(handler, url: str = "http://gw.local:8000", api_key: str = "test-key") -> CaptchaGatewayClient:
    http = httpx.Client(transport=httpx.MockTransport(handler))
    return CaptchaGatewayClient(url, api_key=api_key, timeout=120, client=http)


def test_normalize_gateway_url() -> None:
    assert normalize_gateway_url("") == ""
    assert normalize_gateway_url("192.168.1.10:8000") == "http://192.168.1.10:8000/solve"
    assert normalize_gateway_url("http://gw:8000/") == "http://gw:8000/solve"
    assert normalize_gateway_url("http://gw:8000/solve") == "http://gw:8000/solve"
    assert normalize_gateway_url("https://gw.example.com/custom/solve/") == "https://gw.example.com/custom/solve"
    assert gateway_origin("http://gw:8000/solve") == "http://gw:8000"
    assert gateway_origin("") == ""


def test_solve_success() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-api-key")
        return httpx.Response(
            200,
            json={
                "code": 0,
                "message": "ok",
                "request_id": "rid-1",
                "data": {"challenge": "new-ch", "validate": "v-123"},
            },
        )

    solution = make_client(handler).solve("gt-1", "ch-1")
    assert solution.challenge == "new-ch"
    assert solution.validate == "v-123"
    assert solution.request_id == "rid-1"
    assert "version=3" in seen["url"]
    assert "gt=gt-1" in seen["url"]
    assert "challenge=ch-1" in seen["url"]
    assert seen["key"] == "test-key"


def test_solve_missing_url() -> None:
    http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    gateway = CaptchaGatewayClient("", "", 120, client=http)
    with pytest.raises(ConfigError):
        gateway.solve("g", "c")


def test_solve_retryable_recognition_failure() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            500,
            json={"code": 50001, "message": "recognition failed", "request_id": "r-1", "data": None},
        )

    with pytest.raises(GatewayError) as exc_info:
        make_client(handler).solve("g", "c")
    error = exc_info.value
    assert error.retryable is True
    assert error.code == 50001
    assert "50001" in error.message
    assert "r-1" in error.message


def test_solve_auth_error_not_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            json={"code": 40101, "message": "invalid key", "request_id": "r-2", "data": None},
        )

    with pytest.raises(GatewayError) as exc_info:
        make_client(handler).solve("g", "c")
    error = exc_info.value
    assert error.retryable is False
    assert error.code == 40101
    assert "API Key" in error.message


def test_solve_rate_limit_retry_after() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            headers={"Retry-After": "7"},
            json={"code": 42901, "message": "too many", "request_id": "r-3", "data": None},
        )

    with pytest.raises(GatewayError) as exc_info:
        make_client(handler).solve("g", "c")
    error = exc_info.value
    assert error.retryable is True
    assert error.retry_after == 7.0
    assert "7 秒后重试" in error.message


def test_solve_timeout_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout", request=request)

    with pytest.raises(GatewayError) as exc_info:
        make_client(handler).solve("g", "c")
    assert exc_info.value.retryable is True
    assert "超时" in exc_info.value.message


def test_solve_network_error_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(GatewayError) as exc_info:
        make_client(handler).solve("g", "c")
    assert exc_info.value.retryable is True
    assert "无法连接 captcha-gateway" in exc_info.value.message


def test_solve_non_json_response() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, text="<html>bad gateway</html>")

    with pytest.raises(GatewayError) as exc_info:
        make_client(handler).solve("g", "c")
    assert exc_info.value.retryable is True
    assert "非 JSON" in exc_info.value.message


def test_solve_empty_validate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": 0, "data": {"challenge": "c", "validate": ""}})

    with pytest.raises(GatewayError) as exc_info:
        make_client(handler).solve("g", "c")
    assert exc_info.value.retryable is True