"""Schutz vor Missbrauch: Anmeldung, Rechte, Postfach-Zugänge, Sicherungen, Installation."""
import re
import sqlite3
import ssl
import time
from email.message import EmailMessage
from pathlib import Path

import pytest

from conftest import Api
from zeiterfassung import krankmail as km, lohnmail as lm
from zeiterfassung.security import Throttle, password_problem

IMAP = {"aktiv": True, "server": "imap.example.de", "port": 993, "benutzer": "krank@kanzlei.de",
        "passwort": "geheim-imap", "ordner": "INBOX", "minuten": 5}
SMTP = {"empfaenger": "lohn@stb.de", "server": "smtp.example.de", "port": 587}


def _login(app, name, pw):
    return Api(app).c.post("/api/auth/login", json={"username": name, "password": pw}).status_code


def _put_user(admin_api, uid, **kw):
    u = next(x for x in admin_api.get("/api/admin/users").json() if x["id"] == uid)
    return admin_api.put(f"/api/admin/users/{uid}", {k: u[k] for k in (
        "display_name", "role", "is_admin", "active", "tracking_start")} | kw)


# ------------------------------------------------------------------ Anmeldung
def test_lock_does_not_reveal_accounts(app, make_user):
    make_user()
    known = [_login(app, "mia", "falsch") for _ in range(6)]
    unknown = [_login(app, "gibtsnicht", "falsch") for _ in range(6)]
    assert known == unknown == [401] * 5 + [429]
    assert _login(app, "mia", "Mein-Passwort-1") == 429      # gesperrt, auch mit richtigem Passwort


def test_many_failures_block_the_computer(app, make_user):
    make_user()
    for i in range(50):
        app.state.login_by_ip.fail("testclient")
    assert _login(app, "mia", "Mein-Passwort-1") == 429


