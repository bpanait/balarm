"""M1 pairing: one-time invitations, enrollment, acceptance and unpairing."""

from __future__ import annotations

import pytest

from balarm_server import service
from balarm_server.push import PushResult


def invite(env, device: str) -> dict:
    r = env.client.post("/invitations", headers=env.h(device))
    assert r.status_code == 201, r.text
    return r.json()


def enroll(env, code: str, name: str = "Sam's Galaxy"):
    return env.client.post("/devices/enroll", json={"code": code, "display_name": name})


def adopt(env, body: dict) -> str:
    """Remember an enrolled device's credential under its new id."""
    env.creds[body["device_id"]] = body["credential"]
    return body["device_id"]


def sync_pushes(env) -> list:
    return [m for m in env.push.sent if m.data.get("type") == "sync"]


def peer_ids(env, device: str) -> list[str]:
    return [p["id"] for p in env.client.get("/devices/me", headers=env.h(device)).json()["peers"]]


# ---------------------------------------------------------------- creating and previewing


def test_invitation_is_short_lived_and_code_is_not_stored(env):
    env.device("alex")
    inv = invite(env, "alex")
    assert inv["id"].startswith("inv-") and len(inv["code"]) >= 20 and inv["ttl_seconds"] == 600
    stored = env.conn.execute("SELECT * FROM invitations").fetchone()
    assert inv["code"] not in tuple(str(v) for v in stored)


def test_preview_names_the_inviter_and_changes_nothing(env):
    env.device("alex")
    code = invite(env, "alex")["code"]
    for _ in range(2):
        r = env.client.post("/invitations/preview", json={"code": code})
        assert r.status_code == 200 and r.json()["kind"] == "pair" and r.json()["inviter_name"] == "Alex"


def test_unknown_used_expired_and_cancelled_codes_look_the_same(env):
    env.device("alex")
    used = invite(env, "alex")["code"]
    assert enroll(env, used).status_code == 201
    cancelled = invite(env, "alex")["code"]
    expired = invite(env, "alex")["code"]  # also cancels `cancelled`
    env.clock.advance(601)
    answers = set()
    for code in (used, cancelled, expired, "x" * 24):
        r = env.client.post("/invitations/preview", json={"code": code})
        answers.add((r.status_code, r.json()["detail"]["code"]))
        assert enroll(env, code).status_code == 404
    assert answers == {(404, "invalid_invitation")}


def test_new_invitation_cancels_the_previous_one(env):
    env.device("alex")
    first = invite(env, "alex")
    invite(env, "alex")
    assert enroll(env, first["code"]).status_code == 404
    r = env.client.get(f"/invitations/{first['id']}", headers=env.h("alex"))
    assert r.json()["status"] == "cancelled"


def test_malformed_codes_are_refused_before_lookup(env):
    for code in ("short", "has spaces in it 1234567", "x" * 65):
        assert env.client.post("/invitations/preview", json={"code": code}).status_code == 422


# ---------------------------------------------------------------- enrolling a new phone


def test_new_phone_enrolls_and_pairs_in_one_step(env):
    env.device("alex")
    inv = invite(env, "alex")
    r = enroll(env, inv["code"], "  Sam's   Galaxy ")
    assert r.status_code == 201, r.text
    body = r.json()
    sam = adopt(env, body)
    assert sam.startswith("d-") and body["display_name"] == "Sam's Galaxy"
    assert body["credential"].startswith(sam + ".")
    assert [p["id"] for p in body["peers"]] == ["alex"]
    assert peer_ids(env, "alex") == [sam] and peer_ids(env, sam) == ["alex"]
    # The inviter's phone is told to refresh, at normal priority (not an alarm).
    (msg,) = sync_pushes(env)
    assert msg.address == "fid-alex-0123456789" and msg.priority == "normal" and msg.data["reason"] == "paired"
    # And the inviter's open screen sees who accepted.
    status = env.client.get(f"/invitations/{inv['id']}", headers=env.h("alex")).json()
    assert status["status"] == "accepted" and status["accepted_by"] == {"id": sam, "display_name": "Sam's Galaxy"}


