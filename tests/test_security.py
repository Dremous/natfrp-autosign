from pathlib import Path

from app.security import SecretBox, SessionSigner


def test_secret_box_roundtrip(tmp_path: Path) -> None:
    box = SecretBox(tmp_path / "secret.key")
    token = box.encrypt("p@ss-密码")
    assert token
    assert token != "p@ss-密码"
    assert box.decrypt(token) == "p@ss-密码"
    assert box.decrypt("not-a-valid-token") == ""
    assert box.decrypt("") == ""
    assert box.decrypt(None) == ""

    box2 = SecretBox(tmp_path / "secret.key")
    assert box2.decrypt(token) == "p@ss-密码"


def test_secret_box_empty_values(tmp_path: Path) -> None:
    box = SecretBox(tmp_path / "secret.key")
    assert box.encrypt("") == ""
    assert box.encrypt(None) == ""


def test_session_signer_roundtrip(tmp_path: Path) -> None:
    signer = SessionSigner(tmp_path / "session.key")
    token = signer.issue("admin")
    assert signer.verify(token) == "admin"
    assert signer.verify(token + "x") is None
    assert signer.verify("garbage") is None
    assert signer.verify(None) is None
    assert SessionSigner(tmp_path / "session.key").verify(token) == "admin"


def test_session_signer_expired(tmp_path: Path) -> None:
    signer = SessionSigner(tmp_path / "session.key", ttl_seconds=-10)
    token = signer.issue("admin")
    assert signer.verify(token) is None