def test_throttle_expires_and_stays_small(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("zeiterfassung.security.time.monotonic", lambda: now[0])
    t = Throttle(limit=2, minutes=1)
    t.fail("a"); t.fail("a")
    assert t.blocked("a") and not t.blocked("b")
    now[0] += 61
    assert not t.blocked("a")
    t.MAX_KEYS = 10
    for i in range(50):
        t.fail(str(i))
    assert len(t._seen) <= 10


def test_old_password_cannot_be_guessed(make_user):
    mia, _ = make_user()
    body = {"old_password": "falsch", "new_password": "Ganz-Neues-Wort-7"}
    assert [mia.post("/api/me/password", body).status_code for _ in range(6)] == [400] * 5 + [429]


def test_password_rules():
    assert password_problem("aaaaaaaaaaaa") and password_problem("Passwort1234")
    assert password_problem("xx-schmidt-99", "Schmidt")
    assert password_problem("Regen-Lampe-42", "Schmidt") is None


def test_first_password_file_is_removed(admin_api, tmp_path):
    assert not (tmp_path / "ERSTES-ADMIN-PASSWORT.txt").exists()


# ------------------------------------------------------------------ Server
def test_api_description_not_public(app):
    c = Api(app).c
    assert c.get("/api/docs").status_code == 404
    assert c.get("/api/openapi.json").status_code == 404
    csp = c.get("/").headers["content-security-policy"]
    assert "base-uri 'none'" in csp and "object-src 'none'" in csp


def test_huge_requests_rejected(app):
    c = Api(app).c
    r = c.post("/api/auth/login", content=b"x" * (2 * 1024 * 1024 + 1))
    assert r.status_code == 413 and r.headers["x-frame-options"] == "DENY"
    assert c.post("/api/auth/login", content=iter([b"x"])).status_code == 411


def test_every_data_route_needs_login(app):
    """Jede Adresse unter /api verlangt eine Anmeldung, außer den bewusst offenen."""
    public = {"/api/health", "/api/auth/login", "/api/tray/version", "/api/tray/datei/{name}",
              "/api/tray/paket.zip"}
    schema = __import__("fastapi.openapi.utils", fromlist=["x"]).get_openapi(
        title="x", version="1", routes=app.routes)
    c, n = Api(app).c, 0
    for path, ops in schema["paths"].items():
        if path in public:
            continue
        for method in ops:
            r = c.request(method, re.sub(r"\{[^}]+\}", "1", path), headers={"X-KZ": "1"})
            assert r.status_code == 401, (method, path, r.status_code)
            n += 1
    assert n > 80


# ------------------------------------------------------------------ Partnerrechte
def test_office_cannot_take_over_partner_accounts(app, admin_api, make_user):
    # Einrichtung: Es gibt noch keinen Partner mit Verwaltungsrecht
    paula, paula_id = make_user("paula", role="partner")
    assert admin_api.post(f"/api/admin/users/{paula_id}/password-reset").status_code == 200
    _, max_id = make_user("max", role="partner")
    app_titles = lambda api: [n["title"] for n in api.get("/api/notifications").json()["items"]]  # noqa: E731
    peter, peter_id = make_user("peter", role="partner")
    assert _put_user(admin_api, peter_id, is_admin=True).status_code == 200
    # Jetzt gibt es ihn: Verwaltung ohne Partnerrolle darf nicht mehr
    assert admin_api.post(f"/api/admin/users/{max_id}/password-reset").status_code == 403
    assert admin_api.post("/api/admin/users", {"username": "neu", "display_name": "Neu",
                                               "role": "partner"}).status_code == 403
    me = admin_api.get("/api/me").json()["user"]["id"]
    assert _put_user(admin_api, me, role="partner").status_code == 403
    assert admin_api.get("/api/audit").status_code == 403
    # Übrige Pflege bleibt möglich, der Partner darf alles
    assert _put_user(admin_api, max_id, display_name="Max M.").status_code == 200
    assert peter.post(f"/api/admin/users/{max_id}/password-reset").status_code == 200
    _, mia_id = make_user("mia")
    assert admin_api.post(f"/api/admin/users/{mia_id}/password-reset").status_code == 200
    admin2 = _put_user(peter, mia_id, role="partner")
    assert admin2.status_code == 200
    assert not any("Partnerrechte" in t for t in app_titles(peter))


def test_partners_hear_about_exception(admin_api, make_user):
    paula, _ = make_user("paula", role="partner")
    _, max_id = make_user("max", role="partner")
    admin_api.post(f"/api/admin/users/{max_id}/password-reset")
    titles = [n["title"] for n in paula.get("/api/notifications").json()["items"]]
    assert any("Partnerkonto angelegt: Max" in t for t in titles)
    assert any("Passwort von Max zurückgesetzt" in t for t in titles)


# ------------------------------------------------------------------ Postfächer
def test_stored_password_not_sent_to_other_server(admin_api):
    assert admin_api.put("/api/krankmail/settings", IMAP).status_code == 200
    other = IMAP | {"server": "fremd.example.com", "passwort": None}
    assert admin_api.put("/api/krankmail/settings", other).status_code == 400
    assert admin_api.put("/api/krankmail/settings", IMAP | {"passwort": None}).status_code == 200
    assert admin_api.put("/api/krankmail/settings", other | {"passwort": "neu"}).status_code == 200


def test_payroll_server_must_match_credentials(admin_api):
    admin_api.put("/api/krankmail/settings", IMAP)
    put = lambda **kw: admin_api.put("/api/lohn/settings", SMTP | kw).status_code   # noqa: E731
    assert put() == 200                                             # gleicher Anbieter
    assert put(server="smtp.fremd.com") == 400
    assert put(server="smtp.fremd.com", benutzer="u@fremd.com", passwort="p") == 200
    assert put(server="smtp.boese.com", benutzer="u@fremd.com") == 400
    assert put(server="smtp.fremd.com") == 400                      # zurück auf das Abruf-Postfach


def test_imap_checks_certificate(monkeypatch):
    seen = []

    class Fake:
        def __init__(self, *a, ssl_context=None, **kw):
            seen.append(ssl_context)

        def starttls(self, ssl_context=None):
            seen.append(ssl_context)

    monkeypatch.setattr(km.imaplib, "IMAP4_SSL", Fake)
    monkeypatch.setattr(km.imaplib, "IMAP4", Fake)
    d = dict(active=True, server="x.de", user="u", password="p", folder="INBOX", minutes=5)
    km._open(km.MailSettings(port=993, **d))
    km._open(km.MailSettings(port=143, **d))
    for ctx in (seen[0], seen[-1]):
        assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname


def test_no_unencrypted_sending(monkeypatch):
    class Plain:
        def __init__(self, *a, **kw): pass
        def ehlo(self): pass
        def has_extn(self, x): return False
        def quit(self): pass
    monkeypatch.setattr(lm.smtplib, "SMTP", Plain)
    with pytest.raises(lm.SendError, match="Verschlüsselung"):
        lm._open(lm.SmtpSettings("x.de", 25, "u", "p", "a@b.de"))


@pytest.mark.parametrize("evil", ["<script" * 60_000, "<" * 400_000, "<style>" * 60_000,
                                  "am schrieb" * 40_000, "<a" * 200_000])
def test_malicious_mail_does_not_block_server(evil):
    m = EmailMessage()
    m.set_content(evil, subtype="html")
    t = time.monotonic()
    km.mail_text(m)
    assert time.monotonic() - t < 5


def test_html_mail_still_readable():
    m = EmailMessage()
    m.set_content("<html><STYLE>p{color:red}</STYLE><p>Ich bin heute krank.</p>"
                  "<script>x()</script><p>Mia</p></html>", subtype="html")
    text = km.mail_text(m)
    assert "Ich bin heute krank." in text and "Mia" in text and "color" not in text and "x()" not in text


# ------------------------------------------------------------------ Sicherungen
def test_backup_without_passwords_and_sessions(app, admin_api, make_user):
    paula, _ = make_user("paula", role="partner")
    admin_api.put("/api/krankmail/settings", IMAP)
    p = app.state.backups.backup_now("manuell")
    assert b"geheim-imap" not in p.read_bytes()
    c = sqlite3.connect(p)
    assert c.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0
    c.close()
    r = admin_api.post("/api/admin/backups/restore", {"name": p.name, "confirm": "WIEDERHERSTELLEN"})
    assert r.status_code == 200, r.text
    # Laufender Server: Anmeldung und Postfach funktionieren danach weiter
    assert admin_api.get("/api/krankmail/settings").json()["passwort_gesetzt"] is True
    assert any("Datensicherung wiederhergestellt" in n["title"]
               for n in paula.get("/api/notifications").json()["items"])


def test_session_never_moves_to_other_person(app, admin_api, make_user):
    mia, mia_id = make_user()
    p = app.state.backups.backup_now("manuell")
    c = sqlite3.connect(p)      # in der Sicherung gehört die Nummer einer anderen Person
    c.create_function("username_key", 1, lambda s: s, deterministic=True)
    c.execute("UPDATE users SET username = 'tom', created_at = '2020-01-01T00:00:00+00:00' WHERE id = ?",
              (mia_id,))
    c.commit()
    c.close()
    app.state.backups.restore(p.name)
    assert mia.get("/api/me").status_code == 401
    assert admin_api.get("/api/me").status_code == 200


# ------------------------------------------------------------------ Installation
def test_installer_locks_program_folder():
    s = (Path(__file__).parent.parent / "deploy/windows/installieren.ps1").read_text("utf-8-sig")
    lock = s.index("icacls.exe $Ziel /inheritance:r")
    assert lock < s.index('Copy-Item -Recurse -Force "$Quelle\\zeiterfassung"')
    assert "*S-1-5-32-545:(OI)(CI)RX" in s[lock:lock + 200]
