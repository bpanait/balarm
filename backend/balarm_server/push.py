"""Push adapters: FCM HTTP v1, a logging adapter for local development, and a fake for tests."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from typing import Protocol

import httpx

from .auth import mask

log = logging.getLogger("balarm.push")

FCM_SCOPE = "https://www.googleapis.com/auth/firebase.messaging"
TRANSIENT_HTTP = {429, 500, 502, 503, 504}


@dataclass(frozen=True)
class PushMessage:
    # "fid" (Firebase Installation ID, preferred) or "token" (legacy registration token).
    address_kind: str
    address: str
    data: dict[str, str]
    ttl_seconds: int
    # "high" for alarms (lets the app start its foreground service from the background);
    # "normal" for housekeeping such as pairing changes.
    priority: str = "high"


@dataclass(frozen=True)
class PushResult:
    ok: bool
    message_name: str | None = None
    error_code: str | None = None
    transient: bool = False
    retry_after_seconds: float | None = None


class PushSender(Protocol):
    def send(self, message: PushMessage) -> PushResult: ...


def build_fcm_body(message: PushMessage, android_package: str) -> dict:
    if message.address_kind not in ("fid", "token"):
        raise ValueError(f"unknown address kind {message.address_kind!r}")
    if not all(isinstance(v, str) for v in message.data.values()):
        raise ValueError("FCM data values must all be strings")
    if message.priority not in ("high", "normal"):
        raise ValueError(f"unknown priority {message.priority!r}")
    return {
        "message": {
            message.address_kind: message.address,
            "data": message.data,
            "android": {
                "priority": message.priority.upper(),
                "ttl": f"{max(0, int(message.ttl_seconds))}s",
                "restrictedPackageName": android_package,
            },
        }
    }


def classify_fcm_error(status_code: int, payload: dict | None, retry_after: str | None) -> PushResult:
    code = None
    if payload:
        err = payload.get("error") or {}
        for detail in err.get("details") or []:
            if isinstance(detail, dict) and detail.get("errorCode"):
                code = detail["errorCode"]
                break
        code = code or err.get("status")
    code = code or f"HTTP_{status_code}"
    transient = status_code in TRANSIENT_HTTP or code in {"UNAVAILABLE", "INTERNAL", "QUOTA_EXCEEDED"}
    retry = None
    if retry_after:
        try:
            retry = float(retry_after)
        except ValueError:
            retry = None
    return PushResult(ok=False, error_code=code, transient=transient, retry_after_seconds=retry)


class FcmV1Sender:
    def __init__(
        self,
        project_id: str | None,
        credentials_file: str | None,
        android_package: str,
        timeout_seconds: float = 10.0,
        http: httpx.Client | None = None,
    ):
        import google.auth
        from google.oauth2 import service_account

        if credentials_file:
            creds = service_account.Credentials.from_service_account_file(credentials_file, scopes=[FCM_SCOPE])
            project_id = project_id or creds.project_id
        else:
            creds, adc_project = google.auth.default(scopes=[FCM_SCOPE])
            project_id = project_id or adc_project
        if not project_id:
            raise ValueError("FCM project ID unknown: set BALARM_FCM_PROJECT_ID")
        self._creds = creds
        self._lock = threading.Lock()
        self.project_id = project_id
        self.android_package = android_package
        self.url = f"https://fcm.googleapis.com/v1/projects/{project_id}/messages:send"
        self._http = http or httpx.Client(timeout=timeout_seconds)

    def _access_token(self) -> str:
        import google.auth.transport.requests

        with self._lock:
            if not self._creds.valid:
                self._creds.refresh(google.auth.transport.requests.Request())
            return self._creds.token

    def send(self, message: PushMessage) -> PushResult:
        body = build_fcm_body(message, self.android_package)
        try:
            token = self._access_token()
        except Exception as exc:  # credential problems are not retryable within a request
            log.error("FCM credential refresh failed: %s", type(exc).__name__)
            return PushResult(ok=False, error_code="credentials_error")
        try:
            resp = self._http.post(self.url, json=body, headers={"Authorization": f"Bearer {token}"})
        except httpx.TimeoutException:
            # Ambiguous: FCM may have accepted it. Retrying reuses the alarm ID; the phone deduplicates.
            return PushResult(ok=False, error_code="timeout", transient=True)
        except httpx.HTTPError as exc:
            return PushResult(ok=False, error_code=f"network_{type(exc).__name__}", transient=True)
        if resp.status_code == 200:
            name = resp.json().get("name")
            log.info("FCM accepted message %s for %s %s", name, message.address_kind, mask(message.address))
            return PushResult(ok=True, message_name=name)
        try:
            payload = resp.json()
        except ValueError:
            payload = None
        result = classify_fcm_error(resp.status_code, payload, resp.headers.get("Retry-After"))
        log.warning("FCM rejected message: %s (HTTP %s)", result.error_code, resp.status_code)
        return result


class LogPushSender:
    """Accepts every message and logs it. For local development without Firebase."""

    def send(self, message: PushMessage) -> PushResult:
        log.info("[log push] would send to %s %s: %s", message.address_kind, mask(message.address), message.data)
        return PushResult(ok=True, message_name="log/" + message.data.get("alarm_id", message.data.get("type", "?")))


@dataclass
class FakePushSender:
    """Test double. Queue PushResults in `results`; when empty, sends succeed."""

    results: list[PushResult] = field(default_factory=list)
    sent: list[PushMessage] = field(default_factory=list)

    def send(self, message: PushMessage) -> PushResult:
        self.sent.append(message)
        if self.results:
            return self.results.pop(0)
        return PushResult(ok=True, message_name=f"projects/test/messages/{len(self.sent)}")


def sender_from_settings(settings) -> PushSender:
    if settings.push_backend == "fcm":
        return FcmV1Sender(
            settings.fcm_project_id,
            settings.fcm_credentials_file,
            settings.android_package,
            settings.fcm_timeout_seconds,
        )
    if settings.push_backend == "log":
        return LogPushSender()
    if settings.push_backend == "fake":
        return FakePushSender()
    raise ValueError(f"unknown BALARM_PUSH {settings.push_backend!r}")
