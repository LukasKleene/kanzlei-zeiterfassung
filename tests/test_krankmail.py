"""Krankmeldung per E-Mail: Datumserkennung, Zuordnung, Eintragen, Verlängern."""

from datetime import date
from email.message import EmailMessage

import pytest

from zeiterfassung.krankmail import mail_text, parse_period, process_message

FR = date(2026, 12, 11)   # Freitag
MI = date(2026, 12, 9)    # Mittwoch


@pytest.mark.parametrize("text,ref,expected", [
    ("Ich bin heute krank.", MI, (MI, MI)),
    ("Krankmeldung", MI, (MI, MI)),
    ("Bin krank bis Freitag", MI, (MI, date(2026, 12, 11))),
    ("bin bis einschließlich Freitag krank", MI, (MI, date(2026, 12, 11))),
    ("Ich bin vom 14.12. bis 18.12. krank", FR, (date(2026, 12, 14), date(2026, 12, 18))),
    ("krank 14.12.2026 - 16.12.2026", FR, (date(2026, 12, 14), date(2026, 12, 16))),
    ("AU vom 28.12. bis 4.1.", date(2026, 12, 28), (date(2026, 12, 28), date(2027, 1, 4))),
    ("Guten Morgen, ich bin bis Freitag krank", MI, (MI, FR)),
    ("Mir geht es seit heute Morgen schlecht, bin krank", MI, (MI, MI)),
    ("Ich bin morgen krank", MI, (date(2026, 12, 10), date(2026, 12, 10))),
    ("krankgeschrieben bis 15. Dezember", FR, (FR, date(2026, 12, 15))),
    ("bin bis nächsten Mittwoch krank", MI, (MI, date(2026, 12, 16))),
    ("bin bis Ende der Woche krank", MI, (MI, FR)),
    ("krank 14.12.-16.12.", FR, (date(2026, 12, 14), date(2026, 12, 16))),
    ("Ich bin heute und morgen krank", MI, (MI, date(2026, 12, 10))),
    ("Ich bin krank, ab 10.12. bis 11.12.", MI, (date(2026, 12, 10), date(2026, 12, 11))),
])
def test_parse_period(text, ref, expected):
    assert parse_period(text, ref) == expected


@pytest.mark.parametrize("text", [
    "Krank am 14.12. und 16.12.",          # zwei Daten ohne „bis“
    "krank seit 01.11.",                    # zu weit zurück
    "krank bis 30.06.2027",                 # zu lang
])
def test_parse_period_unclear(text):
    assert isinstance(parse_period(text, FR), str)


def test_mail_text_drops_quotes_and_html():
    m = EmailMessage()
    m.set_content("Bin bis Freitag krank.\n\n-----Ursprüngliche Nachricht-----\nVon: x\nkrank bis 30.12.")
    assert mail_text(m) == "Bin bis Freitag krank."
    h = EmailMessage()
    h.set_content("<p>Bin heute <b>krank</b></p><br>&nbsp;Gru&szlig;", subtype="html")
    assert "Bin heute  krank" in mail_text(h) and "Gruß" in mail_text(h)


def _mail(sender, body, subject="Krankmeldung", date_hdr="Wed, 09 Dec 2026 07:12:00 +0100",
          mid="<1@test>", auth=None):
    m = EmailMessage()
    m["From"] = sender
    m["To"] = "krank@kanzlei.de"
    m["Subject"] = subject
    m["Date"] = date_hdr
    m["Message-ID"] = mid
    if auth:
        m["Authentication-Results"] = auth
    m.set_content(body)
    return m.as_bytes()


@pytest.fixture
def setup(app, admin_api, make_user):
    api, uid = make_user("mia")
    _, pid = make_user("paul", role="partner")
    r = admin_api.get("/api/admin/users")
    me = next(u for u in r.json() if u["id"] == uid)
    r = admin_api.put(f"/api/admin/users/{uid}", {
        "display_name": "Mia", "email": "Mia@Kanzlei.de", "email_extra": "mia.privat@web.de, ",
        "role": "employee", "is_admin": False, "active": True, "tracking_start": me["tracking_start"]})
    assert r.status_code == 200, r.text
    assert r.json()["email_extra"] == "mia.privat@web.de"
    return app.state.db, uid, pid, api


def _absences(db, uid):
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT type_code, start_date, end_date, status FROM absences WHERE user_id = ? "
            "ORDER BY start_date", (uid,))]


