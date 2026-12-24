"""HTTP API."""

import logging
import sqlite3
from typing import Annotated, Iterator, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import __version__, auth, db, service
from .config import Settings
from .push import PushSender, sender_from_settings
from .timeutil import Clock

log = logging.getLogger("balarm.api")


class AlarmCreate(BaseModel):
    recipient_id: str = Field(min_length=2, max_length=63)
    idempotency_key: str = Field(min_length=8, max_length=128)
    duration_seconds: int | None = None


class EventIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=128)
    type: Literal["received", "playback_started", "playback_failed", "dismissed", "timed_out", "rejected"]
    device_time: str | None = Field(default=None, max_length=40)
    error_code: str | None = Field(default=None, max_length=64)
    detail: str | None = Field(default=None, max_length=500)


# Invitation codes are secrets.token_urlsafe(18): 24 URL-safe characters.
InviteCode = Annotated[str, Field(min_length=16, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")]


class CodeIn(BaseModel):
    code: InviteCode


class EnrollIn(BaseModel):
    code: InviteCode
    display_name: str = Field(min_length=1, max_length=100)


class RegistrationIn(BaseModel):
    fid: str | None = Field(default=None, max_length=512)
    token: str | None = Field(default=None, max_length=4096)
    app_version: str | None = Field(default=None, max_length=64)
    os_version: str | None = Field(default=None, max_length=64)
    device_model: str | None = Field(default=None, max_length=128)


def create_app(settings: Settings | None = None, push: PushSender | None = None, clock: Clock | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    clock = clock or Clock()

    boot = db.connect(settings.db_path)
    db.migrate(boot)
    boot.close()

    app = FastAPI(title="Balarm", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.clock = clock
    app.state.push = push or sender_from_settings(settings)

    def get_conn() -> Iterator[sqlite3.Connection]:
        conn = db.connect(settings.db_path)
        try:
            yield conn
        finally:
            conn.close()

    Conn = Annotated[sqlite3.Connection, Depends(get_conn)]

    def current_device(conn: Conn, authorization: Annotated[str | None, Header()] = None) -> auth.Device:
        device = auth.authenticate(conn, authorization)
        if device is None:
            raise HTTPException(status_code=401, detail={"code": "unauthorized", "message": "invalid credential"})
        return device

    Me = Annotated[auth.Device, Depends(current_device)]

    @app.exception_handler(service.ServiceError)
    async def service_error(_: Request, exc: service.ServiceError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.http_status, content={"detail": {"code": exc.code, "message": exc.message, **exc.extra}}
        )

    @app.get("/health")
    def health(conn: Conn) -> dict:
        conn.execute("SELECT 1").fetchone()
        return {"status": "ok", "version": __version__}

    @app.get("/devices/me")
    def whoami(me: Me, conn: Conn) -> dict:
        return {"id": me.id, "display_name": me.display_name, "peers": service.peers_of(conn, me.id)}

    @app.post("/devices/enroll", status_code=201)
    def enroll(body: EnrollIn, conn: Conn) -> dict:
        """Set up a phone with a one-time invitation. No credential needed: the code is the proof."""
        return service.enroll_with_invitation(conn, clock, app.state.push, body.code, body.display_name)

    @app.post("/invitations", status_code=201)
    def create_invitation(me: Me, conn: Conn) -> dict:
        inv = service.create_invitation(conn, clock, me.id, settings.invite_ttl_seconds)
        return {**inv, "ttl_seconds": settings.invite_ttl_seconds}

    @app.post("/invitations/preview")
    def preview_invitation(body: CodeIn, conn: Conn) -> dict:
        return service.preview_invitation(conn, clock, body.code)

    @app.post("/invitations/accept")
    def accept_invitation(body: CodeIn, me: Me, conn: Conn) -> dict:
        return service.accept_invitation(conn, clock, app.state.push, me.id, body.code)

    @app.get("/invitations/{invitation_id}")
    def get_invitation(invitation_id: str, me: Me, conn: Conn) -> dict:
        return service.invitation_status(conn, clock, me.id, invitation_id)

    @app.delete("/pairings/{pairing_id}")
    def delete_pairing(pairing_id: str, me: Me, conn: Conn) -> dict:
        return service.revoke_pairing(conn, clock, app.state.push, me.id, pairing_id)

    @app.put("/devices/me/registration")
    def put_registration(body: RegistrationIn, me: Me, conn: Conn) -> dict:
        version = service.update_registration(
            conn, clock, me.id, body.fid, body.token, body.app_version, body.os_version, body.device_model
        )
        return {"registration_version": version}

    @app.post("/alarms", status_code=201)
    def post_alarm(body: AlarmCreate, me: Me, conn: Conn) -> JSONResponse:
        view, created = service.create_alarm(
            conn, settings, app.state.push, clock, me.id, body.recipient_id, body.idempotency_key, body.duration_seconds
        )
        return JSONResponse(status_code=201 if created else 200, content=view)

    @app.get("/alarms/{alarm_id}")
    def get_alarm(alarm_id: str, me: Me, conn: Conn) -> dict:
        return service.get_alarm_view(conn, clock, alarm_id, device_id=me.id)

    @app.post("/alarms/{alarm_id}/events")
    def post_event(alarm_id: str, body: EventIn, me: Me, conn: Conn) -> dict:
        view = service.record_event(
            conn, clock, me.id, alarm_id, body.event_id, body.type, body.device_time, body.error_code, body.detail
        )
        # The sender's view is returned to the recipient without the sender's FCM details.
        view.pop("fcm_message_name", None)
        return view

    return app


def app_from_env() -> FastAPI:
    """Entry point for `uvicorn --factory balarm_server.app:app_from_env`."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    return create_app()
