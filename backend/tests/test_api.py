from __future__ import annotations

from balarm_server import service
from balarm_server.push import PushResult, build_fcm_body, classify_fcm_error, PushMessage
from balarm_server.timeutil import parse_iso


# ---------------------------------------------------------------- auth & health


def test_health_has_no_secrets(env):
    r = env.client.get("/health")
    assert r.status_code == 200
    assert set(r.json()) == {"status", "version"}


def test_missing_or_bad_credentials_are_rejected(paired):
    assert paired.client.get("/devices/me").status_code == 401
    bad = {"Authorization": "Bearer alice.not-the-secret"}
    assert paired.client.get("/devices/me", headers=bad).status_code == 401
    assert paired.client.get("/devices/me", headers={"Authorization": "Basic abc"}).status_code == 401
    peers = paired.client.get("/devices/me", headers=paired.h("alice")).json()["peers"]
    assert [(p["id"], p["display_name"]) for p in peers] == [("bob", "Bob")]
    assert peers[0]["pairing_id"].startswith("pr-")


def test_revoked_device_cannot_authenticate_or_be_rung(paired):
    service.revoke_device(paired.conn, paired.clock, "bob")
    assert paired.client.get("/devices/me", headers=paired.h("bob")).status_code == 401
    r = paired.ring("alice", "bob")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_paired"


def test_registration_updates_address_and_version(env):
    env.device("carol", register=False)
    r = env.client.put("/devices/me/registration", json={"fid": "fid-1"}, headers=env.h("carol"))
    assert r.json() == {"registration_version": 1}
    r = env.client.put("/devices/me/registration", json={"token": "tok-1", "app_version": "0.1"}, headers=env.h("carol"))
    assert r.json() == {"registration_version": 2}
    row = env.conn.execute("SELECT fcm_fid, fcm_token, app_version FROM devices WHERE id='carol'").fetchone()
    assert tuple(row) == ("fid-1", "tok-1", "0.1")
    assert env.client.put("/devices/me/registration", json={}, headers=env.h("carol")).status_code == 422


# ---------------------------------------------------------------- creating alarms


def test_ring_submits_high_priority_data_message(paired):
    r = paired.ring("alice", "bob")
    assert r.status_code == 201, r.text
    alarm = r.json()
    assert alarm["status"] == "submitted"
    assert alarm["sender_view"] == "submitted"
    assert alarm["submit_attempts"] == 1

    (msg,) = paired.push.sent
    assert msg.address_kind == "fid" and msg.address == "fid-bob-0123456789"
    assert msg.ttl_seconds == 30
    assert msg.data["type"] == "ring" and msg.data["schema_version"] == "1"
    assert msg.data["alarm_id"] == alarm["id"]
    assert (msg.data["sender_id"], msg.data["recipient_id"]) == ("alice", "bob")
    assert msg.data["duration_seconds"] == "120"  # the receiving phone applies its own limit
    assert all(isinstance(v, str) for v in msg.data.values())
    lifetime = parse_iso(msg.data["expires_at"]) - parse_iso(msg.data["issued_at"])
    assert lifetime.total_seconds() == 30


def test_unpaired_and_unknown_recipients_look_the_same(paired):
    paired.device("mallory")
    a = paired.ring("mallory", "bob")
    b = paired.ring("mallory", "nobody-here")
    assert a.status_code == b.status_code == 403
    assert a.json() == b.json()
    assert paired.push.sent == []


def test_unregistered_recipient_is_reported(env):
    env.device("alice")
    env.device("dave", register=False)
    env.pair("alice", "dave")
    r = env.ring("alice", "dave")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "recipient_not_registered"


def test_idempotent_retry_returns_same_alarm_without_resending(paired):
    first = paired.ring("alice", "bob", key="same-key-123")
    second = paired.ring("alice", "bob", key="same-key-123")
    assert first.status_code == 201 and second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert len(paired.push.sent) == 1


def test_only_one_active_alarm_per_recipient(paired):
    first = paired.ring("alice", "bob", key="key-first-1").json()
    r = paired.ring("alice", "bob", key="key-second-2")
    assert r.status_code == 409
    assert r.json()["detail"] == {
        "code": "alarm_active",
        "message": "an alarm for this recipient is already active",
        "alarm_id": first["id"],
    }
    # Once the recipient reports a terminal outcome, a new alarm is allowed.
    paired.event("bob", first["id"], "dismissed")
    assert paired.ring("alice", "bob", key="key-third-3").status_code == 201


