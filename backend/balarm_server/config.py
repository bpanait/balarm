"""Settings, read from environment variables (BALARM_*)."""

from __future__ import annotations

import os
from dataclasses import dataclass


def _int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    return int(raw) if raw not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    db_path: str = "balarm.db"
    # "fcm" sends through FCM HTTP v1; "log" accepts and logs (local dev); "fake" is for tests.
    push_backend: str = "log"
    fcm_project_id: str | None = None
    # Service-account JSON path; if unset, Application Default Credentials are used.
    fcm_credentials_file: str | None = None
    android_package: str = "io.github.bpanait.balarm"
    # How long a request stays valid. FCM TTL never exceeds the remaining validity.
    request_ttl_seconds: int = 30
    # When the sender doesn't say: as long as allowed. The phone being rung applies its own,
    # usually shorter, limit (1 minute unless changed in its Settings) and reports what it used.
    default_duration_seconds: int = 120
    min_duration_seconds: int = 5
    max_duration_seconds: int = 120
    rate_limit_per_minute: int = 3
    fcm_timeout_seconds: float = 10.0
    fcm_max_attempts: int = 3
    retention_days: int = 30
    # How long a phone's pairing invitation (link / QR code) can be used.
    invite_ttl_seconds: int = 600

    @classmethod
    def from_env(cls) -> "Settings":
        d = cls()
        return cls(
            db_path=os.environ.get("BALARM_DB_PATH", d.db_path),
            push_backend=os.environ.get("BALARM_PUSH", d.push_backend),
            fcm_project_id=os.environ.get("BALARM_FCM_PROJECT_ID") or None,
            fcm_credentials_file=os.environ.get("BALARM_FCM_CREDENTIALS")
            or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
            or None,
            android_package=os.environ.get("BALARM_ANDROID_PACKAGE", d.android_package),
            request_ttl_seconds=_int("BALARM_REQUEST_TTL_SECONDS", d.request_ttl_seconds),
            default_duration_seconds=_int("BALARM_DEFAULT_DURATION_SECONDS", d.default_duration_seconds),
            min_duration_seconds=_int("BALARM_MIN_DURATION_SECONDS", d.min_duration_seconds),
            max_duration_seconds=_int("BALARM_MAX_DURATION_SECONDS", d.max_duration_seconds),
            rate_limit_per_minute=_int("BALARM_RATE_LIMIT_PER_MINUTE", d.rate_limit_per_minute),
            fcm_max_attempts=_int("BALARM_FCM_MAX_ATTEMPTS", d.fcm_max_attempts),
            retention_days=_int("BALARM_RETENTION_DAYS", d.retention_days),
            invite_ttl_seconds=_int("BALARM_INVITE_TTL_SECONDS", d.invite_ttl_seconds),
        )
