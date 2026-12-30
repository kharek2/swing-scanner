import importlib.util
from pathlib import Path

import pytest
import requests

SPEC = importlib.util.spec_from_file_location("dhan_auth", Path(__file__).parents[1] / "dhan_auth.py")
auth = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(auth)

# RFC 6238 SHA-1 test secret: ASCII "12345678901234567890"
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


class DummyResponse:
    def __init__(self, status_code, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text if text else ("" if payload is None else str(payload))

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class DummySession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def post(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        if self.error:
            raise self.error
        return self.response


def _clear_dhan_env(monkeypatch):
    for name in ("DHAN_ACCESS_TOKEN", "DHAN_CLIENT_ID", "DHAN_PIN", "DHAN_TOTP_SECRET", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)


def test_totp_matches_rfc6238_sha1_vector():
    assert auth.totp_code(RFC_SECRET, for_time=59) == "287082"


def test_totp_secret_rejects_six_digit_code():
    with pytest.raises(RuntimeError, match="DHAN_TOTP_SECRET looks like a 6-digit"):
        auth.decode_totp_secret("123456")


def test_validate_credentials_accepts_static_token(monkeypatch):
    _clear_dhan_env(monkeypatch)
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "static-token")
    auth.validate_credentials()


def test_validate_credentials_names_missing_automated_secrets(monkeypatch):
    _clear_dhan_env(monkeypatch)
    monkeypatch.setenv("DHAN_PIN", "1234")
    with pytest.raises(RuntimeError, match="DHAN_CLIENT_ID, DHAN_TOTP_SECRET"):
        auth.validate_credentials()


def test_validate_credentials_requires_some_auth(monkeypatch):
    _clear_dhan_env(monkeypatch)
    with pytest.raises(RuntimeError, match="DHAN_CLIENT_ID, DHAN_PIN and DHAN_TOTP_SECRET"):
        auth.validate_credentials()


def test_resolve_access_token_falls_back_to_static_token(monkeypatch):
    _clear_dhan_env(monkeypatch)
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "static-token")
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000000001")
    token, client_id = auth.resolve_access_token()
    assert token == "static-token"
    assert client_id == "1000000001"


def test_resolve_access_token_prefers_generated_token(monkeypatch):
    _clear_dhan_env(monkeypatch)
    monkeypatch.setenv("DHAN_ACCESS_TOKEN", "static-token")
    monkeypatch.setenv("DHAN_CLIENT_ID", "1000000001")
    monkeypatch.setenv("DHAN_PIN", "1234")
    monkeypatch.setenv("DHAN_TOTP_SECRET", RFC_SECRET)
    session = DummySession(DummyResponse(200, {"accessToken": "fresh-token", "expiryTime": "2026-12-31T09:00:00.000"}))
    token, client_id = auth.resolve_access_token(session=session)
    assert token == "fresh-token"
    assert client_id == "1000000001"
    assert session.calls[0]["url"] == auth.AUTH_URL
    assert session.calls[0]["params"]["dhanClientId"] == "1000000001"
    assert session.calls[0]["params"]["pin"] == "1234"
    assert session.calls[0]["params"]["totp"].isdigit()
    assert len(session.calls[0]["params"]["totp"]) == 6


def test_generate_access_token_masks_and_hides_secrets_on_failure(monkeypatch, capsys):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    session = DummySession(DummyResponse(401, {"errorMessage": "Invalid TOTP"}))
    with pytest.raises(RuntimeError, match="DHAN_TOTP_SECRET") as exc:
        auth.generate_access_token("1000000001", "9876", RFC_SECRET, session=session, now=59)
    message = str(exc.value)
    assert "9876" not in message
    assert RFC_SECRET not in message
    assert "fresh-token" not in message
    captured = capsys.readouterr().out
    assert "::add-mask::9876" in captured
    assert f"::add-mask::{RFC_SECRET}" in captured
    assert "::add-mask::287082" in captured


def test_generate_access_token_network_error_does_not_include_pin():
    session = DummySession(error=requests.ConnectionError("https://auth.dhan.co/app/generateAccessToken?pin=9876&totp=287082"))
    with pytest.raises(RuntimeError, match="auth.dhan.co") as exc:
        auth.generate_access_token("1000000001", "9876", RFC_SECRET, session=session, now=59)
    assert "9876" not in str(exc.value)
    assert "287082" not in str(exc.value)


def test_generate_access_token_rate_limit_message():
    session = DummySession(DummyResponse(400, {"message": "Token can be generated once every 2 minutes."}))
    with pytest.raises(RuntimeError, match="once every 2 minutes"):
        auth.generate_access_token("1000000001", "1234", RFC_SECRET, session=session, now=59)
