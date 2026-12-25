"""SakuraFrp (natfrp.com) 纯 HTTP 登录与签到客户端。

流程概要：
1. GET https://www.natfrp.com/cgi/user/login 并跟随重定向到 OpenID 登录页
2. GET https://openid.13a.com/cgi/captcha?login 取 gt + challenge
3. （由 captcha-gateway 解出 validate）
4. POST https://openid.13a.com/cgi/password/login 提交账号密码 + 极验参数
5. GET https://openid.13a.com/redirect 跟随重定向回 natfrp 建立会话
6. GET https://www.natfrp.com/cgi/v4/user/info 查看 sign.signed
7. 未签到：GET /cgi/v4/user/sign?gt -> captcha-gateway -> POST /cgi/v4/user/sign -> 复查
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urljoin

import httpx

from .errors import NatfrpError

BASE_URL = "https://www.natfrp.com"
OPENID_URL = "https://openid.13a.com"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
COMMON_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
}
AJAX_HEADERS = {"X-Requested-With": "XMLHttpRequest"}
MAX_REDIRECTS = 12


def default_client(timeout: float = 30.0) -> httpx.Client:
    return httpx.Client(
        follow_redirects=False,
        timeout=timeout,
        headers=dict(COMMON_HEADERS),
    )


@dataclass
class SignStatus:
    signed: bool = False
    days: int | None = None
    last: str = ""
    sign_total: float | None = None
    available_bytes: int | None = None
    used_today_bytes: int | None = None
    username: str = ""
    uid: int | None = None
    sign_disabled: bool = False


def _jsonish(text: str) -> Any:
    """解析 JSON，兼容 JSONP 包裹（callback({...})）。"""
    text = (text or "").strip().lstrip("\ufeff")
    if not text:
        raise ValueError("empty response")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.match(r"^[\w$.]+\s*\((.*)\)\s*;?$", text, flags=re.DOTALL)
        if match:
            return json.loads(match.group(1))
        raise


def _snippet(resp: httpx.Response, limit: int = 120) -> str:
    try:
        text = resp.text
    except Exception:
        return ""
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def parse_sign_status(info: dict[str, Any]) -> SignStatus:
    sign = info.get("sign")
    if not isinstance(sign, dict):
        sign = {}

    available = used = None
    traffic = info.get("traffic")
    if isinstance(traffic, list) and len(traffic) >= 2:
        try:
            used = int(traffic[0])
            available = int(traffic[1])
        except (TypeError, ValueError):
            used = available = None

    days: int | None
    try:
        days = int(sign.get("days")) if sign.get("days") is not None else None
    except (TypeError, ValueError):
        days = None

    sign_total: float | None
    try:
        sign_total = float(sign.get("traffic")) if sign.get("traffic") is not None else None
    except (TypeError, ValueError):
        sign_total = None

    uid = info.get("id")
    try:
        uid = int(uid) if uid is not None else None
    except (TypeError, ValueError):
        uid = None

    config = sign.get("config")
    return SignStatus(
        signed=bool(sign.get("signed")),
        days=days,
        last=str(sign.get("last") or ""),
        sign_total=sign_total,
        available_bytes=available,
        used_today_bytes=used,
        username=str(info.get("name") or ""),
        uid=uid,
        sign_disabled=(config is False),
    )


class NatfrpClient:
    """一次签到流程复用一个实例（内部持有会话 Cookie 的 httpx.Client）。"""

    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    # ── HTTP 基础 ────────────────────────────────────────────
    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        try:
            return self.client.request(method, url, **kwargs)
        except httpx.TimeoutException as exc:
            raise NatfrpError(
                f"访问 natfrp 超时（{url}）", retryable=True, code="timeout"
            ) from exc
        except httpx.HTTPError as exc:
            raise NatfrpError(
                f"访问 natfrp 网络错误：{type(exc).__name__}: {exc}",
                retryable=True,
                code="network",
            ) from exc

    def follow_redirects(self, resp: httpx.Response, max_hops: int = MAX_REDIRECTS) -> httpx.Response:
        hops = 0
        while resp.is_redirect and hops < max_hops:
            location = resp.headers.get("location")
            if not location:
                break
            next_url = urljoin(str(resp.url), location)
            resp = self._request("GET", next_url, headers={"Referer": str(resp.url)})
            hops += 1
        return resp

    # ── 登录链路 ─────────────────────────────────────────────
    def prime_login_session(self) -> str:
        """访问 natfrp 登录入口，完整走完 OAuth 重定向到 OpenID 登录页。"""
        resp = self._request("GET", f"{BASE_URL}/cgi/user/login")
        resp = self.follow_redirects(resp)
        final_url = str(resp.url)
        if resp.status_code >= 400:
            raise NatfrpError(
                f"打开 natfrp 登录入口失败（HTTP {resp.status_code}）",
                retryable=resp.status_code >= 500,
                code="login_entry",
            )
        if "openid.13a.com" not in final_url:
            raise NatfrpError(
                f"打开登录入口后未跳转到 OpenID 登录页（停留在 {final_url}）",
                retryable=True,
                code="login_entry",
            )
        return final_url

    def fetch_login_captcha(self) -> tuple[str, str]:
        """获取 OpenID 登录的极验 v3 gt + challenge。"""
        resp = self._request(
            "GET",
            f"{OPENID_URL}/cgi/captcha?login",
            headers={"Referer": f"{OPENID_URL}/login", **AJAX_HEADERS},
        )
        if resp.status_code != 200:
            raise NatfrpError(
                f"获取登录验证码配置失败（HTTP {resp.status_code}）：{_snippet(resp)}",
                retryable=resp.status_code >= 500,
                code="login_captcha",
            )
        try:
            data = resp.json()
        except Exception as exc:
            raise NatfrpError(
                f"登录验证码接口返回非 JSON：{_snippet(resp)}",
                retryable=True,
                code="login_captcha",
            ) from exc

        if not isinstance(data, dict) or not data.get("success"):
            message = data.get("message") if isinstance(data, dict) else ""
            if not isinstance(message, str) or not message:
                message = json.dumps(data, ensure_ascii=False)[:160] if data else "未知错误"
            if "频繁" in message:
                raise NatfrpError(
                    f"natfrp 登录验证码触发频率限制：{message}",
                    retryable=False,
                    code="rate_limited",
                )
            raise NatfrpError(
                f"获取登录验证码配置失败：{message}",
                retryable=True,
                code="login_captcha",
            )

        message_obj = data.get("message")
        if not isinstance(message_obj, dict):
            message_obj = {}
        gt = str(message_obj.get("gt") or "").strip()
        challenge = str(message_obj.get("challenge") or "").strip()
        if not gt or not challenge:
            raise NatfrpError(
                "登录验证码配置缺少 gt 或 challenge",
                retryable=True,
                code="login_captcha",
            )
        return gt, challenge

    def submit_login(self, username: str, password: str, challenge: str, validate: str) -> None:
        """提交 OpenID 账号密码 + 极验 v3 参数。"""
        form = {
            "username": username,
            "password": password,
            "geetest_id": challenge,
            "geetest_challenge": challenge,
            "geetest_validate": validate,
            "geetest_seccode": f"{validate}|jordan",
        }
        resp = self._request(
            "POST",
            f"{OPENID_URL}/cgi/password/login",
            data=form,
            headers={
                "Referer": f"{OPENID_URL}/login",
                "Origin": OPENID_URL,
                "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                **AJAX_HEADERS,
            },
        )

        payload: Any = None
        try:
            payload = resp.json()
        except Exception:
            payload = None

        if isinstance(payload, dict):
            if payload.get("success"):
                return
            message = payload.get("message") or payload.get("msg") or ""
            if not isinstance(message, str) or not message:
                message = json.dumps(payload, ensure_ascii=False)[:160]
            if "频繁" in message:
                raise NatfrpError(
                    f"登录被 natfrp 限制：{message}",
                    retryable=False,
                    code="rate_limited",
                )
            if any(key in message for key in ("密码", "账号", "用户", "账密")) and "验证" not in message:
                raise NatfrpError(
                    f"登录失败：{message}", retryable=False, code="credentials"
                )
            raise NatfrpError(
                f"登录失败：{message}", retryable=True, code="login_failed"
            )

        if resp.status_code in (200, 302):
            # 极少数情况返回 302，后续以 /cgi/v4/user/info 作为最终判定
            return
        raise NatfrpError(
            f"登录接口返回异常（HTTP {resp.status_code}）：{_snippet(resp)}",
            retryable=resp.status_code >= 500,
            code="login_failed",
        )

    def complete_openid_login(self) -> str:
        """登录成功后经 /redirect 跳回 natfrp，建立 natfrp 侧会话。"""
        resp = self._request(
            "GET", f"{OPENID_URL}/redirect", headers={"Referer": f"{OPENID_URL}/login"}
        )
        resp = self.follow_redirects(resp)
        final_url = str(resp.url)
        if "natfrp.com" not in final_url:
            raise NatfrpError(
                "OpenID 登录后未跳转回 natfrp，登录态建立失败",
                retryable=True,
                code="openid_redirect",
            )
        if resp.status_code >= 400:
            raise NatfrpError(
                f"OpenID 跳转回 natfrp 失败（HTTP {resp.status_code}）",
                retryable=resp.status_code >= 500,
                code="openid_redirect",
            )
        return final_url

    # ── 用户信息 / 签到 ───────────────────────────────────────
    def get_user_info(self) -> dict[str, Any]:
        resp = self._request(
            "GET",
            f"{BASE_URL}/cgi/v4/user/info",
            headers={"Referer": f"{BASE_URL}/user/"},
        )
        if resp.status_code != 200:
            raise NatfrpError(
                f"读取用户信息失败（HTTP {resp.status_code}）",
                retryable=resp.status_code >= 500,
                code="user_info",
            )
        try:
            data = resp.json()
        except Exception as exc:
            raise NatfrpError(
                f"读取用户信息失败：接口返回非 JSON（{_snippet(resp)}）",
                retryable=True,
                code="user_info",
            ) from exc
        if not isinstance(data, dict) or not ("name" in data or "id" in data):
            raise NatfrpError(
                f"读取用户信息失败：{_snippet(resp)}",
                retryable=True,
                code="user_info",
            )
        return data

    def get_sign_captcha(self) -> tuple[str, str]:
        resp = self._request(
            "GET",
            f"{BASE_URL}/cgi/v4/user/sign?gt",
            headers={"Referer": f"{BASE_URL}/user/", **AJAX_HEADERS},
        )
        if resp.status_code != 200:
            raise NatfrpError(
                f"获取签到验证码配置失败（HTTP {resp.status_code}）：{_snippet(resp)}",
                retryable=resp.status_code >= 500,
                code="sign_captcha",
            )
        try:
            data = _jsonish(resp.text)
        except Exception as exc:
            raise NatfrpError(
                f"签到验证码接口返回无法解析：{_snippet(resp)}",
                retryable=True,
                code="sign_captcha",
            ) from exc
        if not isinstance(data, dict) or not data.get("gt") or not data.get("challenge"):
            message = ""
            if isinstance(data, dict):
                message = str(data.get("message") or data.get("msg") or "")
                if not message:
                    message = json.dumps(data, ensure_ascii=False)[:160]
            else:
                message = _snippet(resp)
            if "频繁" in message:
                raise NatfrpError(
                    f"签到验证码触发频率限制：{message}",
                    retryable=False,
                    code="rate_limited",
                )
            if message and any(word in message for word in ("已签到", "已经签到")):
                raise NatfrpError(message, retryable=True, code="already")
            raise NatfrpError(
                f"获取签到验证码配置失败：{message or '未知错误'}",
                retryable=True,
                code="sign_captcha",
            )
        return str(data["gt"]).strip(), str(data["challenge"]).strip()

    def submit_sign(self, challenge: str, validate: str) -> tuple[str, Any]:
        """提交签到，返回 (消息文本, 原始 JSON)。是否真正成功以复查 user/info 为准。"""
        form = {
            "geetest_challenge": challenge,
            "geetest_validate": validate,
            "geetest_seccode": f"{validate}|jordan",
        }
        resp = self._request(
            "POST",
            f"{BASE_URL}/cgi/v4/user/sign",
            data=form,
            headers={
                "Referer": f"{BASE_URL}/user/",
                "Origin": BASE_URL,
                "Content-Type": "application/x-www-form-urlencoded",
                **AJAX_HEADERS,
            },
        )

        payload: Any = None
        try:
            payload = resp.json()
        except Exception:
            payload = None

        message = ""
        if isinstance(payload, str):
            message = payload.strip()
        elif isinstance(payload, dict):
            for key in ("message", "msg", "data"):
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    message = value.strip()
                    break
            if not message and (
                payload.get("status") in ("success", "ok") or payload.get("code") == 0
            ):
                message = "签到请求已提交"
            if not message:
                message = json.dumps(payload, ensure_ascii=False)[:200]
        elif resp.text:
            message = resp.text.strip()[:200]

        if resp.status_code >= 400:
            raise NatfrpError(
                f"提交签到失败（HTTP {resp.status_code}）：{message or '无返回内容'}",
                retryable=resp.status_code >= 500,
                code="sign_submit",
            )
        return message or "签到请求已提交", payload