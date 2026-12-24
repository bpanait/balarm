"""Device, pairing and alarm operations shared by the HTTP API and the admin CLI."""

from __future__ import annotations

import hashlib
import logging
import secrets
import sqlite3
import unicodedata
import uuid
from datetime import timedelta
from typing import Any

from . import auth
from .config import Settings
from .db import transaction
from .push import PushMessage, PushSender
from .timeutil import Clock, iso, parse_iso

log = logging.getLogger("balarm.service")

# Receiver-reported outcomes. "rejected" means the phone received the request but
# deliberately did not ring (expired on arrival, reception disabled, busy, ...).
TERMINAL = {"dismissed", "timed_out", "playback_failed", "rejected"}
RECEIVER_EVENT_TYPES = {"received", "playback_started"} | TERMINAL
STATUS_RANK = {
    "requested": 0,
    "submitted": 1,
    "submission_failed": 1,  # receiver evidence (rank >= 2) overrides an ambiguous submit failure
    "received": 2,
    "playback_started": 3,
    **{t: 4 for t in TERMINAL},
}
ACTIVE_GRACE_SECONDS = 15
# A phone can be paired with a few people; Balarm is not a broadcast service.
MAX_PEERS = 8
DISPLAY_NAME_MAX = 40
# Do not (re)send when less than this much validity remains; the phone would likely discard it.
MIN_USEFUL_REMAINING_SECONDS = 3


class ServiceError(Exception):
    def __init__(self, http_status: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message
        self.extra = extra


def advance(current: str, new: str) -> str:
    """Status only moves forward; the first terminal outcome is never overwritten."""
    if current in TERMINAL:
        return current
    return new if STATUS_RANK[new] > STATUS_RANK[current] else current


# ---------------------------------------------------------------- devices & pairings


def create_device(conn: sqlite3.Connection, clock: Clock, device_id: str, display_name: str) -> str:
    if not auth.DEVICE_ID_RE.match(device_id):
        raise ServiceError(422, "invalid_device_id", "device id must be 2-63 chars of a-z, 0-9 and '-'")
    secret = auth.new_secret()
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO devices (id, display_name, credential_hash, created_at) VALUES (?, ?, ?, ?)",
                (device_id, display_name, auth.hash_secret(secret), iso(clock.now())),
            )
    except sqlite3.IntegrityError:
        raise ServiceError(409, "device_exists", f"device {device_id} already exists") from None
    return auth.make_credential(device_id, secret)


def rotate_credential(conn: sqlite3.Connection, device_id: str) -> str:
    secret = auth.new_secret()
    with transaction(conn):
        cur = conn.execute("UPDATE devices SET credential_hash = ? WHERE id = ?", (auth.hash_secret(secret), device_id))
        if cur.rowcount == 0:
            raise ServiceError(404, "unknown_device", f"no device {device_id}")
    return auth.make_credential(device_id, secret)


def revoke_device(conn: sqlite3.Connection, clock: Clock, device_id: str) -> None:
    with transaction(conn):
        conn.execute("UPDATE devices SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (iso(clock.now()), device_id))
        conn.execute(
            "UPDATE pairings SET status = 'revoked', revoked_at = ? WHERE status = 'active' AND (device_a = ? OR device_b = ?)",
            (iso(clock.now()), device_id, device_id),
        )
        conn.execute("UPDATE invitations SET status = 'cancelled' WHERE inviter_id = ? AND status = 'open'", (device_id,))


def clean_display_name(raw: str) -> str:
    """1-40 visible characters; whitespace runs collapse to one space; no control characters."""
    name = " ".join(unicodedata.normalize("NFC", raw or "").split())
    if not name or len(name) > DISPLAY_NAME_MAX or any(unicodedata.category(c).startswith("C") for c in name):
        raise ServiceError(422, "invalid_display_name", f"name must be 1-{DISPLAY_NAME_MAX} characters")
    return name


def _ordered(a: str, b: str) -> tuple[str, str]:
    return (a, b) if a < b else (b, a)


def pair(conn: sqlite3.Connection, clock: Clock, a: str, b: str) -> str:
    if a == b:
        raise ServiceError(422, "self_pairing", "a device cannot pair with itself")
    da, db = _ordered(a, b)
    pairing_id = "pr-" + uuid.uuid4().hex[:12]
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO pairings (id, device_a, device_b, status, created_at) VALUES (?, ?, ?, 'active', ?)",
                (pairing_id, da, db, iso(clock.now())),
            )
    except sqlite3.IntegrityError as exc:
        raise ServiceError(409, "pairing_conflict", f"cannot pair {a} and {b}: {exc}") from None
    return pairing_id


