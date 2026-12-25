"""本地落库加密与会话签名。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


def _write_private(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


class SecretBox:
    """使用 Fernet 对落库敏感字段（账号密码、captcha-gateway API Key）加密。"""

    def __init__(self, key_path: Path) -> None:
        self.key_path = Path(key_path)
        self._fernet = Fernet(self._load_key())

    def _load_key(self) -> bytes:
        if self.key_path.exists():
            return self.key_path.read_bytes().strip()
        key = Fernet.generate_key()
        _write_private(self.key_path, key)
        return key

    def encrypt(self, value: str | None) -> str:
        if not value:
            return ""
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str | None) -> str:
        if not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return ""


class SessionSigner:
    """WebUI 登录会话：HMAC-SHA256 签名的无状态 token。"""

    def __init__(self, key_path: Path, ttl_seconds: int = 7 * 24 * 3600) -> None:
        self.key_path = Path(key_path)
        self.ttl_seconds = ttl_seconds
        if self.key_path.exists():
            raw = self.key_path.read_bytes().decode("ascii", errors="ignore").strip()
            try:
                key = bytes.fromhex(raw)
            except ValueError:
                key = secrets.token_bytes(32)
        else:
            key = secrets.token_bytes(32)
            _write_private(self.key_path, key.hex().encode("ascii"))
        self._key = key

    def issue(self, username: str) -> str:
        payload = json.dumps(
            {"u": username, "exp": int(time.time()) + self.ttl_seconds},
            separators=(",", ":"),
        ).encode("utf-8")
        encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
        signature = hmac.new(self._key, encoded.encode("ascii"), hashlib.sha256).hexdigest()
        return f"{encoded}.{signature}"

    def verify(self, token: str | None) -> str | None:
        if not token or "." not in token:
            return None
        try:
            encoded, signature = token.split(".", 1)
            expected = hmac.new(self._key, encoded.encode("ascii"), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(signature, expected):
                return None
            padding = "=" * (-len(encoded) % 4)
            data = json.loads(base64.urlsafe_b64decode(encoded + padding))
            if int(data.get("exp", 0)) < int(time.time()):
                return None
            username = str(data.get("u") or "")
            return username or None
        except Exception:
            return None