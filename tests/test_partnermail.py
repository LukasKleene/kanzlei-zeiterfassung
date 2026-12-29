"""E-Mail an Partner: je Partner und Ereignis aus, sofort oder täglich gesammelt."""
from datetime import datetime, timedelta

import pytest

from zeiterfassung import lohnmail as lm
from zeiterfassung.config import TZ
from zeiterfassung.lohnmail import SendError
from zeiterfassung.notify import notify, resolve
from zeiterfassung.partnermail import send_due

URL = "/api/admin/partnermail"


class FakeSmtp:
    sent: list = []
    refuse: set = set()

    def login(self, user, pw):
        pass

    def send_message(self, msg):
        if msg["To"] in self.refuse:
            raise SendError("abgelehnt")
        self.sent.append(msg)

    def quit(self):
        pass


@pytest.fixture
def smtp(monkeypatch, admin_api):
    FakeSmtp.sent, FakeSmtp.refuse = [], set()
    monkeypatch.setattr(lm, "_open", lambda s: FakeSmtp())
    r = admin_api.put("/api/lohn/settings", {"server": "smtp.example.de", "port": 587,
                                             "benutzer": "post@kanzlei.de", "passwort": "pw"})
    assert r.status_code == 200, r.text
    return FakeSmtp


def _set(admin_api, uid, time="08:00", email="petra@kanzlei.de", names=False, **modes):
    r = admin_api.put(f"{URL}/{uid}", {"email": email, "modes": modes, "daily_time": time,
                                       "with_names": names})
    assert r.status_code == 200, r.text


def _tell(db, uid, kind="antrag_neu", title="Neuer Antrag: Mia – Urlaub 04.01.", ref=None):
    with db.tx() as c:
        notify(c, [uid], kind=kind, title=title, body="geheime Bemerkung", ref=ref)


def _at(hour, days=0):
    return datetime.now(TZ).replace(hour=hour, minute=0, second=0, microsecond=0) + timedelta(days=days)


def test_real_request_reaches_only_the_chosen_partner(app, admin_api, make_user, smtp):
    _, petra = make_user("petra", role="partner")
    _, paul = make_user("paul", role="partner")
    mia, _ = make_user("mia")
    _set(admin_api, petra, antrag="sofort")
    day = datetime.now(TZ).date() + timedelta(days=60)
    day += timedelta(days=(7 - day.weekday()) % 7)
    r = mia.post("/api/absences", {"type_code": "urlaub", "start_date": day.isoformat(),
                                   "end_date": (day + timedelta(days=4)).isoformat()})
    assert r.status_code == 200, r.text
    assert send_due(app.state.db) is None
    assert [m["To"] for m in smtp.sent] == ["petra@kanzlei.de"]
    m = smtp.sent[0]
    assert m["From"] == "post@kanzlei.de"
    assert "Neuer Antrag" in m["Subject"] and "Mia" not in m["Subject"] + m.get_content()
    send_due(app.state.db)
    assert len(smtp.sent) == 1          # nur einmal


def test_names_only_if_wanted_and_never_for_sickness(app, admin_api, make_user, smtp):
    _, uid = make_user("petra", role="partner")
    _set(admin_api, uid, names=True, antrag="sofort", krank="sofort", storno="sofort")
    db = app.state.db
    _tell(db, uid)
    _tell(db, uid, "krankmeldung", "Krankmeldung: Jonas 04.01.")
    _tell(db, uid, "storniert", "Krankheit 04.01. von Jonas storniert")
    send_due(db)
    text = smtp.sent[0].get_content()
    assert "Mia – Urlaub" in text and "Neue Krankmeldung" in text
    assert "Jonas" not in text and "geheime Bemerkung" not in text
    assert "Mia" not in smtp.sent[0]["Subject"]