def unpair(conn: sqlite3.Connection, clock: Clock, a: str, b: str) -> int:
    da, db = _ordered(a, b)
    with transaction(conn):
        cur = conn.execute(
            "UPDATE pairings SET status = 'revoked', revoked_at = ? WHERE status = 'active' AND device_a = ? AND device_b = ?",
            (iso(clock.now()), da, db),
        )
    return cur.rowcount


def is_paired(conn: sqlite3.Connection, a: str, b: str) -> bool:
    da, db = _ordered(a, b)
    row = conn.execute(
        "SELECT 1 FROM pairings WHERE status = 'active' AND device_a = ? AND device_b = ?", (da, db)
    ).fetchone()
    return row is not None


def peers_of(conn: sqlite3.Connection, device_id: str) -> list[dict]:
    rows = conn.execute(
        """SELECT d.id, d.display_name, p.id AS pairing_id, p.created_at FROM pairings p
           JOIN devices d ON d.id = CASE WHEN p.device_a = ? THEN p.device_b ELSE p.device_a END
           WHERE p.status = 'active' AND (p.device_a = ? OR p.device_b = ?) AND d.revoked_at IS NULL
           ORDER BY p.created_at, d.id""",
        (device_id, device_id, device_id),
    ).fetchall()
    return [
        {"id": r["id"], "display_name": r["display_name"], "pairing_id": r["pairing_id"], "since": r["created_at"]}
        for r in rows
    ]


def _device_name(conn: sqlite3.Connection, device_id: str) -> str:
    row = conn.execute("SELECT display_name FROM devices WHERE id = ?", (device_id,)).fetchone()
    return row["display_name"] if row else device_id


def notify_sync(conn: sqlite3.Connection, push: PushSender, device_id: str, reason: str) -> bool:
    """Tell a phone to fetch its pairings again (normal priority; it also syncs when opened).
    Best effort: a failure here must not undo the change that caused it."""
    row = conn.execute(
        "SELECT fcm_fid, fcm_token FROM devices WHERE id = ? AND revoked_at IS NULL", (device_id,)
    ).fetchone()
    if row is None or not (row["fcm_fid"] or row["fcm_token"]):
        return False
    kind, address = ("fid", row["fcm_fid"]) if row["fcm_fid"] else ("token", row["fcm_token"])
    data = {"type": "sync", "schema_version": "1", "reason": reason}
    try:
        result = push.send(PushMessage(kind, address, data, ttl_seconds=3600, priority="normal"))
    except Exception:  # noqa: BLE001 - never fail the request over a courtesy push
        log.exception("sync push to %s failed", device_id)
        return False
    if not result.ok:
        log.warning("sync push to %s failed: %s", device_id, result.error_code)
    return result.ok


# ---------------------------------------------------------------- invitations
#
# A phone creates a one-time invitation and shows it as a link or QR code. Whoever opens it
# confirms in their app; a phone that is not set up yet enrolls in the same step. An
# invitation without an inviter comes from the admin CLI and only sets up a phone.

INVALID_INVITATION = ("invalid_invitation", "this invitation is not valid: it was already used, has expired or was cancelled")


def _code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _active_peer_count(conn: sqlite3.Connection, device_id: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM pairings WHERE status = 'active' AND (device_a = ? OR device_b = ?)", (device_id, device_id)
    ).fetchone()[0]


def create_invitation(
    conn: sqlite3.Connection, clock: Clock, inviter_id: str | None, ttl_seconds: int
) -> dict:
    """Returns {id, code, expires_at}. The code is shown once and only its hash is kept.
    A phone has at most one open invitation: making a new one cancels the previous one."""
    if inviter_id is not None and _active_peer_count(conn, inviter_id) >= MAX_PEERS:
        raise ServiceError(409, "too_many_peers", f"a phone can be paired with at most {MAX_PEERS} others")
    code = secrets.token_urlsafe(18)
    invitation_id = "inv-" + uuid.uuid4().hex[:16]
    now = clock.now()
    expires = now + timedelta(seconds=ttl_seconds)
    with transaction(conn, immediate=True):
        if inviter_id is not None:
            conn.execute("UPDATE invitations SET status = 'cancelled' WHERE inviter_id = ? AND status = 'open'", (inviter_id,))
        conn.execute(
            """INSERT INTO invitations (id, code_hash, inviter_id, status, created_at, expires_at)
               VALUES (?, ?, ?, 'open', ?, ?)""",
            (invitation_id, _code_hash(code), inviter_id, iso(now), iso(expires)),
        )
    return {"id": invitation_id, "code": code, "expires_at": iso(expires)}


