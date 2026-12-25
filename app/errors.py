"""统一异常类型：带 user-facing message、是否可重试与 retry_after。"""

from __future__ import annotations


class CheckinError(Exception):
    """签到流程中的可预期错误。"""

    kind = "internal"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        retry_after: float | None = None,
        code: str | int | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.retryable = retryable
        self.retry_after = retry_after
        self.code = code


class ConfigError(CheckinError):
    """配置缺失或不合法。"""

    kind = "config"


class GatewayError(CheckinError):
    """captcha-gateway 请求失败。"""

    kind = "gateway"


class NatfrpError(CheckinError):
    """natfrp / OpenID 交互失败。"""

    kind = "natfrp"


class ServiceError(Exception):
    """服务层业务异常（API 层会转换为 HTTP 状态码）。"""


class NotFoundError(ServiceError):
    pass


class BusyError(ServiceError):
    pass


class ValidationError(ServiceError):
    pass