"""M1 sending: the Ring button and the live status screen, with the emulator as the sender.

The phone being rung is virtual: the harness receives its pushes (harness/server.py) and reports
events through the API as the app would, so each status the sender can see is shown on cue.
Runs after the pairing tests, and gives the phone its own identity again."""

from __future__ import annotations

import time

import pytest

RINGER = "ci-ringer"  # the emulator, this time
ROBIN = "ci-robin"  # a phone only the harness plays

state: dict[str, object] = {}


def need(*names: str) -> None:
    missing = [n for n in names if n not in state]
    if missing:
        pytest.skip(f"needs the earlier Ring tests ({', '.join(missing)})")


def wait_until(predicate, what: str, timeout: float):
    deadline = time.time() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.time() >= deadline:
            raise AssertionError(f"timed out after {timeout:.0f}s waiting for {what}")
        time.sleep(0.5)


def new_alarm(backend, seen: int, timeout: float = 20) -> dict:
    """The alarm the phone created after the first `seen` ones."""
    return wait_until(lambda: (a := backend.alarms_from(RINGER)) and len(a) > seen and a[seen], "the phone to send an alarm", timeout)


def test_ring_button_appears_for_each_paired_phone(clean_phone, backend):
    backend.create_device(RINGER)
    backend.create_virtual_phone(ROBIN)
    backend.pair(RINGER, ROBIN)
    clean_phone.enroll(backend.link_for(RINGER, [ROBIN]), RINGER)
    clean_phone.launch_fresh()
    clean_phone.wait_for_text(f"Ring {ROBIN}")
    clean_phone.wait_for_text("Press and hold for a second.")
    state["set_up"] = True


def press_ring(phone, backend) -> dict:
    """Hold the Ring button on the main screen; returns the alarm the phone created."""
    seen = len(backend.alarms_from(RINGER))
    phone.launch_fresh()
    phone.adb.hold_label(f"Ring {ROBIN}", hold_ms=1600)
    alarm = new_alarm(backend, seen)
    phone.wait_for_text("Server status: submitted")
    return alarm


def test_a_tap_is_not_enough(clean_phone, backend):
    need("set_up")
    clean_phone.launch_fresh()
    clean_phone.adb.tap_label(f"Ring {ROBIN}")
    clean_phone.wait_for_text(f"Keep holding to ring {ROBIN}.")
    time.sleep(2)
    assert backend.alarms_from(RINGER) == [], "a short tap sent an alarm"


def test_holding_rings_and_the_status_follows_each_report(clean_phone, backend, record):
    need("set_up")
    t0 = time.time()
    alarm = press_ring(clean_phone, backend)
    record["send_to_server_status_s"] = time.time() - t0
    push = wait_until(lambda: backend.virtual_pushes_to(ROBIN), "the push to the other phone", 10)[-1]
    assert push["data"]["alarm_id"] == alarm["id"] and push["data"]["sender_id"] == RINGER
    assert push["priority"] == "high"

    backend.report(ROBIN, alarm["id"], "received")
    clean_phone.wait_for_text(f"{ROBIN} got it")
    backend.report(ROBIN, alarm["id"], "playback_started")
    clean_phone.wait_for_text(f"Ringing on {ROBIN}")
    clean_phone.wait_for_text("doesn't mean anyone heard it")
    backend.report(ROBIN, alarm["id"], "dismissed")
    clean_phone.wait_for_text(f"Dismissed on {ROBIN}")
    clean_phone.wait_for_text("Ring again")
    assert len(backend.alarms_from(RINGER)) == 1, "the phone sent more than one alarm"
    state["status_screen"] = True


def test_silence_from_the_other_phone_is_reported_honestly(clean_phone, backend):
    """No word for 5 s: a warning. 10 s: "Not confirmed", but late reports still count."""
    need("status_screen")
    alarm = press_ring(clean_phone, backend)
    clean_phone.wait_for_text("Still waiting…", timeout=15)
    clean_phone.wait_for_text("Not confirmed", timeout=15)
    # A late report still updates the screen.
    backend.report(ROBIN, alarm["id"], "received")
    backend.report(ROBIN, alarm["id"], "playback_started")
    clean_phone.wait_for_text(f"Ringing on {ROBIN}")
    backend.report(ROBIN, alarm["id"], "timed_out")
    clean_phone.wait_for_text("Nobody dismissed it")


def test_refusal_is_explained_and_ring_again_sends_a_new_alarm(clean_phone, backend):
    need("status_screen")
    first = press_ring(clean_phone, backend)
    backend.report(ROBIN, first["id"], "rejected", error_code="reception_disabled")
    clean_phone.wait_for_text(f"{ROBIN} didn't ring")
    clean_phone.wait_for_text(f"Reception is turned off in Balarm on {ROBIN}.")

    seen = len(backend.alarms_from(RINGER))
    clean_phone.adb.tap_label("Ring again")
    second = new_alarm(backend, seen)
    assert second["id"] != first["id"] and second["idempotency_key"] != first["idempotency_key"]
    backend.report(ROBIN, second["id"], "playback_started")
    clean_phone.wait_for_text(f"Ringing on {ROBIN}")
    backend.report(ROBIN, second["id"], "dismissed")
    clean_phone.wait_for_text(f"Dismissed on {ROBIN}")


def test_ringing_after_being_unpaired_says_so(clean_phone, backend):
    need("status_screen")
    alarm = press_ring(clean_phone, backend)
    backend.report(ROBIN, alarm["id"], "dismissed")
    clean_phone.wait_for_text("Ring again")
    pairing = next(p for p in backend.peers(ROBIN) if p["id"] == RINGER)
    r = backend.api("DELETE", f"/pairings/{pairing['pairing_id']}", as_device=ROBIN)
    assert r.status_code == 200, r.text

    seen = len(backend.alarms_from(RINGER))
    clean_phone.adb.tap_label("Ring again")
    clean_phone.wait_for_text(f"Not paired with {ROBIN} any more")
    assert len(backend.alarms_from(RINGER)) == seen
    # Back on the main screen, the Ring button is gone once the phone has refreshed.
    clean_phone.adb.tap_label("Close")
    clean_phone.launch_fresh()
    clean_phone.wait_for_gone(f"Ring {ROBIN}", timeout=30)
