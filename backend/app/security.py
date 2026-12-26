from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, Header, HTTPException, status

from .config import DEV_AUTH_PATH, SETTINGS, ensure_dirs

TOKEN_TTL_SECONDS = 12 * 3600
_PBKDF2_ITERATIONS = 180_000


def mask_api_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 10:
        return "•" * len(key)
    prefix = key[:6] if "-" in key[:8] or "_" in key[:8] else key[:4]
    return f"{prefix}••••{key[-4:]}"


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt_bytes = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt_bytes,
        _PBKDF2_ITERATIONS,
    )
    return base64.b64encode(salt_bytes).decode("ascii"), base64.b64encode(digest).decode("ascii")


def _verify_password_hash(password: str, salt_b64: str, hash_b64: str) -> bool:
    try:
        salt_bytes = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(hash_b64.encode("ascii"))
        actual = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt_bytes,
            _PBKDF2_ITERATIONS,
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _load_auth_store() -> dict[str, Any]:
    ensure_dirs()
    if DEV_AUTH_PATH.exists():
        try:
            return json.loads(DEV_AUTH_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _save_auth_store(data: dict[str, Any]) -> None:
    DEV_AUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEV_AUTH_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _get_signing_secret() -> bytes:
    store = _load_auth_store()
    secret_hex = store.get("signing_secret")
    if not secret_hex:
        secret_hex = secrets.token_hex(32)
        store["signing_secret"] = secret_hex
        _save_auth_store(store)
    return bytes.fromhex(secret_hex)


def is_dev_configured() -> bool:
    store = _load_auth_store()
    if store.get("password_hash") and store.get("salt"):
        return True
    return bool(SETTINGS.get("dev_password"))


def get_dev_username() -> str:
    store = _load_auth_store()
    return store.get("username") or SETTINGS.get("dev_username") or "dev"


def set_dev_password(new_password: str, username: str | None = None) -> None:
    if len(new_password) < 6:
        raise ValueError("Password must be at least 6 characters long.")
    store = _load_auth_store()
    salt_b64, hash_b64 = _hash_password(new_password)
    store["username"] = (username or get_dev_username()).strip() or "dev"
    store["salt"] = salt_b64
    store["password_hash"] = hash_b64
    store.setdefault("signing_secret", secrets.token_hex(32))
    store["updated_at"] = time.time()
    _save_auth_store(store)


def verify_dev_credentials(username: str, password: str) -> bool:
    expected_user = get_dev_username()
    if not hmac.compare_digest(username.strip(), expected_user):
        return False

    store = _load_auth_store()
    if store.get("password_hash") and store.get("salt"):
        return _verify_password_hash(password, store["salt"], store["password_hash"])

    env_pw = SETTINGS.get("dev_password", "")
    if not env_pw:
        return False
    return hmac.compare_digest(password, env_pw)


def create_dev_token(username: str) -> tuple[str, float]:
    expires_at = time.time() + TOKEN_TTL_SECONDS
    payload = {"sub": username, "exp": int(expires_at), "nonce": secrets.token_hex(8)}
    raw = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).rstrip(b"=")
    sig = hmac.new(_get_signing_secret(), raw, hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig).rstrip(b"=")
    return f"{raw.decode('ascii')}.{sig_b64.decode('ascii')}", expires_at


def verify_dev_token(token: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    parts = token.split(".", 1)
    if len(parts) != 2:
        return None
    raw_s, sig_s = parts
    try:
        expected_sig = hmac.new(
            _get_signing_secret(), raw_s.encode("ascii"), hashlib.sha256
        ).digest()
        padded_sig = sig_s + "=" * (-len(sig_s) % 4)
        actual_sig = base64.urlsafe_b64decode(padded_sig.encode("ascii"))
        if not hmac.compare_digest(expected_sig, actual_sig):
            return None
        padded_raw = raw_s + "=" * (-len(raw_s) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded_raw.encode("ascii")).decode("utf-8"))
        if payload.get("exp", 0) < time.time():
            return None
        return payload
    except Exception:
        return None


async def require_dev(
    authorization: str | None = Header(default=None),
) -> dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Dev authentication required. Please log in via the Dev Console.",
        )
    token = authorization[7:].strip()
    payload = verify_dev_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired dev session token.",
        )
    return payload