def test_unconfirmed_alarm_stops_blocking_after_expiry(paired):
    paired.ring("alice", "bob", key="key-first-1")
    paired.clock.advance(31)
    assert paired.ring("alice", "bob", key="key-second-2").status_code == 201


def test_ringing_alarm_blocks_until_its_duration_has_passed(paired):
    a = paired.ring("alice", "bob", key="key-first-1", duration_seconds=10).json()
    paired.event("bob", a["id"], "playback_started")
    paired.clock.advance(31)  # request expired, but the phone may still be ringing
    assert paired.ring("alice", "bob", key="key-second-2").status_code == 409
    paired.clock.advance(30 + 10 + 15)
    assert paired.ring("alice", "bob", key="key-third-3").status_code == 201


def test_rate_limit_three_per_minute(paired):
    for i in range(3):
        a = paired.ring("alice", "bob", key=f"key-rate-{i:04d}").json()
        paired.event("bob", a["id"], "dismissed")
    r = paired.ring("alice", "bob", key="key-rate-9999")
    assert r.status_code == 429
    paired.clock.advance(61)
    assert paired.ring("alice", "bob", key="key-rate-8888").status_code == 201


def test_duration_bounds(paired):
    assert paired.ring("alice", "bob", key="key-dur-0001", duration_seconds=4).status_code == 422
    assert paired.ring("alice", "bob", key="key-dur-0002", duration_seconds=121).status_code == 422
    r = paired.ring("alice", "bob", key="key-dur-0003", duration_seconds=8)
    assert r.status_code == 201 and paired.push.sent[-1].data["duration_seconds"] == "8"


def test_cannot_ring_self(paired):
    assert paired.ring("alice", "alice").status_code == 422


# ---------------------------------------------------------------- submission failures


def test_transient_failure_is_retried_with_same_alarm_and_shorter_ttl(paired):
    paired.push.results = [PushResult(ok=False, error_code="UNAVAILABLE", transient=True, retry_after_seconds=2)]
    alarm = paired.ring("alice", "bob").json()
    assert alarm["status"] == "submitted" and alarm["submit_attempts"] == 2
    first, second = paired.push.sent
    assert first.data == second.data  # same alarm ID, so the phone can deduplicate
    assert second.ttl_seconds == 28
    assert paired.clock.slept == [2]


def test_permanent_failure_is_not_retried(paired):
    paired.push.results = [PushResult(ok=False, error_code="UNREGISTERED")]
    alarm = paired.ring("alice", "bob").json()
    assert alarm["status"] == "submission_failed"
    assert alarm["submit_error"] == "UNREGISTERED"
    assert len(paired.push.sent) == 1


def test_retries_stop_at_max_attempts(paired):
    paired.push.results = [PushResult(ok=False, error_code="timeout", transient=True)] * 5
    alarm = paired.ring("alice", "bob").json()
    assert alarm["status"] == "submission_failed" and alarm["submit_attempts"] == 3
    assert alarm["submit_error"] == "timeout"


def test_retries_never_outlive_the_request(paired):
    paired.push.results = [PushResult(ok=False, error_code="QUOTA_EXCEEDED", transient=True, retry_after_seconds=60)] * 3
    alarm = paired.ring("alice", "bob").json()
    assert alarm["status"] == "submission_failed"
    assert len(paired.push.sent) == 1  # the 60 s back-off was clamped to the remaining lifetime
    assert sum(paired.clock.slept) <= 29


def test_receiver_evidence_overrides_ambiguous_submit_failure(paired):
    paired.push.results = [PushResult(ok=False, error_code="timeout", transient=True)] * 3
    alarm = paired.ring("alice", "bob").json()
    assert alarm["status"] == "submission_failed"
    assert paired.event("bob", alarm["id"], "playback_started").json()["status"] == "playback_started"


# ---------------------------------------------------------------- events & status


