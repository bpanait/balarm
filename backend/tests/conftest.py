from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from balarm_server import db, service
from balarm_server.app import create_app
from balarm_server.config import Settings
from balarm_server.push import FakePushSender
from balarm_server.timeutil import FakeClock


class Env:
    def __init__(self, tmp_path):
        self.settings = Settings(db_path=str(tmp_path / "test.db"), push_backend="fake")
        self.clock = FakeClock()
        self.push = FakePushSender()
        self.app = create_app(self.settings, push=self.push, clock=self.clock)
        self.client = TestClient(self.app)
        self.conn = db.connect(self.settings.db_path)
        self.creds: dict[str, str] = {}

    def device(self, device_id: str, register: bool = True) -> str:
        cred = service.create_device(self.conn, self.clock, device_id, device_id.title())
        self.creds[device_id] = cred
        if register:
            r = self.client.put(
                "/devices/me/registration", json={"fid": f"fid-{device_id}-0123456789"}, headers=self.h(device_id)
            )
            assert r.status_code == 200, r.text
        return cred

    def pair(self, a: str, b: str) -> None:
        service.pair(self.conn, self.clock, a, b)

    def h(self, device_id: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.creds[device_id]}"}

    def ring(self, sender: str, recipient: str, key: str = "key-00000001", **extra):
        return self.client.post(
            "/alarms", json={"recipient_id": recipient, "idempotency_key": key, **extra}, headers=self.h(sender)
        )

    def event(self, device: str, alarm_id: str, etype: str, event_id: str | None = None, **extra):
        return self.client.post(
            f"/alarms/{alarm_id}/events",
            json={"event_id": event_id or f"{alarm_id}:{etype}", "type": etype, **extra},
            headers=self.h(device),
        )


@pytest.fixture
def env(tmp_path) -> Env:
    e = Env(tmp_path)
    yield e
    e.conn.close()


@pytest.fixture
def paired(env: Env) -> Env:
    env.device("alice")
    env.device("bob")
    env.pair("alice", "bob")
    return env