def test_daily_digest(app, admin_api, make_user, smtp):
    _, uid = make_user("petra", role="partner")
    _set(admin_api, uid, time="08:00", antrag="taeglich", korrektur="sofort")
    db = app.state.db
    _tell(db, uid, ref="absence:1")
    _tell(db, uid, ref="absence:2")
    _tell(db, uid, ref="absence:3")
    _tell(db, uid, "vergessen", "Mia: Ende nachgetragen")      # nicht gewählt
    with db.tx() as c:
        resolve(c, "absence:3")                               # vorher erledigt
    send_due(db, _at(7, 1))
    assert smtp.sent == []
    send_due(db, _at(9, 1))
    assert len(smtp.sent) == 1 and "(2×)" in smtp.sent[0].get_content()
    _tell(db, uid)                      # nach der Sammelmail: erst am nächsten Tag
    send_due(db, _at(10, 1))
    assert len(smtp.sent) == 1
    send_due(db, _at(9, 2))
    assert len(smtp.sent) == 2


def test_empty_digest_counts_as_done(app, admin_api, make_user, smtp):
    _, uid = make_user("petra", role="partner")
    _set(admin_api, uid, antrag="taeglich")
    db = app.state.db
    send_due(db, _at(9, 1))
    _tell(db, uid)
    send_due(db, _at(15, 1))
    assert smtp.sent == []


def test_read_or_switched_off_is_not_sent(app, admin_api, make_user, smtp):
    api, uid = make_user("petra", role="partner")
    db = app.state.db
    _tell(db, uid)                      # vor dem Einschalten
    _set(admin_api, uid, antrag="sofort")
    send_due(db)
    _tell(db, uid)
    with db.tx() as c:
        c.execute("UPDATE notifications SET read_at = created_at WHERE user_id = ?", (uid,))
    send_due(db)
    _tell(db, uid)
    _set(admin_api, uid, antrag="aus")
    send_due(db)
    assert smtp.sent == []


def test_failure_is_shown_and_retried(app, admin_api, make_user, smtp):
    _, petra = make_user("petra", role="partner")
    _, paul = make_user("paul", role="partner")
    _set(admin_api, petra, antrag="sofort")
    _set(admin_api, paul, email="paul@kanzlei.de", antrag="sofort")
    db = app.state.db
    _tell(db, petra)
    _tell(db, paul)
    smtp.refuse = {"petra@kanzlei.de"}
    assert "Petra" in send_due(db)
    assert [m["To"] for m in smtp.sent] == ["paul@kanzlei.de"]      # Paul trotzdem
    assert "Petra" in admin_api.get(URL).json()["last_error"]
    smtp.refuse = set()
    assert send_due(db) is None
    assert [m["To"] for m in smtp.sent] == ["paul@kanzlei.de", "petra@kanzlei.de"]
    assert admin_api.get(URL).json()["last_error"] == ""


def test_settings_api(app, admin_api, make_user, smtp):
    petra, uid = make_user("petra", role="partner")
    mia, mid = make_user("mia")
    for api in (petra, mia):            # nur Verwaltung
        assert api.get(URL).status_code == 403
        assert api.put(f"{URL}/{uid}", {"modes": {}}).status_code == 403
        assert api.post(f"{URL}/{uid}/test").status_code == 403
    d = admin_api.get(URL).json()
    assert d["smtp_ready"] and set(d["partners"][0]["modes"].values()) == {"aus"}
    put = lambda i, **kw: admin_api.put(f"{URL}/{i}", {"modes": {}} | kw).status_code   # noqa: E731
    assert put(mid) == 404
    assert put(uid, modes={"antrag": "sofort"}) == 400                # ohne Adresse
    assert put(uid, email="kaputt") == 400
    assert put(uid, email="a@b.de", modes={"quatsch": "sofort"}) == 422
    assert put(uid, email="a@b.de", daily_time="25:00") == 422
    assert admin_api.post(f"{URL}/{uid}/test").status_code == 400
    _set(admin_api, uid, antrag="sofort", krank="taeglich")
    p = admin_api.get(URL).json()["partners"][0]
    assert p["email"] == "petra@kanzlei.de" and p["modes"]["krank"] == "taeglich"
    r = admin_api.post(f"{URL}/{uid}/test")
    assert r.status_code == 200 and smtp.sent[-1]["Subject"] == "Zeiterfassung: Test-Mail"