def _notes(db, uid):
    with db.conn() as c:
        return [r["title"] for r in c.execute("SELECT title FROM notifications WHERE user_id = ?",
                                              (uid,))]


def test_enters_sick_leave_and_notifies(setup):
    db, uid, pid, api = setup
    with db.tx() as c:
        r = process_message(c, _mail("Mia <mia.privat@WEB.de>", "Hallo, ich bin bis Freitag krank. Gruß Mia"))
    assert r["status"] == "eingetragen"
    assert _absences(db, uid) == [{"type_code": "krank", "start_date": "2026-12-09",
                                   "end_date": "2026-12-11", "status": "genehmigt"}]
    assert any("Krankmeldung per E-Mail: Mia 09.12.2026–11.12.2026" in t for t in _notes(db, pid))
    assert any("ist eingetragen" in t for t in _notes(db, uid))
    # dieselbe Mail ein zweites Mal: nichts passiert
    with db.tx() as c:
        assert process_message(c, _mail("mia@kanzlei.de", "bin bis Freitag krank"))["status"] == "doppelt"
    # Verlängerung über das Wochenende hinweg
    with db.tx() as c:
        r = process_message(c, _mail("mia@kanzlei.de", "Leider noch bis Mittwoch krank.",
                                     date_hdr="Fri, 11 Dec 2026 16:00:00 +0100", mid="<2@test>"))
    assert r["status"] == "verlaengert"
    assert _absences(db, uid)[0]["end_date"] == "2026-12-16" and len(_absences(db, uid)) == 1
    # Partner sehen die Mails
    rows = setup[3].get("/api/krankmail/mails")
    assert rows.status_code == 403
    with db.conn() as c:
        assert c.execute("SELECT COUNT(*) FROM audit_log WHERE entity = 'abwesenheit'").fetchone()[0] == 2


def test_child_sick(setup):
    db, uid, *_ = setup
    with db.tx() as c:
        process_message(c, _mail("mia@kanzlei.de", "Mein Kind ist krank, ich bleibe heute zu Hause."))
    assert _absences(db, uid)[0]["type_code"] == "kind_krank"


def test_unknown_sender_and_spam(setup):
    db, uid, pid, _ = setup
    with db.tx() as c:
        r = process_message(c, _mail("fremd@example.com", "Ich bin heute krank"))
        assert r["status"] == "unbekannt"
        r2 = process_message(c, _mail("news@shop.de", "Tolle Angebote", subject="Newsletter", mid="<3@t>"))
        assert r2["status"] == "unbekannt"
    assert _absences(db, uid) == []
    titles = _notes(db, pid)
    assert sum("bitte prüfen" in t for t in titles) == 1      # Newsletter stört nicht


def test_failed_sender_check(setup):
    db, uid, *_ = setup
    with db.tx() as c:
        r = process_message(c, _mail("mia@kanzlei.de", "heute krank",
                                     auth="mx.anbieter.de; spf=fail smtp.mailfrom=kanzlei.de; dmarc=fail"))
    assert r["status"] == "unbekannt" and _absences(db, uid) == []


def test_unclear_date_goes_to_partners(setup):
    db, uid, pid, _ = setup
    with db.tx() as c:
        r = process_message(c, _mail("mia@kanzlei.de", "Krank am 10.12. und 14.12."))
    assert r["status"] == "unklar" and _absences(db, uid) == []
    assert any("bitte prüfen: Mia" in t for t in _notes(db, pid))


def test_settings_api(admin_api):
    r = admin_api.put("/api/krankmail/settings", {"aktiv": True, "server": "imap.example.de",
                                                    "benutzer": "krank@kanzlei.de"})
    assert r.status_code == 400                     # Passwort fehlt
    r = admin_api.put("/api/krankmail/settings", {"aktiv": True, "server": "imap.example.de",
                                                    "benutzer": "krank@kanzlei.de", "passwort": "geheim"})
    assert r.status_code == 200, r.text
    s = admin_api.get("/api/krankmail/settings").json()
    assert s["aktiv"] and s["passwort_gesetzt"] and "passwort" not in s
    # Passwort bleibt beim Speichern ohne Passwort erhalten
    admin_api.put("/api/krankmail/settings", {"aktiv": False, "server": "imap.example.de",
                                               "benutzer": "krank@kanzlei.de"})
    assert admin_api.get("/api/krankmail/settings").json()["passwort_gesetzt"]
    assert admin_api.get("/api/krankmail/mails").json() == []
    audit = admin_api.get("/api/admin/settings")
    assert "geheim" not in audit.text


