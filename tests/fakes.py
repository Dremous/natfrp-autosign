"""测试用假实现：FakeGateway 与 FakeNatfrpSite（httpx.MockTransport handler）。"""

from __future__ import annotations

from urllib.parse import parse_qs

import httpx

from app.captcha_gateway import GatewaySolution


class FakeGateway:
    """按调用顺序返回预设结果；plan 为空时自动成功。"""

    def __init__(self, plan: list | None = None) -> None:
        self.calls: list[dict] = []
        self.plan = list(plan or [])

    def solve(self, gt: str, challenge: str, version: str = "3") -> GatewaySolution:
        self.calls.append({"gt": gt, "challenge": challenge, "version": version})
        if self.plan:
            item = self.plan.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        return GatewaySolution(
            challenge=challenge,
            validate=f"validate-{len(self.calls)}",
        )


def _form_value(form: dict[str, list[str]], key: str) -> str:
    values = form.get(key) or [""]
    return values[0]


class FakeNatfrpSite:
    """模拟 natfrp + OpenID 登录/签到接口。"""

    def __init__(
        self,
        *,
        signed_initial: bool = False,
        signed_after: bool = True,
        login_captcha_error: str | None = None,
        login_response: dict | None = None,
        sign_payload: object = "运气不错，获得 1.6 GiB 流量。",
        sign_jsonp: bool = False,
    ) -> None:
        self.signed = signed_initial
        self.signed_after = signed_after
        self.login_captcha_error = login_captcha_error
        self.login_response = login_response
        self.sign_payload = sign_payload
        self.sign_jsonp = sign_jsonp

        self.days = 10
        self.available_bytes = int(10 * 1024**3)
        self.sign_total = 50.5

        self.login_challenge = "login-challenge"
        self.sign_challenge = "sign-challenge"

        self.requests: list[tuple[str, str]] = []
        self.login_submissions: list[dict[str, list[str]]] = []
        self.sign_submissions: list[dict[str, list[str]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path
        query = request.url.query.decode() if request.url.query else ""
        self.requests.append((request.method, f"{host}{path}" + (f"?{query}" if query else "")))

        if host == "www.natfrp.com" and path == "/cgi/user/login":
            if "code=" in query:
                return httpx.Response(
                    302,
                    headers={"Location": "https://www.natfrp.com/user/login?success"},
                )
            return httpx.Response(
                302,
                headers={
                    "Location": "https://openid.13a.com/oauth/authorize?response_type=code&client_id=abc"
                },
            )

        if host == "openid.13a.com" and path == "/oauth/authorize":
            return httpx.Response(302, headers={"Location": "https://openid.13a.com/login"})

        if host == "openid.13a.com" and path == "/login":
            return httpx.Response(200, text="<html>Nyatwork 登录</html>")

        if host == "openid.13a.com" and path == "/cgi/captcha":
            if self.login_captcha_error:
                return httpx.Response(
                    200, json={"success": False, "message": self.login_captcha_error}
                )
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "message": {"gt": "login-gt", "challenge": self.login_challenge},
                },
            )

        if host == "openid.13a.com" and path == "/cgi/password/login":
            form = parse_qs(request.content.decode())
            self.login_submissions.append(form)
            if self.login_response is not None:
                return httpx.Response(200, json=self.login_response)
            return httpx.Response(200, json={"success": True, "message": None})

        if host == "openid.13a.com" and path == "/redirect":
            return httpx.Response(
                302, headers={"Location": "https://www.natfrp.com/cgi/user/login?code=abc"}
            )

        if host == "www.natfrp.com" and path == "/user/login":
            return httpx.Response(200, text="<html>user home</html>")

        if host == "www.natfrp.com" and path == "/cgi/v4/user/info":
            info = {
                "id": 42,
                "name": "tester",
                "traffic": [0, self.available_bytes],
                "sign": {
                    "config": [1, 4],
                    "signed": self.signed,
                    "last": "2026-12-24",
                    "days": self.days,
                    "traffic": self.sign_total,
                },
            }
            return httpx.Response(200, json=info)

        if host == "www.natfrp.com" and path == "/cgi/v4/user/sign":
            if request.method == "GET":
                if self.sign_jsonp:
                    return httpx.Response(
                        200,
                        text='jsonp_123({"gt": "sign-gt", "challenge": "sign-challenge"});',
                    )
                return httpx.Response(
                    200, json={"gt": "sign-gt", "challenge": self.sign_challenge}
                )
            if request.method == "POST":
                form = parse_qs(request.content.decode())
                self.sign_submissions.append(form)
                if self.signed_after:
                    self.signed = True
                    self.days += 1
                    self.available_bytes += int(1.6 * 1024**3)
                    self.sign_total = round(self.sign_total + 1.6, 2)
                return httpx.Response(200, json=self.sign_payload)

        return httpx.Response(404, text="not found: " + path)


def form_get(form: dict[str, list[str]], key: str) -> str:
    return _form_value(form, key)