"""Runs the real backend for E2E tests and talks to it like a sender phone would."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

from balarm_server import db, service
from balarm_server.cli import enrollment_link, invitation_links
from balarm_server.push import FcmV1Sender, PushMessage, PushResult
from balarm_server.timeutil import Clock

from . import PACKAGE
from .server import VIRTUAL_PREFIX

E2E_DIR = Path(__file__).resolve().parent.parent


def fcm_credentials() -> str | None:
    path = os.environ.get("BALARM_FCM_CREDENTIALS")
    return path if path and Path(path).is_file() else None


class TestBackend:
    __test__ = False  # not a pytest test class

    def __init__(self, workdir: Path, port: int = 8000):
        self.workdir = workdir
        self.port = port
        self.db_path = workdir / "e2e.db"
        self.virtual_pushes = workdir / "virtual-pushes.jsonl"
        self.base_url = f"http://127.0.0.1:{port}"
        self.device_url = f"http://127.0.0.1:{port}"  # on the phone, once connect_device() ran
        self.route = "not connected"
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
            "BALARM_E2E_VIRTUAL_PUSHES": str(self.virtual_pushes),
            "PYTHONPATH": os.pathsep.join(filter(None, [str(E2E_DIR), os.environ.get("PYTHONPATH")])),
        }
        log = open(self.workdir / "backend.log", "ab")
        self.proc = subprocess.Popen(
            # The real app, plus phones the harness plays (harness/server.py).
            [sys.executable, "-m", "uvicorn", "--factory", "harness.server:app",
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
        """Connect the phone to this backend over adb reverse (the phone's 127.0.0.1:port is
        forwarded to this machine's) and record the route and the phone's network in network.txt.

        The emulator's alias for the host, 10.0.2.2, would be more realistic: that traffic leaves
        the phone on its ordinary network, so Doze limits apply to it. On GitHub's runners the
        app's connections to it timed out, so adb reverse is used instead. Its cost: the phone's
        status reports to the test backend travel over loopback, which Doze does not restrict.
        Delivery itself (FCM) and the ringing are unaffected."""
        adb.reverse(self.port)
        self.device_url = f"http://127.0.0.1:{self.port}"
        self.route = "adb reverse (the phone's 127.0.0.1 forwarded to the test machine)"
        text = "\n".join([f"route: {self.route}", "", adb.network_summary().strip(), ""])
        (self.workdir / "network.txt").write_text(text)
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

    # ---------------------------------------------------------------- pairing (acting as other phones)

    def api(self, method: str, path: str, as_device: str | None = None, **kwargs) -> httpx.Response:
        headers = self._h(as_device) if as_device else {}
        return self.http.request(method, path, headers=headers, **kwargs)

    def setup_invitation(self) -> str:
        """Like `balarm-admin invite`: a link that sets up a phone without pairing it."""
        inv = service.create_invitation(self.conn, self.clock, None, 3600)
        return self.invite_link(inv["code"])

    def invite(self, inviter: str) -> dict:
        r = self.api("POST", "/invitations", as_device=inviter)
        r.raise_for_status()
        return r.json()

    def invite_link(self, code: str) -> str:
        return invitation_links(self.device_url, code)[0]

    def enroll_virtual(self, code: str, name: str) -> str:
        """Another phone sets itself up with an invitation code (no app; just the API)."""
        r = self.api("POST", "/devices/enroll", json={"code": code, "display_name": name})
        r.raise_for_status()
        body = r.json()
        self.creds[body["device_id"]] = body["credential"]
        return body["device_id"]

    def peers(self, device_id: str) -> list[dict]:
        r = self.api("GET", "/devices/me", as_device=device_id)
        r.raise_for_status()
        return r.json()["peers"]

    def device_named(self, name: str) -> str:
        row = self.conn.execute(
            "SELECT id FROM devices WHERE display_name = ? ORDER BY created_at DESC LIMIT 1", (name,)
        ).fetchone()
        if row is None:
            raise AssertionError(f"no device named {name!r} on the server")
        return row["id"]

    def create_virtual_phone(self, device_id: str) -> str:
        """A phone only the harness plays: it can be rung (pushes land in virtual-pushes.jsonl)
        and reports events through the API like the app would."""
        self.create_device(device_id)
        service.update_registration(self.conn, self.clock, device_id, None, VIRTUAL_PREFIX + device_id, "e2e", "e2e", "virtual")
        return self.creds[device_id]

    def virtual_pushes_to(self, device_id: str) -> list[dict]:
        if not self.virtual_pushes.exists():
            return []
        out = []
        for line in self.virtual_pushes.read_text().splitlines():
            msg = json.loads(line)
            if msg["address"] == VIRTUAL_PREFIX + device_id:
                out.append(msg)
        return out

    def alarms_from(self, sender: str) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM alarms WHERE sender_id = ? ORDER BY created_at", (sender,)).fetchall()
        return [dict(r) for r in rows]

    def report(self, as_device: str, alarm_id: str, event_type: str, error_code: str | None = None) -> dict:
        """Report an event as the (virtual) receiving phone would."""
        body = {"event_id": str(uuid.uuid4()), "type": event_type, "device_time": self.clock.now().isoformat()}
        if error_code:
            body["error_code"] = error_code
        r = self.api("POST", f"/alarms/{alarm_id}/events", as_device=as_device, json=body)
        r.raise_for_status()
        return r.json()

    def ring(self, sender: str, recipient: str, duration: int | None = None) -> httpx.Response:
        body = {"recipient_id": recipient, "idempotency_key": "e2e-" + uuid.uuid4().hex}
        if duration is not None:
            body["duration_seconds"] = duration
        return self.api("POST", "/alarms", as_device=sender, json=body)

    # ---------------------------------------------------------------- crafted pushes (expiry / duplicate tests)

    def raw_push(self, recipient: str, data: dict[str, str], ttl: int = 30) -> PushResult:
        if not self.fcm:
            raise RuntimeError("FCM is not configured")
        if self._push is None:
            self._push = FcmV1Sender(os.environ.get("BALARM_FCM_PROJECT_ID") or None, self.fcm, PACKAGE)
        reg = self.registration(recipient)
        kind, address = ("fid", reg["fcm_fid"]) if reg["fcm_fid"] else ("token", reg["fcm_token"])
        return self._push.send(PushMessage(kind, address, data, ttl))
