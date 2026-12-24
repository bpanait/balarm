"""M1 pairing on the phone: setup link, inviting, accepting, and unpairing from either side.

The emulator is one of the phones; the harness plays the others through the API. Tests run in
file order and build on each other (the phone's identity and peers carry over), so this module
runs after the alarm tests, which use the phone's original identity."""

from __future__ import annotations

import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import pytest

from harness import SENDER

ONSET_DEADLINE = float(os.environ.get("BALARM_E2E_ONSET_DEADLINE", "10"))
PHONE_NAME = "CI Phone"
RING_SECONDS = 6

# Identities created along the way: "phone" (the emulator's new ID), "sam", "alex".
ids: dict[str, str] = {}


def need(*names: str) -> None:
    missing = [n for n in names if n not in ids]
    if missing:
        pytest.skip(f"needs the earlier pairing tests ({', '.join(missing)} not set up)")


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def crafted(sender: str, recipient: str) -> dict[str, str]:
    """A well-formed ring that skips the server's pairing check, as a misbehaving or stale
    server might send. Only the phone's own peer list can stop it."""
    now = datetime.now(timezone.utc)
    return {
        "type": "ring",
        "schema_version": "1",
        "alarm_id": str(uuid.uuid4()),
        "sender_id": sender,
        "recipient_id": recipient,
        "issued_at": iso(now),
        "expires_at": iso(now + timedelta(seconds=30)),
        "duration_seconds": "6",
    }


def ring_and_hear(phone, backend, capture, record, sender: str) -> None:
    """sender rings the phone through the server; the phone must ring audibly, then time out."""
    phone.configure("background")
    t0 = time.time()
    r = backend.ring(sender, ids["phone"], duration=RING_SECONDS)
    assert r.status_code == 201, r.text
    alarm = r.json()
    assert alarm["status"] == "submitted", f"FCM did not accept the message: {alarm['submit_error']}"
    onset = capture.wait_for_alarm(after=t0, timeout=ONSET_DEADLINE)
    record.update(sender=sender, onset_latency=onset.epoch - t0)
    record["android"] = phone.assert_ringing()
    backend.wait_for_event(alarm["id"], "playback_started", sender, timeout=10)
    capture.wait_for_stop(after=onset.epoch, timeout=RING_SECONDS + 4)
    record["android_after"] = phone.wait_until_quiet(timeout=3)


def assert_refused_on_phone(phone, backend, capture, record, sender: str) -> None:
    """A ring claiming to come from sender, pushed straight to the phone, must not ring."""
    phone.configure("background")
    phone.adb.logcat_clear()
    data = crafted(sender, ids["phone"])
    assert backend.raw_push(ids["phone"], data).ok
    record["idle"] = capture.assert_no_alarm(10.0)
    record["android"] = phone.assert_quiet()
    log = phone.adb.logcat("Balarm:*")
    assert f"BALARM_REJECTED reason=unauthorized_sender alarm={data['alarm_id']}" in log, "phone did not refuse the sender"


def wait_until(predicate, what: str, timeout: float) -> None:
    deadline = time.time() + timeout
    while not predicate():
        if time.time() >= deadline:
            raise AssertionError(f"timed out after {timeout:.0f}s waiting for {what}")
        time.sleep(1)


@pytest.mark.fcm
def test_setup_link_gives_the_phone_a_new_identity(clean_phone, backend, fcm_ready, record):
    clean_phone.open_link(backend.setup_invitation())
    clean_phone.wait_for_text("Set up Balarm?")
    clean_phone.adb.type_text(PHONE_NAME)
    clean_phone.adb.tap_resource("android:id/button1")
    clean_phone.wait_for_text(f"This phone: {PHONE_NAME}")
    clean_phone.wait_for_text("Not paired with anyone yet.")
    ids["phone"] = backend.device_named(PHONE_NAME)
    record["phone_id"] = ids["phone"]
    # The phone hands its existing push address to its new identity.
    backend.wait_for_registration(ids["phone"], timeout=120)