def test_code_works_only_once(env):
    env.device("alex")
    code = invite(env, "alex")["code"]
    assert enroll(env, code).status_code == 201
    assert enroll(env, code, "Someone else").status_code == 404
    assert len(env.conn.execute("SELECT * FROM devices").fetchall()) == 2


def test_enrolled_phone_can_ring_once_registered(env):
    env.device("alex")
    sam = adopt(env, enroll(env, invite(env, "alex")["code"]).json())
    assert env.ring("alex", sam).json()["detail"]["code"] == "recipient_not_registered"
    env.client.put("/devices/me/registration", json={"fid": "fid-sam-0123456789"}, headers=env.h(sam))
    assert env.ring("alex", sam).status_code == 201
    assert env.ring(sam, "alex", key="key-00000002").status_code == 201


@pytest.mark.parametrize("name", ["", "   ", "x" * 41, "nul\x00here", "rtl\u202eoverride", "bell\x07"])
def test_bad_display_names_are_refused_and_keep_the_code(env, name):
    env.device("alex")
    code = invite(env, "alex")["code"]
    r = enroll(env, code, name)
    assert r.status_code == 422
    assert enroll(env, code).status_code == 201  # the failed attempt did not use it up


def test_whitespace_in_names_is_tidied(env):
    env.device("alex")
    body = enroll(env, invite(env, "alex")["code"], " Sam's\n Galaxy\t").json()
    assert body["display_name"] == "Sam's Galaxy"


def test_setup_invitation_from_admin_enrolls_without_pairing(env):
    inv = service.create_invitation(env.conn, env.clock, None, 3600)
    preview = env.client.post("/invitations/preview", json={"code": inv["code"]}).json()
    assert preview["kind"] == "setup" and preview["inviter_name"] is None
    body = enroll(env, inv["code"], "Alex's Pixel").json()
    assert body["peers"] == [] and sync_pushes(env) == []


def test_invitation_from_removed_phone_is_invalid(env):
    env.device("alex")
    code = invite(env, "alex")["code"]
    service.revoke_device(env.conn, env.clock, "alex")
    assert enroll(env, code).status_code == 404


# ---------------------------------------------------------------- accepting on an enrolled phone


def test_enrolled_phone_accepts_invitation(paired):
    paired.device("carol")
    inv = invite(paired, "alice")
    r = paired.client.post("/invitations/accept", json={"code": inv["code"]}, headers=paired.h("carol"))
    assert r.status_code == 200, r.text
    assert r.json()["peer"] == {"id": "alice", "display_name": "Alice"}
    assert sorted(peer_ids(paired, "alice")) == ["bob", "carol"]
    assert [m.data["reason"] for m in sync_pushes(paired)] == ["paired"]


def test_accepting_own_invitation_is_refused_and_keeps_the_code(paired):
    code = invite(paired, "alice")["code"]
    r = paired.client.post("/invitations/accept", json={"code": code}, headers=paired.h("alice"))
    assert r.status_code == 422 and r.json()["detail"]["code"] == "self_pairing"
    assert paired.client.post("/invitations/preview", json={"code": code}).status_code == 200


def test_accepting_when_already_paired_keeps_one_pairing(paired):
    before = paired.client.get("/devices/me", headers=paired.h("bob")).json()["peers"]
    code = invite(paired, "alice")["code"]
    r = paired.client.post("/invitations/accept", json={"code": code}, headers=paired.h("bob"))
    assert r.status_code == 200 and r.json()["pairing_id"] == before[0]["pairing_id"]
    assert len(paired.conn.execute("SELECT * FROM pairings").fetchall()) == 1


