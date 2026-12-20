"""Runs the real backend for E2E tests and talks to it like a sender phone would."""

from __future__ import annotations

import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

from balarm_server import db, service
from balarm_server.cli import enrollment_link
from balarm_server.push import FcmV1Sender, PushMessage, PushResult
from balarm_server.timeutil import Clock

from . import PACKAGE


def fcm_credentials() -> str | None:
    path = os.environ.get("BALARM_FCM_CREDENTIALS")
    return path if path and Path(path).is_file() else None


class TestBackend:
    __test__ = False  # not a pytest test class

    def __init__(self, workdir: Path, port: int = 8000):
        self.workdir = workdir
        self.port = port
        self.db_path = workdir / "e2e.db"
        self.base_url = f"http://127.0.0.1:{port}"
        # The emulator reaches the host's loopback interface at 10.0.2.2; connect_device()
        # checks that and falls back to adb reverse.
        self.device_url = f"http://10.0.2.2:{port}"
        self.route = "not checked"
        self.fcm = fcm_credentials()
        self.proc: subprocess.Popen | None = None
        self.creds: dict[str, str] = {}
        self.clock = Clock()
        self.http = httpx.Client(base_url=self.base_url, timeout=30)
        self._push: FcmV1Sender | None = None

    def start(self) -> "TestBackend":
        env = {
            **os.environ,
            "BALARM_DB_PATH": str(self.db_path),
            "BALARM_PUSH": "fcm" if self.fcm else "log",
            "BALARM_ANDROID_PACKAGE": PACKAGE,
            # Short test alarms are allowed; production keeps the default minimum.
            "BALARM_MIN_DURATION_SECONDS": "5",
            "BALARM_RATE_LIMIT_PER_MINUTE": "20",
        }
        log = open(self.workdir / "backend.log", "ab")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "--factory", "balarm_server.app:app_from_env",
             "--host", "127.0.0.1", "--port", str(self.port)],
            env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                if self.http.get("/health").status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if self.proc.poll() is not None:
                raise RuntimeError("backend exited during startup; see backend.log")
            time.sleep(0.3)
        else:
            raise RuntimeError("backend did not become healthy")
        self.conn = db.connect(str(self.db_path))
        return self

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            self.proc.wait(timeout=10)

    def connect_device(self, adb) -> str:
        """Choose how the phone reaches this backend; returns the route and records it in
        network.txt. The emulator's alias for the host (10.0.2.2) is preferred: that traffic
        leaves the phone on its ordinary network, so Doze and background limits apply to it as
        on a real phone. If the phone cannot reach it, adb reverse carries the traffic to the
        phone's own 127.0.0.1 instead."""
        lines = []

        def probe(host: str) -> bool:
            reply = adb.http_probe(host, self.port).strip().splitlines()
            first = reply[0] if reply else "(no reply)"
            lines.append(f"probe {host}:{self.port}/health -> {' | '.join(reply[:3] + reply[3:][-1:]) or first}")
            return first.startswith("HTTP/") and " 200 " in first

        if probe("10.0.2.2"):
            self.device_url, self.route = f"http://10.0.2.2:{self.port}", "10.0.2.2 (emulator host alias)"
        else:
            adb.reverse(self.port)
            reached = probe("127.0.0.1")
            self.device_url = f"http://127.0.0.1:{self.port}"
            self.route = "adb reverse to 127.0.0.1" + ("" if reached else " (unverified: the probe got no reply)")
        text = "\n".join([f"route: {self.route}", *lines, "", adb.network_summary().strip(), ""])
        (self.workdir / "network.txt").write_text(text)
        print(text)
        return self.route

    # ---------------------------------------------------------------- provisioning

    def create_device(self, device_id: str) -> str:
        self.creds[device_id] = service.create_device(self.conn, self.clock, device_id, device_id)
        return self.creds[device_id]

    def pair(self, a: str, b: str) -> None:
        service.pair(self.conn, self.clock, a, b)

    def link_for(self, device_id: str, peers: list[str]) -> str:
        return enrollment_link(self.device_url, self.creds[device_id], peers)

    def registration(self, device_id: str) -> dict:
        row = self.conn.execute("SELECT fcm_fid, fcm_token, registered_at, os_version FROM devices WHERE id = ?", (device_id,)).fetchone()
        return dict(row)

    def wait_for_registration(self, device_id: str, timeout: float) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            reg = self.registration(device_id)
            if reg["fcm_fid"] or reg["fcm_token"]:
                return reg
            time.sleep(1)
        raise TimeoutError(f"{device_id} did not register an FCM address within {timeout:.0f}s")

    # ---------------------------------------------------------------- acting as the sender

    def _h(self, device_id: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.creds[device_id]}"}

    def trigger_alarm(self, sender: str, recipient: str, duration: int | None = None) -> dict:
        body = {"recipient_id": recipient, "idempotency_key": "e2e-" + uuid.uuid4().hex}
        if duration is not None:
            body["duration_seconds"] = duration
        r = self.http.post("/alarms", json=body, headers=self._h(sender))
        r.raise_for_status()
        return r.json()

    def alarm(self, alarm_id: str, as_device: str) -> dict:
        r = self.http.get(f"/alarms/{alarm_id}", headers=self._h(as_device))
        r.raise_for_status()
        return r.json()

    def wait_for_event(self, alarm_id: str, event_type: str, as_device: str, timeout: float) -> tuple[dict, float]:
        """Returns (event, host epoch time at which the harness first saw it)."""
        deadline = time.time() + timeout
        while True:
            view = self.alarm(alarm_id, as_device)
            for e in view["events"]:
                if e["type"] == event_type:
                    return e, time.time()
            if time.time() >= deadline:
                seen = [e["type"] for e in view["events"]]
                raise AssertionError(f"no {event_type!r} event within {timeout:.0f}s; status={view['status']} events={seen}")
            time.sleep(0.25)

    # ---------------------------------------------------------------- crafted pushes (expiry / duplicate tests)

    def raw_push(self, recipient: str, data: dict[str, str], ttl: int = 30) -> PushResult:
        if not self.fcm:
            raise RuntimeError("FCM is not configured")
        if self._push is None:
            self._push = FcmV1Sender(os.environ.get("BALARM_FCM_PROJECT_ID") or None, self.fcm, PACKAGE)
        reg = self.registration(recipient)
        kind, address = ("fid", reg["fcm_fid"]) if reg["fcm_fid"] else ("token", reg["fcm_token"])
        return self._push.send(PushMessage(kind, address, data, ttl))