class FakeImap:
    def __init__(self, mails):
        self.mails = mails

    def select(self, folder, readonly=False):
        assert readonly
        return "OK", [str(len(self.mails)).encode()]

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.mails)))]
        assert args[1] == "(BODY.PEEK[])"
        return "OK", [(b"1 (BODY[] {n}", self.mails[int(args[0]) - 1]), b")"]

    def logout(self):
        pass


def test_poll_once(setup, admin_api, monkeypatch):
    import zeiterfassung.krankmail as km
    db, uid, *_ = setup
    admin_api.put("/api/krankmail/settings", {"aktiv": True, "server": "imap.example.de",
                                               "benutzer": "krank@kanzlei.de", "passwort": "x"})
    with db.tx() as c:   # Einschalten liegt vor der Mail
        c.execute("UPDATE settings SET value = '2026-12-01T00:00:00Z' WHERE key = 'krankmail_aktiv_seit'")
    old = _mail("mia@kanzlei.de", "heute krank", date_hdr="Mon, 30 Nov 2026 07:00:00 +0100", mid="<alt@t>")
    new = _mail("mia@kanzlei.de", "heute krank", mid="<neu@t>")
    monkeypatch.setattr(km, "_connect", lambda s: FakeImap([old, new]))
    r = admin_api.post("/api/krankmail/abrufen")
    assert r.status_code == 200 and r.json()["neu"] == 1
    assert admin_api.post("/api/krankmail/abrufen").json()["neu"] == 0
    rows = admin_api.get("/api/krankmail/mails").json()
    assert [m["status"] for m in rows] == ["eingetragen"]
    assert _absences(db, uid)[0]["start_date"] == "2026-12-09"


def _settings(**kw):
    from zeiterfassung.krankmail import MailSettings
    d = dict(active=True, server="imap.example.de", port=993, user="krank@kanzlei.de",
             password="geheim", folder="INBOX", minutes=5)
    d.update(kw)
    return MailSettings(**d)


@pytest.mark.parametrize("exc,expected", [
    (__import__("socket").gaierror(11001, "getaddrinfo failed"), "nicht gefunden"),
    (TimeoutError("timed out"), "Firewall"),
    (ConnectionRefusedError(10061, "refused"), "Port 993"),
    (__import__("ssl").SSLError("wrong version number"), "Verschlüsselung"),
])
def test_connect_errors_are_explained(monkeypatch, exc, expected):
    import zeiterfassung.krankmail as km

    def boom(s):
        raise exc
    monkeypatch.setattr(km, "_open", boom)
    with pytest.raises(km.MailError, match=expected):
        km.test_connection(_settings())


class LoginImap(FakeImap):
    def __init__(self, ok=True):
        super().__init__([])
        self.ok, self.auth = ok, None

    def login(self, user, pw):
        pw.encode("ascii")                       # wie imaplib: nur ASCII
        if not self.ok:
            raise __import__("imaplib").IMAP4.error("[AUTHENTICATIONFAILED] Invalid credentials")
        return "OK", []

    def authenticate(self, mech, cb):
        self.auth = (mech, cb(None))
        return "OK", []


def test_login_errors_and_umlaut_password(monkeypatch):
    import zeiterfassung.krankmail as km
    monkeypatch.setattr(km, "_open", lambda s: LoginImap(ok=False))
    with pytest.raises(km.MailError, match="Anmeldung abgelehnt"):
        km.test_connection(_settings())
    fake = LoginImap()
    monkeypatch.setattr(km, "_open", lambda s: fake)
    assert "Verbindung in Ordnung" in km.test_connection(_settings(password="Kanzlei§Grün"))
    assert fake.auth == ("PLAIN", "\0krank@kanzlei.de\0Kanzlei§Grün".encode())


def test_wrong_folder(monkeypatch):
    import zeiterfassung.krankmail as km

    class NoFolder(LoginImap):
        def select(self, folder, readonly=False):
            return "NO", [b"Mailbox does not exist"]
    monkeypatch.setattr(km, "_open", lambda s: NoFolder())
    with pytest.raises(km.MailError, match="INBOX"):
        km.test_connection(_settings(folder="Posteingang"))


# ------------------------------------------------------------- Signatur (14.12.2026)
def _pending(db):
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM sick_mails ORDER BY id")]


