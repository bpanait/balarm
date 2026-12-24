"""Admin CLI: set up phones, inspect pairings, and send alarms without a phone UI.

Examples:
  balarm-admin invite --server https://balarm.example.com      # set up the first phone
  balarm-admin create-device alice-pixel "Alice's Pixel" --server https://balarm.example.com --peer bob-galaxy
  balarm-admin pair alice-pixel bob-galaxy
  balarm-admin send --from alice-pixel --to bob-galaxy
  balarm-admin status <alarm-id>
  balarm-admin backup /var/lib/balarm/backups --keep 14
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

from . import db, service
from .config import Settings
from .push import sender_from_settings
from .timeutil import Clock


def _enrollment_query(server: str, credential: str, peers: list[str]) -> str:
    device_id, _, secret = credential.partition(".")
    query = {"server": server.rstrip("/"), "device": device_id, "secret": secret}
    if peers:
        query["peers"] = ",".join(peers)
    return urlencode(query)


def enrollment_link(server: str, credential: str, peers: list[str]) -> str:
    return "balarm://enroll?" + _enrollment_query(server, credential, peers)


def enrollment_page_link(server: str, credential: str, peers: list[str]) -> str | None:
    """An https:// link to the server's /enroll page, which hands the balarm:// link to the app.
    Messaging apps make it tappable, unlike balarm:// links. The secret is in the fragment
    (after #), which browsers never send to the server, so it stays out of server logs."""
    if not server.startswith("https://"):
        return None
    return f"{server.rstrip('/')}/enroll#" + _enrollment_query(server, credential, peers)


def invitation_links(server: str, code: str) -> tuple[str, str | None]:
    """(balarm:// app link, https:// page link or None). The app link opens Balarm directly;
    the page link is tappable in messaging apps and keeps the code in the fragment, which
    browsers never send to the server."""
    query = urlencode({"server": server.rstrip("/"), "code": code})
    page = f"{server.rstrip('/')}/pair#{query}" if server.startswith("https://") else None
    return "balarm://pair?" + query, page


def print_enrollment(server: str, credential: str, peers: list[str]) -> None:
    print("Enrollment link (shown once; treat it like a password):")
    print(enrollment_link(server, credential, peers))
    page = enrollment_page_link(server, credential, peers)
    if page:
        print("The same, as a link to tap on the phone (Chrome opens it and passes it to Balarm):")
        print(page)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="balarm-admin", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init-db", help="create or migrate the database")

    p = sub.add_parser("invite", help="print a one-time link that sets up a phone (it pairs with no one)")
    p.add_argument("--server", required=True, help="public base URL the phone will use")
    p.add_argument("--hours", type=float, default=24, help="how long the link works (default 24, at most 72)")

    p = sub.add_parser("create-device", help="create a device and print its one-time enrollment link")
    p.add_argument("device_id")
    p.add_argument("display_name")
    p.add_argument("--server", required=True, help="public base URL the phone will use")
    p.add_argument("--peer", action="append", default=[], help="device allowed to ring this one (repeatable)")

    p = sub.add_parser("rotate-credential", help="issue a new credential (old one stops working)")
    p.add_argument("device_id")
    p.add_argument("--server", required=True)
    p.add_argument("--peer", action="append", default=[])

    p = sub.add_parser("revoke-device")
    p.add_argument("device_id")

    p = sub.add_parser("pair")
    p.add_argument("a")
    p.add_argument("b")

    p = sub.add_parser("unpair")
    p.add_argument("a")
    p.add_argument("b")

    sub.add_parser("list-devices")

    p = sub.add_parser("send", help="create and submit an alarm as --from")
    p.add_argument("--from", dest="sender", required=True)
    p.add_argument("--to", dest="recipient", required=True)
    p.add_argument("--duration", type=int, default=None,
                   help="seconds to ring (default: the server's maximum; the phone may stop sooner, per its settings)")
    p.add_argument("--watch", type=float, default=0, help="seconds to poll status afterwards")

    p = sub.add_parser("status")
    p.add_argument("alarm_id")

    p = sub.add_parser("purge", help="delete alarm records older than the retention period")
    p.add_argument("--days", type=int, default=None)

    p = sub.add_parser("backup", help="write a consistent copy of the database; keep the newest copies")
    p.add_argument("directory")
    p.add_argument("--keep", type=int, default=14, help="how many copies to keep (default 14)")

    args = parser.parse_args(argv)
    settings = Settings.from_env()
    clock = Clock()
    conn = db.connect(settings.db_path)
    db.migrate(conn)

    try:
        if args.cmd == "init-db":
            print(f"database ready at {settings.db_path}")
        elif args.cmd == "invite":
            if not 0 < args.hours <= 72:
                parser.error("--hours must be more than 0 and at most 72")
            inv = service.create_invitation(conn, clock, None, int(args.hours * 3600))
            app_link, page = invitation_links(args.server, inv["code"])
            print(f"Setup link for one phone, usable once until {inv['expires_at']}:")
            print(page or app_link)
            if page:
                print("If Balarm is installed but the link opens only a web page, use this instead:")
                print(app_link)
            print("That phone can then invite the other phone from the app.")
        elif args.cmd == "create-device":
            cred = service.create_device(conn, clock, args.device_id, args.display_name)
            print_enrollment(args.server, cred, args.peer)
        elif args.cmd == "rotate-credential":
            cred = service.rotate_credential(conn, args.device_id)
            print_enrollment(args.server, cred, args.peer)
        elif args.cmd == "revoke-device":
            service.revoke_device(conn, clock, args.device_id)
            print(f"revoked {args.device_id}")
        elif args.cmd == "pair":
            print(service.pair(conn, clock, args.a, args.b))
        elif args.cmd == "unpair":
            print(f"revoked {service.unpair(conn, clock, args.a, args.b)} pairing(s)")
        elif args.cmd == "list-devices":
            for r in conn.execute("SELECT id, display_name, fcm_fid IS NOT NULL AS has_fid, fcm_token IS NOT NULL AS has_token, registered_at, app_version, os_version, device_model, revoked_at FROM devices ORDER BY id"):
                print(json.dumps(dict(r)))
        elif args.cmd == "send":
            push = sender_from_settings(settings)
            view, _ = service.create_alarm(
                conn, settings, push, clock, args.sender, args.recipient, "cli-" + uuid.uuid4().hex, args.duration
            )
            print(json.dumps(view, indent=2))
            deadline = time.monotonic() + args.watch
            last = view["status"]
            while time.monotonic() < deadline and view["status"] not in service.TERMINAL:
                time.sleep(1)
                view = service.get_alarm_view(conn, clock, view["id"])
                if view["status"] != last:
                    print(f"{view['server_time']} status={view['status']}")
                    last = view["status"]
        elif args.cmd == "status":
            print(json.dumps(service.get_alarm_view(conn, clock, args.alarm_id), indent=2))
        elif args.cmd == "purge":
            print(f"deleted {service.purge(conn, clock, args.days or settings.retention_days)} alarm(s)")
        elif args.cmd == "backup":
            print(f"wrote {db.backup(conn, Path(args.directory), args.keep)}")
    except service.ServiceError as exc:
        print(f"error: {exc.code}: {exc.message} {exc.extra or ''}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
