"""Krankmeldungen an die Lohnbuchhaltung, Nachbearbeiten, Benachrichtigungen erledigen."""

import pytest

from tests.test_krankmail import _absences, _mail, _notes, setup  # noqa: F401 – Fixture
from zeiterfassung.krankmail import process_message


class FakeSmtp:
    sent = []

    def login(self, user, pw):
        self.user = user

    def send_message(self, msg):
        FakeSmtp.sent.append(msg)

    def quit(self):
        pass


@pytest.fixture
def smtp(monkeypatch):
    import zeiterfassung.lohnmail as lm
    FakeSmtp.sent = []
    monkeypatch.setattr(lm, "_open", lambda s: FakeSmtp())
    return FakeSmtp


@pytest.fixture
def partner_api(make_user):
    api, pid = make_user("petra", role="partner")
    return api


def _configure(admin_api):
    r = admin_api.put("/api/krankmail/settings", {"aktiv": False, "server": "imap.example.de",
                                                   "benutzer": "krank@kanzlei.de", "passwort": "pw"})
    assert r.status_code == 200
    r = admin_api.put("/api/lohn/settings", {"empfaenger": "lohn@stb.de", "server": "smtp.example.de",
                                              "port": 587})
    assert r.status_code == 200, r.text


def test_report_flow(setup, admin_api, partner_api, smtp):
    db, uid, pid, mia_api = setup
    _configure(admin_api)
    with db.tx() as c:
        r = process_message(c, _mail("mia@kanzlei.de", "Bin bis Freitag krank"))
    aid = r["absence_id"]
    assert any("Krankmeldung per E-Mail: Mia" in t for t in _notes(db, pid))
    # Mitarbeitende haben keinen Zugriff
    assert mia_api.get("/api/lohn/krankmeldungen?jahr=2026").status_code == 403
    lst = partner_api.get("/api/lohn/krankmeldungen?jahr=2026").json()
    assert [(x["absence_id"], x["state"], x["days"]) for x in lst] == [(aid, "offen", 3)]
    d = partner_api.get(f"/api/lohn/entwurf/{aid}").json()
    assert d["to"] == "lohn@stb.de" and d["kind"] == "meldung"
    assert "Mia" in d["subject"] and "09.12.2026 bis 11.12.2026" in d["body"]
    assert "Arbeitstage: 3" in d["body"]
    r = partner_api.post("/api/lohn/senden", {"absence_id": aid, "to": d["to"], "cc": "",
                                              "subject": d["subject"], "body": d["body"] + "\nAU folgt."})
    assert r.status_code == 200, r.text
    m = smtp.sent[-1]
    assert m["To"] == "lohn@stb.de" and m["From"] == "krank@kanzlei.de"   # Zugang vom Abruf
    assert "AU folgt." in m.get_content()
    assert partner_api.get("/api/lohn/krankmeldungen?jahr=2026").json()[0]["state"] == "gemeldet"
    # Hinweis „an Lohnbuchhaltung melden“ ist bei allen Partnern weg
    assert not any("Krankmeldung per E-Mail: Mia" in t for t in _notes(db, pid))

    # Nachbearbeiten: Zeitraum ändern → „geändert seit Meldung“, Entwurf = Änderung
    mails = partner_api.get("/api/krankmail/mails").json()
    r = partner_api.post(f"/api/krankmail/mails/{mails[0]['id']}/bearbeiten",
                         {"user_id": uid, "type_code": "krank", "start_date": "2026-12-09",
                          "end_date": "2026-12-15"})
    assert r.status_code == 200, r.text
    assert _absences(db, uid)[0]["end_date"] == "2026-12-15"
    assert partner_api.get("/api/lohn/krankmeldungen?jahr=2026").json()[0]["state"] == "geaendert"
    d = partner_api.get(f"/api/lohn/entwurf/{aid}").json()
    assert d["kind"] == "aenderung" and "Bisher gemeldet: 09.12.2026 bis 11.12.2026" in d["body"]
    assert any("angepasst" in t for t in _notes(db, uid))

    # Zurücknehmen → Storno vorbereiten
    r = partner_api.post(f"/api/krankmail/mails/{mails[0]['id']}/zuruecknehmen")
    assert r.status_code == 200, r.text
    assert _absences(db, uid)[0]["status"] == "storniert"
    x = partner_api.get("/api/lohn/krankmeldungen?jahr=2026").json()[0]
    assert x["state"] == "storniert"
    assert partner_api.get(f"/api/lohn/entwurf/{aid}").json()["kind"] == "storno"
    assert partner_api.post("/api/lohn/als-gemeldet", {"absence_id": aid}).status_code == 200
    assert partner_api.get("/api/lohn/krankmeldungen?jahr=2026").json()[0]["state"] == "erledigt"

    # Zurückgenommene Mail lässt sich wieder (neu) eintragen
    r = partner_api.post(f"/api/krankmail/mails/{mails[0]['id']}/bearbeiten",
                         {"user_id": uid, "type_code": "kind_krank", "start_date": "2026-12-09",
                          "end_date": "2026-12-09"})
    assert r.status_code == 200, r.text
    assert [a["type_code"] for a in _absences(db, uid) if a["status"] == "genehmigt"] == ["kind_krank"]


