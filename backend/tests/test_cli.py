from __future__ import annotations

import sqlite3
from urllib.parse import parse_qs, urlsplit

from balarm_server import cli, db


def run(monkeypatch, tmp_path, capsys, *argv: str) -> tuple[int, str]:
    monkeypatch.setenv("BALARM_DB_PATH", str(tmp_path / "live.db"))
    monkeypatch.setenv("BALARM_PUSH", "log")
    code = cli.main(list(argv))
    return code, capsys.readouterr().out


def test_create_device_prints_app_link_and_tappable_page_link(monkeypatch, tmp_path, capsys):
    code, out = run(monkeypatch, tmp_path, capsys, "create-device", "alice-pixel", "Alice",
                    "--server", "https://balarm.example.com/", "--peer", "bob-galaxy")
    assert code == 0
    app_link = next(line for line in out.splitlines() if line.startswith("balarm://enroll?"))
    page_link = next(line for line in out.splitlines() if line.startswith("https://"))
    page = urlsplit(page_link)
    assert (page.netloc, page.path, page.query) == ("balarm.example.com", "/enroll", "")
    # The page hands exactly the app link's query to the app; the secret rides in the fragment.
    assert page.fragment == urlsplit(app_link).query
    fields = parse_qs(page.fragment)
    assert fields["server"] == ["https://balarm.example.com"]
    assert fields["device"] == ["alice-pixel"] and fields["peers"] == ["bob-galaxy"]
    assert len(fields["secret"][0]) >= 20


def test_no_page_link_for_plain_http_servers(monkeypatch, tmp_path, capsys):
    _, out = run(monkeypatch, tmp_path, capsys, "create-device", "test-phone", "Test", "--server", "http://10.0.2.2:8000")
    assert "balarm://enroll?" in out and "/enroll#" not in out


def test_backup_is_a_consistent_copy_and_keeps_the_newest(monkeypatch, tmp_path, capsys):
    run(monkeypatch, tmp_path, capsys, "create-device", "alice-pixel", "Alice", "--server", "https://x.example")
    backups = tmp_path / "backups"
    for i in range(3):  # older copies, named as earlier backups would be
        (backups / f"balarm-2026010{i}T000000Z.db").parent.mkdir(exist_ok=True)
        (backups / f"balarm-2026010{i}T000000Z.db").write_bytes(b"old")
    code, out = run(monkeypatch, tmp_path, capsys, "backup", str(backups), "--keep", "2")
    assert code == 0 and out.startswith("wrote ")
    kept = sorted(p.name for p in backups.iterdir())
    assert kept == ["balarm-20260102T000000Z.db", out.split("/")[-1].strip()]
    copy = sqlite3.connect(backups / kept[-1])
    assert copy.execute("SELECT id FROM devices").fetchall() == [("alice-pixel",)]
    assert not list(backups.glob("*.partial"))


def test_backup_refuses_to_keep_nothing(tmp_path):
    conn = db.connect(str(tmp_path / "live.db"))
    try:
        db.backup(conn, tmp_path / "b", keep=0)
    except ValueError:
        pass
    else:
        raise AssertionError("keep=0 accepted")


def test_invite_prints_one_time_setup_link(monkeypatch, tmp_path, capsys):
    code, out = run(monkeypatch, tmp_path, capsys, "invite", "--server", "https://balarm.example.com/", "--hours", "2")
    assert code == 0
    page_link = next(line for line in out.splitlines() if line.startswith("https://"))
    app_link = next(line for line in out.splitlines() if line.startswith("balarm://pair?"))
    page = urlsplit(page_link)
    assert (page.netloc, page.path, page.query) == ("balarm.example.com", "/pair", "")
    assert page.fragment == urlsplit(app_link).query
    fields = parse_qs(page.fragment)
    assert fields["server"] == ["https://balarm.example.com"] and set(fields) == {"server", "code"}

    # The link sets up a phone that is paired with nobody, and works once.
    from fastapi.testclient import TestClient

    from balarm_server.app import create_app
    from balarm_server.config import Settings

    client = TestClient(create_app(Settings(db_path=str(tmp_path / "live.db"), push_backend="fake")))
    body = {"code": fields["code"][0], "display_name": "Alex's Pixel"}
    r = client.post("/devices/enroll", json=body)
    assert r.status_code == 201 and r.json()["peers"] == []
    assert client.post("/devices/enroll", json=body).status_code == 404


def test_invite_refuses_long_lifetimes(monkeypatch, tmp_path, capsys):
    import pytest

    with pytest.raises(SystemExit):
        run(monkeypatch, tmp_path, capsys, "invite", "--server", "https://balarm.example.com", "--hours", "100")