def _open_invitation(conn: sqlite3.Connection, clock: Clock, code: str) -> sqlite3.Row:
    """The usable invitation for this code, or one 404 for unknown, used, cancelled and expired
    codes alike (and for invitations from a phone that has since been removed)."""
    row = conn.execute(
        """SELECT i.*, d.display_name AS inviter_name, d.revoked_at AS inviter_revoked_at
           FROM invitations i LEFT JOIN devices d ON d.id = i.inviter_id WHERE i.code_hash = ?""",
        (_code_hash(code),),
    ).fetchone()
    if (
        row is None
        or row["status"] != "open"
        or clock.now() >= parse_iso(row["expires_at"])
        or (row["inviter_id"] is not None and row["inviter_revoked_at"] is not None)
    ):
        raise ServiceError(404, *INVALID_INVITATION)
    return row


def preview_invitation(conn: sqlite3.Connection, clock: Clock, code: str) -> dict:
    """What the person opening an invitation is asked to confirm. Changes nothing."""
    row = _open_invitation(conn, clock, code)
    return {
        "kind": "pair" if row["inviter_id"] else "setup",
        "inviter_name": row["inviter_name"],
        "expires_at": row["expires_at"],
    }


def _consume(conn: sqlite3.Connection, clock: Clock, invitation_id: str, device_id: str, pairing_id: str | None) -> None:
    cur = conn.execute(
        """UPDATE invitations SET status = 'accepted', accepted_by = ?, accepted_at = ?, pairing_id = ?
           WHERE id = ? AND status = 'open'""",
        (device_id, iso(clock.now()), pairing_id, invitation_id),
    )
    if cur.rowcount != 1:  # lost a race with another use of the same code
        raise ServiceError(404, *INVALID_INVITATION)


def _pair_in_tx(conn: sqlite3.Connection, clock: Clock, a: str, b: str) -> str:
    """Active pairing between a and b inside the caller's transaction; reuses an existing one."""
    da, db = _ordered(a, b)
    row = conn.execute(
        "SELECT id FROM pairings WHERE status = 'active' AND device_a = ? AND device_b = ?", (da, db)
    ).fetchone()
    if row:
        return row["id"]
    for device in (a, b):
        if _active_peer_count(conn, device) >= MAX_PEERS:
            raise ServiceError(409, "too_many_peers", f"a phone can be paired with at most {MAX_PEERS} others")
    pairing_id = "pr-" + uuid.uuid4().hex[:12]
    conn.execute(
        "INSERT INTO pairings (id, device_a, device_b, status, created_at) VALUES (?, ?, ?, 'active', ?)",
        (pairing_id, da, db, iso(clock.now())),
    )
    return pairing_id


def enroll_with_invitation(
    conn: sqlite3.Connection, clock: Clock, push: PushSender, code: str, display_name: str
) -> dict:
    """Set up a new phone with an invitation: creates its device and credential, and pairs it
    with the inviter if there is one. The credential is in this response only."""
    name = clean_display_name(display_name)
    secret = auth.new_secret()
    with transaction(conn, immediate=True):
        inv = _open_invitation(conn, clock, code)
        device_id = "d-" + secrets.token_hex(5)
        conn.execute(
            "INSERT INTO devices (id, display_name, credential_hash, created_at) VALUES (?, ?, ?, ?)",
            (device_id, name, auth.hash_secret(secret), iso(clock.now())),
        )
        pairing_id = _pair_in_tx(conn, clock, inv["inviter_id"], device_id) if inv["inviter_id"] else None
        _consume(conn, clock, inv["id"], device_id, pairing_id)
    log.info("device %s enrolled with invitation %s", device_id, inv["id"])
    if inv["inviter_id"]:
        notify_sync(conn, push, inv["inviter_id"], "paired")
    return {
        "device_id": device_id,
        "display_name": name,
        "credential": auth.make_credential(device_id, secret),
        "peers": peers_of(conn, device_id),
    }