def test_reassign_person_and_notifications_resolved(setup, partner_api, make_user):
    db, uid, pid, _ = setup
    _, jid = make_user("jonas")
    with db.tx() as c:
        r = process_message(c, _mail("fremd@gmx.de", "Ich bin heute krank"))
    mid = r["id"]
    assert any("bitte prüfen" in t for t in _notes(db, pid))
    # „von Hand eintragen“ (Partner) räumt die Bitte bei allen Partnern ab
    r = partner_api.post(f"/api/krankmail/mails/{mid}/bearbeiten",
                         {"user_id": uid, "type_code": "krank", "start_date": "2026-12-09",
                          "end_date": "2026-12-09", "merken": True})
    assert r.status_code == 200, r.text
    assert not any("bitte prüfen" in t for t in _notes(db, pid))
    # falsche Person → umhängen
    r = partner_api.post(f"/api/krankmail/mails/{mid}/bearbeiten",
                         {"user_id": jid, "type_code": "krank", "start_date": "2026-12-09",
                          "end_date": "2026-12-10"})
    assert r.status_code == 200, r.text
    assert _absences(db, uid) == [] and _absences(db, jid)[0]["end_date"] == "2026-12-10"
    assert any("falsch zugeordnete" in t for t in _notes(db, uid))


def test_admin_cannot_create_from_unconfirmed(setup, admin_api):
    db, uid, *_ = setup
    with db.tx() as c:
        r = process_message(c, _mail("fremd@gmx.de", "Ich bin heute krank"))
    r = admin_api.post(f"/api/krankmail/mails/{r['id']}/bearbeiten",
                       {"user_id": uid, "type_code": "krank", "start_date": "2026-12-09",
                        "end_date": "2026-12-09"})
    assert r.status_code == 403


def test_signature_confirm_resolves_for_all(setup, partner_api):
    db, uid, pid, _ = setup
    with db.tx() as c:
        c.execute("UPDATE users SET display_name = 'Mia Tester' WHERE id = ?", (uid,))
        r = process_message(c, _mail("x@gmx.de", "Bin heute krank.\nLG Mia Tester"))
    assert any("bestätigen" in t for t in _notes(db, pid))
    assert partner_api.post(f"/api/krankmail/mails/{r['id']}/bestaetigen", {"merken": False}).status_code == 200
    assert not any("bestätigen" in t for t in _notes(db, pid))


def test_settings_validation_and_send_errors(admin_api, setup, monkeypatch):
    import socket

    import zeiterfassung.lohnmail as lm
    assert admin_api.put("/api/lohn/settings", {"empfaenger": "kein-mail"}).status_code == 400
    _configure(admin_api)
    s = admin_api.get("/api/lohn/settings").json()
    assert s["empfaenger"] == "lohn@stb.de" and s["abruf_benutzer"] == "krank@kanzlei.de"

    def boom(s):
        raise socket.gaierror(11001, "getaddrinfo failed")
    monkeypatch.setattr(lm, "_open", boom)
    r = admin_api.post("/api/lohn/test")
    assert r.status_code == 400 and "nicht gefunden" in r.json()["detail"]


