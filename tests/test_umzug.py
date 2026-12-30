"""Umzug auf einen anderen Rechner: gesamter Stand exportieren und importieren."""
import re
from urllib.parse import quote

import pytest

from tests.conftest import Api, make_config
from tests.test_sicherheit import IMAP, _put_user
from zeiterfassung import umzug
from zeiterfassung.app import create_app
from zeiterfassung.db import connect

PW = "Umzug-Größe-2026"


@pytest.fixture
def new_server(tmp_path):
    """Frisch installierter Server mit angemeldetem Erst-Admin."""
    d = tmp_path / "neu"
    app2 = create_app(make_config(d), start_backups=False)
    pw = re.search(r"Passwort:\s+(\S+)", (d / "ERSTES-ADMIN-PASSWORT.txt").read_text("utf-8-sig")).group(1)
    api = Api(app2)
    api.login("admin", pw)
    api.post("/api/me/password", {"old_password": pw, "new_password": "Server-Start-99"})
    return app2, api, d


def _import(api, blob, pw=PW, confirm=""):
    return api.c.post("/api/admin/backups/import", content=blob, headers={
        "X-KZ": "1", "X-KZ-Passwort": quote(pw), "X-KZ-Bestaetigung": confirm})


def _dump(path):
    """Alle Tabellen außer denen, die Export/Import selbst fortschreiben."""
    c = connect(path)
    names = [r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                     "AND name NOT LIKE 'sqlite_%'")]
    out = {n: sorted(map(repr, map(tuple, c.execute(f"SELECT * FROM {n}")))) for n in names
           if n not in ("sessions", "audit_log", "notifications")}
    c.close()
    return out


def test_move_everything(app, admin_api, make_user, new_server, tmp_path):
    mia, uid = make_user("mia")
    assert mia.post("/api/clock/start").status_code == 200
    admin_api.put("/api/krankmail/settings", IMAP)
    token = Api(app).c.post("/api/auth/login", json={"username": "mia", "password": "Mein-Passwort-1",
                                                     "device": True, "label": "PC"}).json()["token"]
    r = admin_api.post("/api/admin/backups/export", {"password": PW})
    assert r.status_code == 200, r.text
    assert ".kzumzug" in r.headers["content-disposition"]
    blob = r.content
    assert b"SQLite" not in blob and b"geheim-imap" not in blob and b"mia" not in blob

    app2, admin2, d = new_server
    assert admin2.get("/api/admin/backups/umzug").json() == {"allowed": True, "fresh": True}
    r = _import(admin2, blob)
    assert r.status_code == 200, r.text
    assert r.json()["persons"] == 2 and r.json()["entries"] == 1
    assert _dump(d / "zeiterfassung.sqlite3") == _dump(tmp_path / "zeiterfassung.sqlite3")

    # Alte Zugangsdaten gelten, die des leeren Servers nicht mehr
    assert admin2.get("/api/me").status_code == 401
    assert Api(app2).c.post("/api/auth/login", json={"username": "admin", "password": "Server-Start-99"}).status_code == 401
    a = Api(app2)
    a.login("admin", "Neues-Passwort-1")
    assert a.get("/api/krankmail/settings").json()["passwort_gesetzt"] is True
    Api(app2).login("mia", "Mein-Passwort-1")
    # Uhr-Symbol bleibt angemeldet, sobald es die neue Adresse kennt
    assert Api(app2).get("/api/clock/status", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    c = connect(d / "zeiterfassung.sqlite3")
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c.execute("SELECT COUNT(*) FROM audit_log WHERE action IN ('importiert')").fetchone()[0] == 1
    c.close()
    assert not list(d.glob(".umzug*")) and not list(tmp_path.glob(".umzug*"))


def test_wrong_password_or_file_changes_nothing(admin_api, make_user, new_server):
    make_user("mia")
    blob = admin_api.post("/api/admin/backups/export", {"password": PW}).content
    _, admin2, d = new_server
    before = _dump(d / "zeiterfassung.sqlite3")
    assert "Passwort" in _import(admin2, blob, "falsches-Passwort").json()["detail"]
    assert _import(admin2, blob[:-1] + bytes([blob[-1] ^ 1])).status_code == 400
    assert _import(admin2, b"").status_code == 400
    assert "keine Umzugsdatei" in _import(admin2, b"SQLite format 3\0" * 50).json()["detail"]
    assert _import(admin2, umzug.encrypt(b"keine Datenbank" * 100, PW)).status_code == 400
    assert admin2.get("/api/me").status_code == 200
    assert _dump(d / "zeiterfassung.sqlite3") == before


def test_import_over_existing_data_needs_confirmation_and_backup(admin_api, make_user, app):
    make_user("mia")
    blob = admin_api.post("/api/admin/backups/export", {"password": PW}).content
    make_user("tom")
    assert _import(admin_api, blob).status_code == 400
    r = _import(admin_api, blob, confirm="IMPORTIEREN")
    assert r.status_code == 200, r.text
    a = Api(app)
    a.login("admin", "Neues-Passwort-1")
    assert "tom" not in [u["username"] for u in a.get("/api/admin/users").json()]
    assert a.post("/api/admin/backups/restore", {"name": r.json()["before"],
                                                 "confirm": "WIEDERHERSTELLEN"}).status_code == 200
    assert "tom" in [u["username"] for u in a.get("/api/admin/users").json()]


def test_rights_and_password_rule(admin_api, make_user):
    mia, _ = make_user("mia")
    assert mia.post("/api/admin/backups/export", {"password": PW}).status_code == 403
    assert _import(mia, b"x").status_code == 403
    assert admin_api.post("/api/admin/backups/export", {"password": "kurz"}).status_code == 400
    paula, pid = make_user("paula", role="partner")
    assert _put_user(admin_api, pid, is_admin=True).status_code == 200
    # Jetzt gibt es einen Partner mit Verwaltungsrecht: nur noch dieser
    assert admin_api.get("/api/admin/backups/umzug").json()["allowed"] is False
    assert admin_api.post("/api/admin/backups/export", {"password": PW}).status_code == 403
    assert _import(admin_api, b"x", confirm="IMPORTIEREN").status_code == 403
    assert paula.post("/api/admin/backups/export", {"password": PW}).status_code == 200


def test_large_file_only_for_import(admin_api):
    big = b"x" * (3 * 1024 * 1024)
    assert _import(admin_api, big).status_code == 400        # eingelesen, aber keine Umzugsdatei
    assert admin_api.c.post("/api/admin/backups/export", content=big,
                            headers={"X-KZ": "1"}).status_code == 413