def accept_invitation(conn: sqlite3.Connection, clock: Clock, push: PushSender, device_id: str, code: str) -> dict:
    """An already set-up phone accepts a pairing invitation."""
    with transaction(conn, immediate=True):
        inv = _open_invitation(conn, clock, code)
        if inv["inviter_id"] is None:
            raise ServiceError(409, "setup_invitation", "this link sets up a new phone; it does not pair")
        if inv["inviter_id"] == device_id:
            raise ServiceError(422, "self_pairing", "this is your own invitation; open it on the other phone")
        pairing_id = _pair_in_tx(conn, clock, inv["inviter_id"], device_id)
        _consume(conn, clock, inv["id"], device_id, pairing_id)
    log.info("device %s accepted invitation %s (pairing %s)", device_id, inv["id"], pairing_id)
    notify_sync(conn, push, inv["inviter_id"], "paired")
    return {
        "pairing_id": pairing_id,
        "peer": {"id": inv["inviter_id"], "display_name": inv["inviter_name"]},
        "peers": peers_of(conn, device_id),
    }


def invitation_status(conn: sqlite3.Connection, clock: Clock, device_id: str, invitation_id: str) -> dict:
    """For the inviting phone while it shows the code: has anyone accepted yet?"""
    row = conn.execute(
        """SELECT i.*, d.display_name AS accepted_name FROM invitations i
           LEFT JOIN devices d ON d.id = i.accepted_by WHERE i.id = ? AND i.inviter_id = ?""",
        (invitation_id, device_id),
    ).fetchone()
    if row is None:
        raise ServiceError(404, "unknown_invitation", "no such invitation for this device")
    status = row["status"]
    if status == "open" and clock.now() >= parse_iso(row["expires_at"]):
        status = "expired"
    accepted_by = {"id": row["accepted_by"], "display_name": row["accepted_name"]} if row["accepted_by"] else None
    return {"id": row["id"], "status": status, "expires_at": row["expires_at"], "accepted_by": accepted_by}


def revoke_pairing(conn: sqlite3.Connection, clock: Clock, push: PushSender, device_id: str, pairing_id: str) -> dict:
    """Either member ends a pairing. Takes effect at once for new alarms; repeating it is harmless."""
    with transaction(conn, immediate=True):
        row = conn.execute(
            "SELECT * FROM pairings WHERE id = ? AND (device_a = ? OR device_b = ?)", (pairing_id, device_id, device_id)
        ).fetchone()
        if row is None:
            raise ServiceError(404, "unknown_pairing", "no such pairing for this device")
        changed = row["status"] == "active"
        if changed:
            conn.execute(
                "UPDATE pairings SET status = 'revoked', revoked_at = ? WHERE id = ?", (iso(clock.now()), pairing_id)
            )
    other = row["device_b"] if row["device_a"] == device_id else row["device_a"]
    if changed:
        log.info("pairing %s revoked by %s", pairing_id, device_id)
        notify_sync(conn, push, other, "unpaired")
    return {"id": pairing_id, "status": "revoked", "peer_id": other}


def update_registration(
    conn: sqlite3.Connection,
    clock: Clock,
    device_id: str,
    fid: str | None,
    token: str | None,
    app_version: str | None,
    os_version: str | None,
    device_model: str | None,
) -> int:
    if not fid and not token:
        raise ServiceError(422, "no_push_address", "provide fid or token")
    with transaction(conn):
        conn.execute(
            """UPDATE devices SET
                 fcm_fid = COALESCE(?, fcm_fid), fcm_token = COALESCE(?, fcm_token),
                 app_version = ?, os_version = ?, device_model = ?,
                 registration_version = registration_version + 1, registered_at = ?
               WHERE id = ?""",
            (fid, token, app_version, os_version, device_model, iso(clock.now()), device_id),
        )
        row = conn.execute("SELECT registration_version FROM devices WHERE id = ?", (device_id,)).fetchone()
    log.info("registration updated for %s (fid %s, token %s)", device_id, auth.mask(fid), auth.mask(token))
    return row["registration_version"]


# ---------------------------------------------------------------- alarms


