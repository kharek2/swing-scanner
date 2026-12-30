"""DhanHQ access-token helpers for unattended scanner runs.

Official unattended method: POST https://auth.dhan.co/app/generateAccessToken
with dhanClientId, pin, and a current TOTP code. The API key/secret flow needs
an interactive browser login, so it cannot run in GitHub Actions.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import os
import re
import struct
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

AUTH_URL = "https://auth.dhan.co/app/generateAccessToken"
TOTP_PERIOD = 30
TOTP_DIGITS = 6
AUTO_SECRET_NAMES = ("DHAN_CLIENT_ID", "DHAN_PIN", "DHAN_TOTP_SECRET")


def mask_for_actions(*values: str) -> None:
    if os.getenv("GITHUB_ACTIONS") != "true":
        return
    for value in values:
        if value:
            print(f"::add-mask::{value}", flush=True)


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def automated_setup_started() -> bool:
    return bool(_env("DHAN_PIN") or _env("DHAN_TOTP_SECRET"))


def missing_automated_secrets() -> list[str]:
    return [name for name in AUTO_SECRET_NAMES if not _env(name)]


def validate_credentials() -> None:
    """Check that CI has either a full TOTP setup or a static access token.

    Does not call Dhan. Token generation is limited to once every 2 minutes,
    so the scan itself must be the only caller of generateAccessToken.
    """
    if automated_setup_started() or all(_env(name) for name in AUTO_SECRET_NAMES):
        missing = missing_automated_secrets()
        if missing:
            raise RuntimeError(
                "Automated Dhan token generation is incomplete. Missing GitHub Actions secret"
                + ("s: " if len(missing) > 1 else ": ")
                + ", ".join(missing)
                + "."
            )
        decode_totp_secret(_env("DHAN_TOTP_SECRET"))
        return
    if _env("DHAN_ACCESS_TOKEN"):
        return
    raise RuntimeError(
        "No Dhan credentials found. Add GitHub Actions secrets DHAN_CLIENT_ID, "
        "DHAN_PIN and DHAN_TOTP_SECRET for unattended token generation, or add "
        "DHAN_ACCESS_TOKEN as a static fallback."
    )


def decode_totp_secret(secret: str) -> bytes:
    raw = secret.strip().replace(" ", "")
    if not raw:
        raise RuntimeError("DHAN_TOTP_SECRET is missing.")
    if raw.lower().startswith("otpauth://"):
        parsed = urlparse(raw)
        values = parse_qs(parsed.query).get("secret", [])
        raw = values[0].strip() if values else ""
        if not raw:
            raise RuntimeError(
                "DHAN_TOTP_SECRET is an otpauth URI without a secret parameter. "
                "Store the base32 setup code shown when TOTP was enabled."
            )
    if re.fullmatch(r"\d{6}", raw):
        raise RuntimeError(
            "DHAN_TOTP_SECRET looks like a 6-digit authenticator code. "
            "Store the base32 setup code shown when TOTP was enabled, not the current 6-digit code."
        )
    padded = raw.upper() + ("=" * ((8 - len(raw) % 8) % 8))
    try:
        decoded = base64.b32decode(padded, casefold=True)
    except Exception as exc:
        raise RuntimeError(
            "DHAN_TOTP_SECRET is not a valid base32 TOTP setup code."
        ) from exc
    if not decoded:
        raise RuntimeError("DHAN_TOTP_SECRET is not a valid base32 TOTP setup code.")
    return decoded


def totp_code(secret: str, for_time: float | None = None) -> str:
    key = decode_totp_secret(secret)
    counter = int((time.time() if for_time is None else for_time) // TOTP_PERIOD)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(number % (10**TOTP_DIGITS)).zfill(TOTP_DIGITS)


def _safe_error_text(payload: Any) -> str:
    if isinstance(payload, dict):
        parts = [
            str(payload.get(key))
            for key in ("errorMessage", "errorCode", "message", "remarks", "status")
            if payload.get(key)
        ]
        if parts:
            return "; ".join(parts)
        return "Dhan returned an error response without an access token."
    text = str(payload).strip()
    return text[:300] if text else "empty response"


def generate_access_token(
    client_id: str,
    pin: str,
    totp_secret: str,
    *,
    session: requests.Session | None = None,
    now: float | None = None,
) -> str:
    timestamp = time.time() if now is None else now
    remaining = TOTP_PERIOD - (int(timestamp) % TOTP_PERIOD)
    if now is None and remaining <= 2:
        time.sleep(remaining + 0.2)
        timestamp = time.time()
    code = totp_code(totp_secret, timestamp)
    mask_for_actions(pin, totp_secret, code)
    http = session or requests.Session()
    try:
        response = http.post(
            AUTH_URL,
            params={"dhanClientId": client_id, "pin": pin, "totp": code},
            headers={"Accept": "application/json"},
            timeout=30,
        )
    except requests.RequestException:
        raise RuntimeError(
            "Dhan token generation request failed. Check network access to auth.dhan.co."
        ) from None
    try:
        body = response.json()
    except ValueError:
        body = {"message": (response.text or "")[:300]}
    if response.status_code != 200 or not isinstance(body, dict) or not str(body.get("accessToken") or "").strip():
        detail = _safe_error_text(body)
        lowered = detail.lower()
        if "once every 2 minutes" in lowered:
            raise RuntimeError(
                "Dhan rejected token generation: a token can be generated once every 2 minutes. "
                "Wait and re-run the workflow."
            )
        if "totp" in lowered:
            raise RuntimeError(
                "Dhan rejected DHAN_TOTP_SECRET or the generated TOTP code. "
                "Confirm TOTP is enabled and that DHAN_TOTP_SECRET is the base32 setup code. "
                f"Dhan response: {detail}"
            )
        if "pin" in lowered:
            raise RuntimeError(
                f"Dhan rejected DHAN_PIN. Confirm the account PIN is correct. Dhan response: {detail}"
            )
        if "client" in lowered:
            raise RuntimeError(
                f"Dhan rejected DHAN_CLIENT_ID. Confirm the client ID is correct. Dhan response: {detail}"
            )
        raise RuntimeError(
            "Dhan token generation failed using DHAN_CLIENT_ID, DHAN_PIN and DHAN_TOTP_SECRET. "
            f"HTTP {response.status_code}: {detail}"
        )
    token = str(body["accessToken"]).strip()
    mask_for_actions(token)
    expiry = str(body.get("expiryTime") or "").strip()
    if expiry:
        logging.info("Generated a Dhan access token valid until %s", expiry)
    else:
        logging.info("Generated a Dhan access token for this run")
    return token


def resolve_access_token(*, session: requests.Session | None = None) -> tuple[str, str]:
    """Return (access_token, client_id). Prefer a freshly generated TOTP token."""
    client_id = _env("DHAN_CLIENT_ID")
    pin = _env("DHAN_PIN")
    totp_secret = _env("DHAN_TOTP_SECRET")
    static_token = _env("DHAN_ACCESS_TOKEN")
    mask_for_actions(pin, totp_secret, static_token)

    if automated_setup_started() or (client_id and pin and totp_secret):
        missing = missing_automated_secrets()
        if missing:
            raise RuntimeError(
                "Automated Dhan token generation is incomplete. Missing GitHub Actions secret"
                + ("s: " if len(missing) > 1 else ": ")
                + ", ".join(missing)
                + "."
            )
        token = generate_access_token(client_id, pin, totp_secret, session=session)
        return token, client_id

    if static_token:
        logging.info("Using static DHAN_ACCESS_TOKEN; automated TOTP credentials are not set")
        return static_token, client_id

    raise RuntimeError(
        "No Dhan credentials found. Add GitHub Actions secrets DHAN_CLIENT_ID, "
        "DHAN_PIN and DHAN_TOTP_SECRET for unattended token generation, or add "
        "DHAN_ACCESS_TOKEN as a static fallback."
    )


if __name__ == "__main__":
    try:
        validate_credentials()
    except Exception as exc:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
        logging.error("%s", exc)
        raise SystemExit(1)