def test_event_flow_to_dismissed(paired):
    alarm = paired.ring("alice", "bob").json()
    for etype in ("received", "playback_started", "dismissed"):
        r = paired.event("bob", alarm["id"], etype, device_time="2026-12-13T16:30:01.000Z")
        assert r.status_code == 200 and r.json()["status"] == etype
    view = paired.client.get(f"/alarms/{alarm['id']}", headers=paired.h("alice")).json()
    assert [e["type"] for e in view["events"]] == ["received", "playback_started", "dismissed"]
    assert "fcm_message_name" not in paired.event("bob", alarm["id"], "dismissed").json()


def test_out_of_order_events_never_regress_terminal_status(paired):
    alarm = paired.ring("alice", "bob").json()
    paired.event("bob", alarm["id"], "dismissed")
    assert paired.event("bob", alarm["id"], "playback_started").json()["status"] == "dismissed"
    assert paired.event("bob", alarm["id"], "timed_out").json()["status"] == "dismissed"
    assert paired.event("bob", alarm["id"], "received").json()["status"] == "dismissed"


def test_duplicate_events_are_idempotent(paired):
    alarm = paired.ring("alice", "bob").json()
    paired.event("bob", alarm["id"], "received", event_id="e1")
    paired.event("bob", alarm["id"], "received", event_id="e1")
    view = paired.client.get(f"/alarms/{alarm['id']}", headers=paired.h("bob")).json()
    assert len(view["events"]) == 1


def test_rejected_event_carries_reason(paired):
    alarm = paired.ring("alice", "bob").json()
    r = paired.event("bob", alarm["id"], "rejected", error_code="expired")
    assert r.json()["status"] == "rejected"
    assert r.json()["events"][0]["error_code"] == "expired"


def test_only_recipient_may_post_events(paired):
    alarm = paired.ring("alice", "bob").json()
    assert paired.event("alice", alarm["id"], "dismissed").status_code == 404
    assert paired.event("bob", alarm["id"], "exploded").status_code == 422


def test_only_participants_can_read_alarm(paired):
    alarm = paired.ring("alice", "bob").json()
    paired.device("eve")
    assert paired.client.get(f"/alarms/{alarm['id']}", headers=paired.h("eve")).status_code == 404
    assert paired.client.get(f"/alarms/{alarm['id']}", headers=paired.h("bob")).status_code == 200


def test_sender_view_reports_no_confirmation_after_expiry(paired):
    alarm = paired.ring("alice", "bob").json()
    paired.clock.advance(30)
    view = paired.client.get(f"/alarms/{alarm['id']}", headers=paired.h("alice")).json()
    assert view["status"] == "submitted" and view["sender_view"] == "no_confirmation"
    # A late event is still accepted and shown.
    paired.event("bob", alarm["id"], "playback_started")
    view = paired.client.get(f"/alarms/{alarm['id']}", headers=paired.h("alice")).json()
    assert view["sender_view"] == "playback_started"


def test_purge_removes_old_alarms(paired):
    alarm = paired.ring("alice", "bob").json()
    paired.event("bob", alarm["id"], "dismissed")
    paired.clock.advance(31 * 86400)
    assert service.purge(paired.conn, paired.clock, 30) == 1
    assert paired.client.get(f"/alarms/{alarm['id']}", headers=paired.h("alice")).status_code == 404


# ---------------------------------------------------------------- FCM wire format


def test_fcm_body_shape():
    body = build_fcm_body(PushMessage("fid", "abc", {"k": "v"}, 30), "io.example")
    assert body == {
        "message": {
            "fid": "abc",
            "data": {"k": "v"},
            "android": {"priority": "HIGH", "ttl": "30s", "restrictedPackageName": "io.example"},
        }
    }


def test_fcm_error_classification():
    unregistered = {"error": {"status": "NOT_FOUND", "details": [{"@type": "x", "errorCode": "UNREGISTERED"}]}}
    r = classify_fcm_error(404, unregistered, None)
    assert (r.error_code, r.transient) == ("UNREGISTERED", False)
    r = classify_fcm_error(429, {"error": {"status": "RESOURCE_EXHAUSTED"}}, "7")
    assert r.transient and r.retry_after_seconds == 7.0
    r = classify_fcm_error(503, None, None)
    assert (r.error_code, r.transient) == ("HTTP_503", True)