def _alarm_row(conn: sqlite3.Connection, alarm_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM alarms WHERE id = ?", (alarm_id,)).fetchone()


def _is_active(row: sqlite3.Row, settings: Settings, now) -> bool:
    status = row["status"]
    if status in TERMINAL or status == "submission_failed":
        return False
    if status in ("requested", "submitted"):
        return now < parse_iso(row["expires_at"])
    # received / playback_started: the phone may still be ringing.
    ring_until = parse_iso(row["issued_at"]) + timedelta(
        seconds=settings.request_ttl_seconds + row["duration_seconds"] + ACTIVE_GRACE_SECONDS
    )
    return now < ring_until


def build_payload(row: sqlite3.Row) -> dict[str, str]:
    return {
        "type": "ring",
        "schema_version": "1",
        "alarm_id": row["id"],
        "sender_id": row["sender_id"],
        "recipient_id": row["recipient_id"],
        "issued_at": row["issued_at"],
        "expires_at": row["expires_at"],
        "duration_seconds": str(row["duration_seconds"]),
    }


def create_alarm(
    conn: sqlite3.Connection,
    settings: Settings,
    push: PushSender,
    clock: Clock,
    sender_id: str,
    recipient_id: str,
    idempotency_key: str,
    duration_seconds: int | None = None,
) -> tuple[dict, bool]:
    """Create and submit an alarm. Returns (alarm view, created). Repeats with the same
    idempotency key return the original alarm without sending again."""
    duration = settings.default_duration_seconds if duration_seconds is None else duration_seconds
    if not settings.min_duration_seconds <= duration <= settings.max_duration_seconds:
        raise ServiceError(
            422,
            "invalid_duration",
            f"duration must be {settings.min_duration_seconds}-{settings.max_duration_seconds} seconds",
        )
    if sender_id == recipient_id:
        raise ServiceError(422, "self_alarm", "a device cannot ring itself")

    with transaction(conn, immediate=True):
        existing = conn.execute(
            "SELECT id FROM alarms WHERE sender_id = ? AND idempotency_key = ?", (sender_id, idempotency_key)
        ).fetchone()
        if existing:
            return get_alarm_view(conn, clock, existing["id"]), False

        recipient = conn.execute(
            "SELECT * FROM devices WHERE id = ? AND revoked_at IS NULL", (recipient_id,)
        ).fetchone()
        if recipient is None or not is_paired(conn, sender_id, recipient_id):
            # Same answer for unknown and unpaired devices, so IDs cannot be probed.
            raise ServiceError(403, "not_paired", "recipient is not paired with this device")
        if not recipient["fcm_fid"] and not recipient["fcm_token"]:
            raise ServiceError(409, "recipient_not_registered", "recipient has no push registration yet")

        now = clock.now()
        recent = conn.execute(
            "SELECT * FROM alarms WHERE recipient_id = ? AND created_at >= ? ORDER BY created_at DESC",
            (recipient_id, iso(now - timedelta(seconds=max(60, settings.request_ttl_seconds + settings.max_duration_seconds + ACTIVE_GRACE_SECONDS)))),
        ).fetchall()
        in_last_minute = [r for r in recent if parse_iso(r["created_at"]) >= now - timedelta(seconds=60)]
        if len(in_last_minute) >= settings.rate_limit_per_minute:
            raise ServiceError(429, "rate_limited", "too many alarms for this recipient; try again shortly")
        for r in recent:
            if _is_active(r, settings, now):
                raise ServiceError(409, "alarm_active", "an alarm for this recipient is already active", alarm_id=r["id"])

        alarm_id = str(uuid.uuid4())
        issued = now
        expires = now + timedelta(seconds=settings.request_ttl_seconds)
        conn.execute(
            """INSERT INTO alarms (id, sender_id, recipient_id, idempotency_key, issued_at, expires_at,
                                   duration_seconds, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'requested', ?, ?)""",
            (alarm_id, sender_id, recipient_id, idempotency_key, iso(issued), iso(expires), duration, iso(now), iso(now)),
        )

    _dispatch(conn, settings, push, clock, alarm_id, recipient)
    return get_alarm_view(conn, clock, alarm_id), True


def _dispatch(
    conn: sqlite3.Connection, settings: Settings, push: PushSender, clock: Clock, alarm_id: str, recipient: sqlite3.Row
) -> None:
    row = _alarm_row(conn, alarm_id)
    expires = parse_iso(row["expires_at"])
    kind, address = ("fid", recipient["fcm_fid"]) if recipient["fcm_fid"] else ("token", recipient["fcm_token"])
    data = build_payload(row)
    attempts = 0
    error: str | None = None
    message_name: str | None = None
    while attempts < settings.fcm_max_attempts:
        remaining = (expires - clock.now()).total_seconds()
        if remaining < MIN_USEFUL_REMAINING_SECONDS:
            error = error or "expired_before_submit"
            break
        attempts += 1
        # TTL never outlives the request: queued delivery after expiry would be pointless.
        ttl = min(settings.request_ttl_seconds, int(remaining))
        result = push.send(PushMessage(kind, address, data, ttl))
        if result.ok:
            message_name = result.message_name
            error = None
            break
        error = result.error_code or "unknown_error"
        if not result.transient:
            break
        delay = result.retry_after_seconds if result.retry_after_seconds is not None else 0.5 * 2 ** (attempts - 1)
        if (expires - clock.now()).total_seconds() - delay < MIN_USEFUL_REMAINING_SECONDS:
            break  # waiting out the back-off would leave too little lifetime to be useful
        if delay > 0:
            clock.sleep(delay)

    with transaction(conn, immediate=True):
        current = _alarm_row(conn, alarm_id)["status"]
        new_status = advance(current, "submitted" if message_name is not None else "submission_failed")
        conn.execute(
            """UPDATE alarms SET status = ?, fcm_message_name = ?, submit_attempts = ?, submit_error = ?, updated_at = ?
               WHERE id = ?""",
            (new_status, message_name, attempts, error, iso(clock.now()), alarm_id),
        )
    if error:
        log.warning("alarm %s submission failed after %d attempt(s): %s", alarm_id, attempts, error)


def record_event(
    conn: sqlite3.Connection,
    clock: Clock,
    device_id: str,
    alarm_id: str,
    event_id: str,
    event_type: str,
    device_time: str | None,
    error_code: str | None,
    detail: str | None,
) -> dict:
    if event_type not in RECEIVER_EVENT_TYPES:
        raise ServiceError(422, "invalid_event_type", f"unknown event type {event_type!r}")
    with transaction(conn, immediate=True):
        row = _alarm_row(conn, alarm_id)
        if row is None or row["recipient_id"] != device_id:
            raise ServiceError(404, "unknown_alarm", "no such alarm for this device")
        cur = conn.execute(
            """INSERT OR IGNORE INTO alarm_events (alarm_id, event_id, type, device_time, server_time, error_code, detail)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (alarm_id, event_id, event_type, device_time, iso(clock.now()), error_code, detail),
        )
        if cur.rowcount == 1:
            new_status = advance(row["status"], event_type)
            if new_status != row["status"]:
                conn.execute(
                    "UPDATE alarms SET status = ?, updated_at = ? WHERE id = ?", (new_status, iso(clock.now()), alarm_id)
                )
    return get_alarm_view(conn, clock, alarm_id)


def get_alarm_view(conn: sqlite3.Connection, clock: Clock, alarm_id: str, device_id: str | None = None) -> dict:
    row = _alarm_row(conn, alarm_id)
    if row is None or (device_id is not None and device_id not in (row["sender_id"], row["recipient_id"])):
        raise ServiceError(404, "unknown_alarm", "no such alarm for this device")
    events = conn.execute(
        "SELECT event_id, type, device_time, server_time, error_code, detail FROM alarm_events WHERE alarm_id = ? ORDER BY rowid",
        (alarm_id,),
    ).fetchall()
    now = clock.now()
    status = row["status"]
    sender_view = status
    if status in ("requested", "submitted") and now >= parse_iso(row["expires_at"]):
        # Not proof of failure: a late event can still arrive and will update the status.
        sender_view = "no_confirmation"
    return {
        "id": row["id"],
        "sender_id": row["sender_id"],
        "recipient_id": row["recipient_id"],
        "status": status,
        "sender_view": sender_view,
        "issued_at": row["issued_at"],
        "expires_at": row["expires_at"],
        "duration_seconds": row["duration_seconds"],
        "submit_attempts": row["submit_attempts"],
        "submit_error": row["submit_error"],
        "fcm_message_name": row["fcm_message_name"],
        "server_time": iso(now),
        "events": [dict(e) for e in events],
    }


def purge(conn: sqlite3.Connection, clock: Clock, retention_days: int) -> int:
    cutoff = iso(clock.now() - timedelta(days=retention_days))
    with transaction(conn, immediate=True):
        conn.execute("DELETE FROM alarm_events WHERE alarm_id IN (SELECT id FROM alarms WHERE created_at < ?)", (cutoff,))
        cur = conn.execute("DELETE FROM alarms WHERE created_at < ?", (cutoff,))
        # Invitations are only useful until they expire; keep a day for troubleshooting.
        conn.execute(
            "DELETE FROM invitations WHERE expires_at < ?", (iso(clock.now() - timedelta(days=1)),)
        )
    return cur.rowcount
