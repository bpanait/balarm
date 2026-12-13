"""Per-device credentials.

A credential is "<device_id>.<secret>". The server stores only SHA-256(secret);
the secret has 256 bits of entropy, so a slow password hash is unnecessary.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from dataclasses import dataclass

DEVICE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def make_credential(device_id: str, secret: str) -> str:
    return f"{device_id}.{secret}"


@dataclass(frozen=True)
class Device:
    id: str
    display_name: str
    fcm_fid: str | None
    fcm_token: str | None


def authenticate(conn: sqlite3.Connection, authorization: str | None) -> Device | None:
    if not authorization or not authorization.startswith("Bearer "):
        return None
    credential = authorization[len("Bearer ") :].strip()
    device_id, sep, secret = credential.partition(".")
    if not sep or not secret or not DEVICE_ID_RE.match(device_id):
        return None
    row = conn.execute(
        "SELECT id, display_name, credential_hash, fcm_fid, fcm_token, revoked_at FROM devices WHERE id = ?",
        (device_id,),
    ).fetchone()
    # Compare even when the device is unknown so timing does not reveal which IDs exist.
    expected = row["credential_hash"] if row else hash_secret("unknown-device")
    if not hmac.compare_digest(expected, hash_secret(secret)):
        return None
    if row is None or row["revoked_at"] is not None:
        return None
    return Device(row["id"], row["display_name"], row["fcm_fid"], row["fcm_token"])


def mask(value: str | None) -> str:
    """For logs: never log full push addresses or credentials."""
    if not value:
        return "-"
    return value[:6] + "…" if len(value) > 8 else "…"