@pytest.mark.fcm
def test_phone_invites_and_the_other_phone_can_ring_it(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    need("phone")
    clean_phone.launch()
    clean_phone.adb.tap_label("Invite someone")
    link = clean_phone.read_invite_link()
    record["invite_link_kind"] = link.split(":", 1)[0]
    code = parse_qs(urlsplit(link).query or urlsplit(link).fragment)["code"][0]

    ids["sam"] = backend.enroll_virtual(code, "ci-sam")
    clean_phone.wait_for_text("✓ Paired with ci-sam", timeout=20)  # the invite screen noticed
    assert [p["id"] for p in backend.peers(ids["sam"])] == [ids["phone"]]
    clean_phone.adb.tap_label("Done")
    clean_phone.wait_for_text("ci-sam")  # listed under People
    ring_and_hear(clean_phone, backend, capture, record, ids["sam"])


@pytest.mark.fcm
def test_phone_accepts_an_invitation_and_the_inviter_can_ring_it(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    need("phone")
    backend.create_device("ci-alex")
    ids["alex"] = "ci-alex"
    inv = backend.invite("ci-alex")
    ids["alex_link"] = backend.invite_link(inv["code"])
    clean_phone.open_link(ids["alex_link"])
    clean_phone.confirm("Pair with ci-alex?")
    wait_until(lambda: [p["id"] for p in backend.peers("ci-alex")] == [ids["phone"]], "the server to pair them", 20)
    clean_phone.launch()
    clean_phone.wait_for_text("ci-alex")
    ring_and_hear(clean_phone, backend, capture, record, "ci-alex")


@pytest.mark.fcm
def test_used_invitation_is_refused_with_an_explanation(clean_phone, backend, fcm_ready):
    need("alex_link")
    clean_phone.open_link(ids["alex_link"])
    clean_phone.wait_for_text("Can't use this invitation")
    clean_phone.wait_for_text("works once")
    clean_phone.adb.tap_resource("android:id/button1")


@pytest.mark.fcm
def test_unpair_on_the_phone_stops_both_the_server_and_the_phone(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    need("phone", "sam")
    clean_phone.launch()
    clean_phone.adb.tap_label("Unpair ci-sam")
    clean_phone.confirm("Unpair from ci-sam?")
    # The server hears about it in the background.
    wait_until(lambda: backend.peers(ids["sam"]) == [], "the server to end the pairing", 30)
    r = backend.ring(ids["sam"], ids["phone"], duration=RING_SECONDS)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_paired", r.text
    clean_phone.wait_for_gone("ci-sam")
    # Even a ring that skips the server is refused by the phone itself.
    assert_refused_on_phone(clean_phone, backend, capture, record, ids["sam"])


@pytest.mark.fcm
def test_unpair_by_the_other_phone_reaches_this_phone(clean_phone, backend, capture, capture_verified, fcm_ready, record):
    need("phone", "alex")
    # In the background, so only the server's push can make the phone refresh (opening the app
    # also refreshes). Let the refresh that opening it just started finish first.
    clean_phone.configure("background")
    time.sleep(3)
    clean_phone.adb.logcat_clear()
    pairing = next(p for p in backend.peers("ci-alex") if p["id"] == ids["phone"])
    t0 = time.time()
    r = backend.api("DELETE", f"/pairings/{pairing['pairing_id']}", as_device="ci-alex")
    assert r.status_code == 200, r.text

    def refreshed_without_alex() -> bool:
        log = clean_phone.adb.logcat("Balarm:*")
        if "BALARM_SYNC_PUSH reason=unpaired" not in log:
            return False
        after = log.split("BALARM_SYNC_PUSH reason=unpaired", 1)[1]
        return any("BALARM_PEERS_SYNCED" in line and "ci-alex" not in line for line in after.splitlines())

    wait_until(refreshed_without_alex, "the phone to get the server's push and refresh its pairings", 60)
    record["sync_latency"] = time.time() - t0
    clean_phone.launch()
    clean_phone.wait_for_gone("ci-alex")
    assert_refused_on_phone(clean_phone, backend, capture, record, "ci-alex")


@pytest.mark.fcm
def test_original_sender_was_never_paired_with_the_new_identity(clean_phone, backend, fcm_ready):
    """The setup link made a fresh identity: the old pairing does not carry over."""
    need("phone")
    r = backend.ring(SENDER, ids["phone"], duration=RING_SECONDS)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "not_paired", r.text