def test_umlaut_password_and_auth_error(monkeypatch):
    import smtplib

    import zeiterfassung.lohnmail as lm

    class S:
        def __init__(self):
            self.auth_args = None

        def ehlo_or_helo_if_needed(self):
            pass

        def auth(self, mech, obj, initial_response_ok=True):
            self.auth_args = (mech, obj().encode("ascii"))   # wie smtplib: .encode('ascii')
            return 235, b"ok"

        def login(self, u, p):
            raise smtplib.SMTPAuthenticationError(535, b"bad credentials")

        def send_message(self, m):
            pass

        def quit(self):
            pass
    fake = S()
    monkeypatch.setattr(lm, "_open", lambda s: fake)
    lm.send(lm.SmtpSettings("x", 587, "k@k.de", "Grün§", "k@k.de"), ["a@b.de"], [], "t", "b")
    assert fake.auth_args == ("PLAIN", "\0k@k.de\0Grün§".encode())
    with pytest.raises(lm.SendError, match="Anmeldung am Mailserver abgelehnt"):
        lm.send(lm.SmtpSettings("x", 587, "k@k.de", "falsch", "k@k.de"), ["a@b.de"], [], "t", "b")


def test_templates(setup, admin_api, partner_api, smtp):
    from zeiterfassung.lohnvorlage import DEFAULTS

    db, uid, pid, mia_api = setup
    _configure(admin_api)
    assert mia_api.get("/api/lohn/vorlagen").status_code == 403
    assert mia_api.put("/api/lohn/vorlagen", {}).status_code == 403
    assert partner_api.get("/api/lohn/vorlagen").json()["vorlagen"] == DEFAULTS

    with db.tx() as c:
        c.execute("UPDATE users SET display_name = 'Mia {Art}' WHERE id = ?", (uid,))
        aid = process_message(c, _mail("mia@kanzlei.de", "Bin bis Freitag krank"))["absence_id"]
    new = {"meldung": {"betreff": "AU {name}", "text": "Hallo,\n{Von}–{Bis}, {Arbeitstage} Tage\n{Bearbeitet von}"}}
    assert partner_api.put("/api/lohn/vorlagen", new).status_code == 200
    d = partner_api.get(f"/api/lohn/entwurf/{aid}").json()
    # Werte mit Klammern werden nicht noch einmal ersetzt
    assert d["subject"] == "AU Mia {Art}"
    assert d["body"].startswith("Hallo,\n09.12.2026–11.12.2026, 3 Tage\n") and "{" not in d["body"]
    # andere Arten bleiben beim Standard, Änderung steht im Protokoll
    assert partner_api.get("/api/lohn/vorlagen").json()["vorlagen"]["storno"] == DEFAULTS["storno"]
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM audit_log WHERE new_json LIKE '%lohn_vorlage_meldung%'"
                         ).fetchone()[0] == 1

    for bad in ("{Nmae}", "{Name", "Name}"):
        r = partner_api.put("/api/lohn/vorlagen", {"storno": {"betreff": bad, "text": ""}})
        assert r.status_code == 400 and "Platzhalter" in r.json()["detail"]
    assert partner_api.put("/api/lohn/vorlagen", {"sonst": {}}).status_code == 422

    # Leer = Standardtext
    assert partner_api.put("/api/lohn/vorlagen", {"meldung": {}}).status_code == 200
    assert partner_api.get("/api/lohn/vorlagen").json()["vorlagen"] == DEFAULTS


def test_resend_keeps_kind(setup, admin_api, partner_api):
    db, uid, pid, _ = setup
    with db.tx() as c:
        aid = process_message(c, _mail("mia@kanzlei.de", "Bin bis Freitag krank"))["absence_id"]
    draft = lambda: partner_api.get(f"/api/lohn/entwurf/{aid}").json()   # noqa: E731
    mark = lambda: partner_api.post("/api/lohn/als-gemeldet", {"absence_id": aid})   # noqa: E731
    mark()
    assert draft()["kind"] == "meldung"
    with db.tx() as c:
        c.execute("UPDATE absences SET end_date = '2026-12-15' WHERE id = ?", (aid,))
    mark()
    d = draft()
    assert d["kind"] == "aenderung" and "Bisher gemeldet: 09.12.2026 bis 11.12.2026" in d["body"]
    with db.tx() as c:
        c.execute("UPDATE absences SET status = 'storniert' WHERE id = ?", (aid,))
    mark()
    assert draft()["kind"] == "storno"
    mark()
    assert partner_api.get("/api/lohn/krankmeldungen?jahr=2026").json()[0]["state"] == "erledigt"
