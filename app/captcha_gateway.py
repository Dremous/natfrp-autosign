"""captcha-gateway 客户端。

对接 https://github.com/Dremous/captcha-gateway 的极验 v3 打码接口：

    GET /solve?version=3&gt=...&challenge=...
    Header: X-API-Key: <key>

成功返回统一 JSON 信封：
    {"code": 0, "message": "ok", "request_id": "...",
     "data": {"challenge": "...", "validate": "..."}}
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from .errors import ConfigError, GatewayError

RETRYABLE_CODES = {50001, 42901, 50301, 50302}

_CODE_HINTS = {
    40001: "captcha-gateway 判定缺少必填参数（40001）",
    40002: "captcha-gateway 不支持该 version 参数（40002）",
    40101: "captcha-gateway 拒绝了 API Key（40101），请在「设置」中检查 Key",
    40400: "captcha-gateway 接口路径不存在（40400），地址应为 http://<主机>:8000/solve",
    40500: "captcha-gateway 请求方法不允许（40500）",
    42901: "captcha-gateway 请求频率超限（42901）",
    50000: "captcha-gateway 内部异常（50000）",
    50001: "captcha-gateway 未能识别验证码（50001）",
    50301: "captcha-gateway 服务繁忙（50301）",
    50302: "captcha-gateway 排队超时（50302）",
}


def normalize_gateway_url(url: str) -> str:
    """把用户填写的地址规范成 /solve 接口地址。

    - 缺少协议时自动补 http://
    - 只有主机/根路径时补 /solve
    - 已带 /solve 路径时保持原样
    """
    raw = (url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "http://" + raw
    parts = urlsplit(raw)
    path = parts.path.rstrip("/")
    if path == "":
        path = "/solve"
    return urlunsplit((parts.scheme, parts.netloc, path, parts.query, ""))


def gateway_origin(url: str) -> str:
    """取 captcha-gateway 的站点根地址，用于连通性测试。"""
    parts = urlsplit(normalize_gateway_url(url))
    if not parts.scheme or not parts.netloc:
        return ""
    return f"{parts.scheme}://{parts.netloc}"


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        return None
    return max(0.0, min(seconds, 300.0))


def _as_code(payload: dict[str, Any]) -> int | None:
    code = payload.get("code")
    if isinstance(code, bool):
        return None
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


@dataclass
class GatewaySolution:
    challenge: str
    validate: str
    request_id: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


class CaptchaGatewayClient:
    def __init__(
        self,
        url: str,
        api_key: str = "",
        timeout: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.url = normalize_gateway_url(url)
        self.api_key = (api_key or "").strip()
        self.timeout = timeout
        self._external_client = client

    def solve(self, gt: str, challenge: str, version: str = "3") -> GatewaySolution:
        if not self.url:
            raise ConfigError("未配置 captcha-gateway 地址，请先在「设置」中填写")

        headers = {
            "Accept": "application/json",
            "User-Agent": "natfrp-autosign/1.0",
        }
        if self.api_key:
            headers["X-API-Key"] = self.api_key
        params = {"version": str(version), "gt": gt, "challenge": challenge}

        owns_client = self._external_client is None
        client = httpx.Client(follow_redirects=True, timeout=self.timeout) if owns_client else self._external_client
        assert client is not None
        try:
            response = client.get(self.url, params=params, headers=headers, timeout=self.timeout)
        except httpx.TimeoutException as exc:
            raise GatewayError(
                f"请求 captcha-gateway 超时（{self.timeout:.0f} 秒），识别可能仍在进行，稍后会重试",
                retryable=True,
                code="timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise GatewayError(
                f"无法连接 captcha-gateway：{type(exc).__name__}: {exc}",
                retryable=True,
                code="network",
            ) from exc
        finally:
            if owns_client:
                client.close()

        retry_after = _parse_retry_after(response.headers.get("Retry-After"))

        try:
            payload = response.json()
        except Exception as exc:
            raise GatewayError(
                f"captcha-gateway 返回了非 JSON 响应（HTTP {response.status_code}），"
                "请确认地址指向 /solve 接口",
                retryable=response.status_code >= 500,
                code="bad_response",
            ) from exc

        if not isinstance(payload, dict):
            raise GatewayError(
                "captcha-gateway 返回格式异常（不是 JSON 对象）",
                retryable=False,
                code="bad_response",
            )

        code = _as_code(payload)
        message = str(payload.get("message") or "").strip()
        request_id = str(payload.get("request_id") or "")

        if code == 0:
            data = payload.get("data")
            if not isinstance(data, dict):
                raise GatewayError(
                    "captcha-gateway 返回成功但缺少 data 字段",
                    retryable=True,
                    code="bad_response",
                )
            new_challenge = str(data.get("challenge") or challenge).strip()
            validate = str(data.get("validate") or "").strip()
            if not validate:
                raise GatewayError(
                    "captcha-gateway 返回成功但 validate 为空，将重试",
                    retryable=True,
                    code=50001,
                )
            return GatewaySolution(
                challenge=new_challenge,
                validate=validate,
                request_id=request_id,
                raw=payload,
            )

        retryable = code in RETRYABLE_CODES or response.status_code in (429, 500, 502, 503, 504)
        hint = _CODE_HINTS.get(code) if code is not None else None
        if hint:
            text = hint
            if message and message.lower() not in ("ok", "error"):
                text = f"{hint}：{message}"
        else:
            text = f"captcha-gateway 返回错误（code={code}，HTTP {response.status_code}）"
            if message:
                text = f"{text}：{message}"
        if request_id:
            text = f"{text} [request_id={request_id}]"
        if code in (42901, 50301, 50302) and retry_after is not None:
            text = f"{text}，{retry_after:.0f} 秒后重试"
        raise GatewayError(
            text,
            retryable=retryable,
            retry_after=retry_after,
            code=code if code is not None else response.status_code,
        )