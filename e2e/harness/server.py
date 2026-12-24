"""The backend as E2E runs it: the real app, plus "virtual" phones played by the harness.

A virtual phone has a push address starting with "virtual-". Pushes to it are written to
virtual-pushes.jsonl (next to the database) instead of going to FCM, and accepted, so the real
phone can ring a phone that only exists in the harness. Every other push goes out as usual.
Production never loads this module."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict
from pathlib import Path
from threading import Lock

from fastapi import FastAPI

from balarm_server.app import create_app
from balarm_server.config import Settings
from balarm_server.push import PushMessage, PushResult, PushSender, sender_from_settings

VIRTUAL_PREFIX = "virtual-"


class VirtualPhoneRouter:
    def __init__(self, real: PushSender, record: Path):
        self.real = real
        self.record = record
        self.lock = Lock()
        self.count = 0

    def send(self, message: PushMessage) -> PushResult:
        if not message.address.startswith(VIRTUAL_PREFIX):
            return self.real.send(message)
        with self.lock:
            self.count += 1
            with self.record.open("a") as f:
                f.write(json.dumps(asdict(message)) + "\n")
            return PushResult(ok=True, message_name=f"virtual/{self.count}")


def app() -> FastAPI:
    """Entry point for `uvicorn --factory harness.server:app`."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings.from_env()
    record = Path(os.environ.get("BALARM_E2E_VIRTUAL_PUSHES") or Path(settings.db_path).with_name("virtual-pushes.jsonl"))
    return create_app(settings, push=VirtualPhoneRouter(sender_from_settings(settings), record))