def test_setup_invitation_cannot_be_accepted_as_pairing(paired):
    inv = service.create_invitation(paired.conn, paired.clock, None, 3600)
    r = paired.client.post("/invitations/accept", json={"code": inv["code"]}, headers=paired.h("bob"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "setup_invitation"


def test_accept_requires_a_credential(paired):
    code = invite(paired, "alice")["code"]
    assert paired.client.post("/invitations/accept", json={"code": code}).status_code == 401


def test_peer_limit(env, monkeypatch):
    monkeypatch.setattr(service, "MAX_PEERS", 2)
    env.device("alex")
    for _ in range(2):
        adopt(env, enroll(env, invite(env, "alex")["code"]).json())
    r = env.client.post("/invitations", headers=env.h("alex"))
    assert r.status_code == 409 and r.json()["detail"]["code"] == "too_many_peers"


def test_invitation_status_is_private_to_the_inviter(paired):
    inv = invite(paired, "alice")
    assert paired.client.get(f"/invitations/{inv['id']}", headers=paired.h("bob")).status_code == 404
    assert paired.client.get(f"/invitations/{inv['id']}", headers=paired.h("alice")).json()["status"] == "open"
    paired.clock.advance(600)
    assert paired.client.get(f"/invitations/{inv['id']}", headers=paired.h("alice")).json()["status"] == "expired"


# ---------------------------------------------------------------- unpairing


def pairing_id(env, device: str) -> str:
    return env.client.get("/devices/me", headers=env.h(device)).json()["peers"][0]["pairing_id"]


@pytest.mark.parametrize("who", ["alice", "bob"])
def test_either_side_can_unpair_and_neither_can_ring_after(paired, who):
    pid = pairing_id(paired, "alice")
    r = paired.client.delete(f"/pairings/{pid}", headers=paired.h(who))
    assert r.status_code == 200 and r.json()["status"] == "revoked"
    other = "bob" if who == "alice" else "alice"
    assert r.json()["peer_id"] == other
    assert paired.ring("alice", "bob").json()["detail"]["code"] == "not_paired"
    assert paired.ring("bob", "alice", key="key-00000002").json()["detail"]["code"] == "not_paired"
    assert peer_ids(paired, "alice") == [] and peer_ids(paired, "bob") == []
    (msg,) = sync_pushes(paired)
    assert msg.address == f"fid-{other}-0123456789" and msg.data["reason"] == "unpaired"


def test_unpair_is_idempotent_and_private(paired):
    paired.device("mallory")
    pid = pairing_id(paired, "alice")
    assert paired.client.delete(f"/pairings/{pid}", headers=paired.h("mallory")).status_code == 404
    assert paired.client.delete(f"/pairings/{pid}", headers=paired.h("alice")).status_code == 200
    assert paired.client.delete(f"/pairings/{pid}", headers=paired.h("alice")).status_code == 200
    assert len(sync_pushes(paired)) == 1  # the repeat changed nothing, so nobody is told again


def test_stale_unpair_does_not_end_a_newer_pairing(paired):
    old = pairing_id(paired, "alice")
    paired.client.delete(f"/pairings/{old}", headers=paired.h("alice"))
    code = invite(paired, "alice")["code"]
    paired.client.post("/invitations/accept", json={"code": code}, headers=paired.h("bob"))
    # A retried delete of the old pairing (e.g. from a phone that was offline) arrives late.
    assert paired.client.delete(f"/pairings/{old}", headers=paired.h("bob")).status_code == 200
    assert peer_ids(paired, "alice") == ["bob"]
    assert paired.ring("alice", "bob").status_code == 201


def test_failed_sync_push_does_not_fail_the_change(paired):
    paired.push.results.append(PushResult(ok=False, error_code="UNREGISTERED"))
    r = paired.client.delete(f"/pairings/{pairing_id(paired, 'alice')}", headers=paired.h("alice"))
    assert r.status_code == 200 and peer_ids(paired, "alice") == []


def test_purge_drops_old_invitations(env):
    env.device("alex")
    invite(env, "alex")
    env.clock.advance(600 + 86400 + 1)
    service.purge(env.conn, env.clock, 30)
    assert env.conn.execute("SELECT COUNT(*) FROM invitations").fetchone()[0] == 0


def test_revoked_device_invitations_are_cancelled(env):
    env.device("alex")
    inv = invite(env, "alex")
    service.revoke_device(env.conn, env.clock, "alex")
    row = env.conn.execute("SELECT status FROM invitations WHERE id = ?", (inv["id"],)).fetchone()
    assert row["status"] == "cancelled"