def test_signature_suggests_and_partner_confirms(setup, app, make_user):
    db, uid, pid, mia_api = setup
    body = ("Hallo zusammen,\nich bin vom 14.12. bis 16.12. krank.\n\nViele Grüße\nMia\n\n-- \n"
            "Mia Tester\nRechtsanwaltsfachangestellte\nTel. 0521 123456")
    with db.tx() as c:
        c.execute("UPDATE users SET display_name = 'Mia Tester' WHERE id = ?", (uid,))
        r = process_message(c, _mail("handy123@gmx.de", body, date_hdr="Fri, 11 Dec 2026 07:00:00 +0100"))
    assert r["status"] == "unklar" and r["suggested_user_id"] == uid
    assert r["period_start"] == "2026-12-14" and r["period_end"] == "2026-12-16"
    assert "Tel. 0521" in r["body"]                        # Signatur bleibt zum Prüfen sichtbar
    assert _absences(db, uid) == []                         # nichts ohne Bestätigung
    assert any("Krankmeldung bestätigen: Mia Tester" in t for t in _notes(db, pid))

    # Mitarbeitende dürfen nicht bestätigen
    assert mia_api.post(f"/api/krankmail/mails/{r['id']}/bestaetigen", {"merken": True}).status_code == 403
    papi, _ = make_user("petra", role="partner")
    rows = papi.get("/api/krankmail/mails").json()
    assert rows[0]["offen"] and rows[0]["suggested_name"] == "Mia Tester"
    res = papi.post(f"/api/krankmail/mails/{r['id']}/bestaetigen", {"merken": True})
    assert res.status_code == 200, res.text
    assert _absences(db, uid)[0]["start_date"] == "2026-12-14"
    assert "bestätigt von Petra" in res.json()["note"]
    with db.conn() as c:
        assert "handy123@gmx.de" in c.execute("SELECT email_extra FROM users WHERE id = ?", (uid,)).fetchone()[0]
    # zweites Mal geht nicht; nächste Mail von der Adresse wird direkt eingetragen
    assert papi.post(f"/api/krankmail/mails/{r['id']}/bestaetigen", {"merken": True}).status_code == 400
    with db.tx() as c:
        assert process_message(c, _mail("handy123@gmx.de", "heute krank", mid="<n2@t>"))["status"] == "eingetragen"


def test_signature_first_name_only_if_unique(setup, make_user):
    db, uid, pid, _ = setup
    with db.tx() as c:
        c.execute("UPDATE users SET display_name = 'Mia Tester' WHERE id = ?", (uid,))
        r = process_message(c, _mail("x@gmx.de", "Bin heute krank.\nLG Mia"))
    assert r["suggested_user_id"] == uid
    make_user("mia2")
    with db.tx() as c:
        c.execute("UPDATE users SET display_name = 'Mia Zweite' WHERE username = 'mia2'")
        r = process_message(c, _mail("x@gmx.de", "Bin heute krank.\nLG Mia", mid="<z@t>"))
    assert r["status"] == "unbekannt" and not r.get("suggested_user_id")
    # Name mitten im Text (nicht in der Grußzeile) reicht als Vorname nicht
    with db.tx() as c:
        r = process_message(c, _mail("y@gmx.de", "Mia hat mir gesagt, sie ist heute krank, sie meldet sich später selbst bei Ihnen.\nGruß", mid="<y@t>"))
    assert not r.get("suggested_user_id")


def test_signature_from_display_name_and_dismiss(setup, admin_api):
    db, uid, *_ = setup
    with db.tx() as c:
        c.execute("UPDATE users SET display_name = 'Mia Tester' WHERE id = ?", (uid,))
        r = process_message(c, _mail("Tester, Mia <mt@web.de>", "heute krank"))
    assert r["suggested_user_id"] == uid
    assert admin_api.post(f"/api/krankmail/mails/{r['id']}/erledigt").status_code == 200
    assert _pending(db)[-1]["status"] == "ignoriert"


def test_testdaten_loeschen_with_sick_mails(setup, make_user):
    db, uid, *_ = setup
    papi, _ = make_user("petra", role="partner")
    with db.tx() as c:
        process_message(c, _mail("mia@kanzlei.de", "heute krank"))
    r = papi.post("/api/admin/testdaten-loeschen",
                       {"confirm": "TESTDATEN LÖSCHEN", "start": "2026-12-07"})
    assert r.status_code == 200, r.text
    assert _pending(db) == [] and _absences(db, uid) == []
