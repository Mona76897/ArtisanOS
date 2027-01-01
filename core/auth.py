"""Passwords, sign-in tokens and the rules for accounts. Standard library only.

Passwords are hashed with scrypt and a random salt. The sign-in token is a small signed
value kept in a cookie, so nothing about a session has to be stored on the server.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path

SESSION_DAYS = 30
MIN_PASSWORD = 8
MAX_PASSWORD = 200  # stops someone sending a huge "password" to waste server time
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}
_EMAIL = re.compile(r"[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}")


class AuthError(ValueError):
    """A message that is safe to show to the person signing up or in."""


def clean_email(raw: str) -> str:
    email = raw.strip().lower()
    if len(email) > 254 or not _EMAIL.fullmatch(email):
        raise AuthError("Enter a valid email address")
    return email


def check_password_rules(password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise AuthError(f"Use at least {MIN_PASSWORD} characters for the password")
    if len(password) > MAX_PASSWORD:
        raise AuthError("That password is too long")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$")
        if scheme != "scrypt" or len(password) > MAX_PASSWORD:
            return False
        actual = hashlib.scrypt(password.encode(), salt=_unb64(salt), **_SCRYPT)
        return hmac.compare_digest(actual, _unb64(digest))
    except ValueError:
        return False


# Checked when the email is unknown, so "no such account" takes as long as "wrong password".
DUMMY_HASH = hash_password(secrets.token_hex(8))


def make_token(user_id: int, secret: bytes, now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + SESSION_DAYS * 86400)
    body = _b64(json.dumps({"u": user_id, "exp": expires}).encode())
    return f"{body}.{_b64(hmac.new(secret, body.encode(), hashlib.sha256).digest())}"


def read_token(token: str, secret: bytes, now: float | None = None) -> int | None:
    """The user id if the token is genuine and not expired, otherwise None."""
    try:
        body, signature = token.split(".")
        good = hmac.new(secret, body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(good, _unb64(signature)):
            return None
        claims = json.loads(_unb64(body))
        if claims["exp"] < (now if now is not None else time.time()):
            return None
        return int(claims["u"])
    except (ValueError, KeyError, TypeError):
        return None


def load_secret(env_value: str | None, db_path: str) -> bytes:
    """SESSION_SECRET if set. Otherwise a random one kept next to the database, so signed-in
    people stay signed in after a restart without anyone having to configure anything."""
    if env_value:
        return env_value.encode()
    path = Path(f"{db_path}.secret")
    if path.exists():
        return path.read_bytes()
    secret = secrets.token_bytes(32)
    path.write_bytes(secret)
    path.chmod(0o600)
    return secret


# Letters and digits that cannot be mistaken for each other when written down.
_KEY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def new_recovery_key() -> str:
    """A key like K7QM-2XPD-9TRW-H4CN (16 characters, about 79 bits). Shown once, kept hashed."""
    chars = "".join(secrets.choice(_KEY_ALPHABET) for _ in range(16))
    return "-".join(chars[i : i + 4] for i in range(0, 16, 4))


def normalize_recovery_key(raw: str) -> str:
    """Accept it typed with spaces, dashes or lower case."""
    return re.sub(r"[\s-]", "", raw).upper()
