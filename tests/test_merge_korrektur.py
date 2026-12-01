"""Zusammenführen aneinandergrenzender Abschnitte und Korrekturzeitraum (3 Werktage)."""

from datetime import date, timedelta

from tests.conftest import make_config
from tests.test_calc import add
from zeiterfassung.app import create_app
from zeiterfassung.korrektur import earliest_date
from zeiterfassung.timeutil import local_today


def _day(n=1):
    return (local_today() - timedelta(days=n)).isoformat()


def _entries(api, day, uid=None):
    q = f"&user_id={uid}" if uid else ""
    return [(e["start"][11:], e["end"][11:] if e["end"] else None)
            for e in api.get(f"/api/entries?von={day}&bis={day}{q}").json()]


def test_merge_on_backfill_and_correction_with_audit(app, make_user):
    mia, mia_id = make_user("mia")
    day = _day()
    assert mia.post("/api/entries", {"start": f"{day}T08:00", "end": f"{day}T12:00",
                                     "note": "Akte A"}).status_code == 200
    r = mia.post("/api/entries", {"start": f"{day}T13:00", "end": f"{day}T17:00", "note": "Akte B"})
    assert r.status_code == 200
    assert _entries(mia, day) == [("08:00", "12:00"), ("13:00", "17:00")]   # Lücke = Pause
    # Korrektur schließt die Lücke -> ein Abschnitt, Notizen bleiben erhalten
    r = mia.put(f"/api/entries/{r.json()['id']}", {"start": f"{day}T12:00", "end": f"{day}T17:00",
                                                   "note": "Akte B"})
    assert r.status_code == 200, r.text
    assert (r.json()["start"][11:], r.json()["end"][11:]) == ("08:00", "17:00")
    assert r.json()["note"] == "Akte A; Akte B"
    assert _entries(mia, day) == [("08:00", "17:00")]
    paula, _ = make_user("paula", role="partner")
    log = paula.get(f"/api/audit?user_id={mia_id}").json()
    assert log[0]["action"] == "zusammengefuehrt" and log[0]["actor_id"] == mia_id
    assert log[0]["old"]["ende"] == f"{day}T12:00" and log[0]["new"]["ende"] == f"{day}T17:00"
    assert log[0]["old"]["angrenzend"] == "12:00 bis 17:00 (Akte B)"
    # Monatswerte unverändert: 9 h ohne Lücke
    d = next(x for x in mia.get(f"/api/report/month?monat={day[:7]}").json()["days"]
             if x["date"] == day)
    assert d["worked"] == 540


def test_merge_ignores_seconds_and_other_people(app, make_user):
    mia, mia_id = make_user("mia")
    otto, otto_id = make_user("otto")
    day = _day()
    add(app.state.db, otto_id, f"{day}T08:00", f"{day}T12:00")
    with app.state.db.tx() as c:
        from zeiterfassung.timeutil import parse_local, to_db
        c.execute("INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, "
                  "updated_at) VALUES (?, ?, ?, 'web', 'x', 'x')",
                  (mia_id, to_db(parse_local(f"{day}T08:00:05")),
                   to_db(parse_local(f"{day}T12:00:40"))))
    assert mia.post("/api/entries", {"start": f"{day}T12:00", "end": f"{day}T13:00"}).status_code == 200
    assert _entries(mia, day) == [("08:00", "13:00")]
    assert _entries(otto, day) == [("08:00", "12:00")]


def test_no_merge_over_midnight_or_into_locked_month(app, make_user, admin_api):
    mia, mia_id = make_user("mia")
    add(app.state.db, mia_id, "2026-10-30T20:00", "2026-10-31T00:00")
    add(app.state.db, mia_id, "2026-10-31T00:00", "2026-10-31T02:00")
    with app.state.db.tx() as c:
        from zeiterfassung.merge import merge_all
        assert merge_all(c) == 0
    # abgeschlossener Monat bleibt unberührt
    add(app.state.db, mia_id, "2026-09-10T08:00", "2026-09-10T12:00")
    add(app.state.db, mia_id, "2026-09-10T12:00", "2026-09-10T16:00")
    with app.state.db.tx() as c:
        c.execute("INSERT INTO period_locks (month, locked_at) VALUES ('2026-09', 'x')")
        assert merge_all(c) == 0
    assert len(_entries(mia, "2026-09-10")) == 2


def test_cleanup_on_server_start(tmp_path, make_user, app):
    mia, mia_id = make_user("mia")
    day = _day()
    add(app.state.db, mia_id, f"{day}T08:00", f"{day}T10:00")
    add(app.state.db, mia_id, f"{day}T10:00", f"{day}T12:00")
    add(app.state.db, mia_id, f"{day}T12:00", f"{day}T14:00")
    add(app.state.db, mia_id, f"{day}T15:00", f"{day}T16:00")
    create_app(make_config(tmp_path), start_backups=False)        # Neustart nach Update
    assert _entries(mia, day) == [("08:00", "14:00"), ("15:00", "16:00")]
    paula, _ = make_user("paula", role="partner")
    log = [x for x in paula.get(f"/api/audit?user_id={mia_id}").json()
           if x["action"] == "zusammengefuehrt"]
    assert len(log) == 2 and log[0]["actor_id"] is None
    assert log[0]["reason"].startswith("Bereinigung beim Update")


def test_merge_when_clocking_in_right_after_backfill(app, make_user):
    from datetime import datetime
    from zeiterfassung.config import TZ
    now = datetime.now(TZ)
    if now.hour < 2:
        return
    mia, _ = make_user("mia")
    today = now.date().isoformat()
    hhmm = now.strftime("%H:%M")
    start = (now - timedelta(hours=1)).strftime("%H:%M")
    assert mia.post("/api/entries", {"start": f"{today}T{start}",
                                     "end": f"{today}T{hhmm}"}).status_code == 200
    st = mia.post("/api/clock/start").json()          # schließt in derselben Minute an
    if datetime.now(TZ).strftime("%H:%M") != hhmm:    # Minutenwechsel während des Tests
        return
    assert st["running_since"] == f"{today}T{start}"
    assert _entries(mia, today) == [(start, None)]


# ------------------------------------------------------------- Korrekturzeitraum
def test_earliest_date_counts_workdays_only():
    assert earliest_date(3, date(2026, 12, 1)) == date(2026, 11, 26)     # Di -> Do
    assert earliest_date(3, date(2026, 11, 30)) == date(2026, 11, 25)    # Mo -> Mi
    assert earliest_date(3, date(2026, 12, 28)) == date(2026, 12, 22)    # 25./26.12. Feiertage
    assert earliest_date(0, date(2026, 12, 1)) is None


def test_employee_can_only_correct_three_workdays_back(app, make_user, admin_api):
    mia, mia_id = make_user("mia")
    first = earliest_date(3)
    too_old = (first - timedelta(days=1)).isoformat()
    ok = first.isoformat()
    me = mia.get("/api/me").json()["user"]
    assert me["korrektur_ab"] == ok and me["korrektur_werktage"] == 3

    r = mia.post("/api/entries", {"start": f"{too_old}T08:00", "end": f"{too_old}T12:00"})
    assert r.status_code == 403 and "rückwirkend" in r.json()["detail"]
    assert mia.post("/api/entries", {"start": f"{ok}T08:00", "end": f"{ok}T12:00"}).status_code == 200
    assert mia.put(f"/api/days/{too_old}/pause", {"minutes": 30}).status_code == 403

    # Alter Eintrag (z. B. gestempelt) darf nicht mehr geändert, verschoben oder gelöscht werden
    add(app.state.db, mia_id, f"{too_old}T08:00", f"{too_old}T12:00")
    old_id = [e for e in mia.get(f"/api/entries?von={too_old}&bis={too_old}").json()][0]["id"]
    assert mia.put(f"/api/entries/{old_id}", {"start": f"{too_old}T07:00",
                                              "end": f"{too_old}T12:00"}).status_code == 403
    assert mia.put(f"/api/entries/{old_id}", {"start": f"{ok}T14:00",
                                              "end": f"{ok}T15:00"}).status_code == 403
    assert mia.delete(f"/api/entries/{old_id}").status_code == 403

    # Verwaltung ist nicht eingeschränkt, Partner auch nicht für sich selbst
    assert admin_api.put(f"/api/entries/{old_id}", {"start": f"{too_old}T07:00",
                                                    "end": f"{too_old}T12:00"}).status_code == 200
    paula, _ = make_user("paula", role="partner")
    assert paula.get("/api/me").json()["user"]["korrektur_ab"] is None
    assert paula.post("/api/entries", {"start": f"{too_old}T08:00",
                                       "end": f"{too_old}T12:00"}).status_code == 200

    # Einstellbar; 0 = unbegrenzt
    s = admin_api.get("/api/admin/settings").json()
    assert s["korrektur_werktage"] == 3
    s["korrektur_werktage"] = 0
    assert admin_api.put("/api/admin/settings", s).status_code == 200
    assert mia.get("/api/me").json()["user"]["korrektur_ab"] is None
    assert mia.delete(f"/api/entries/{old_id}").status_code == 200


# ------------------------------------------------------------- Korrekturanträge
def test_correction_request_flow(app, make_user, admin_api):
    mia, mia_id = make_user("mia")
    otto, _ = make_user("otto")
    paula, paula_id = make_user("paula", role="partner")
    peter, _ = make_user("peter", role="partner")
    old = (earliest_date(3) - timedelta(days=1)).isoformat()
    ok = earliest_date(3).isoformat()

    # Im Korrekturzeitraum: direkt korrigieren, kein Antrag
    r = mia.post("/api/korrekturantraege", {"kind": "nachtragen", "start": f"{ok}T08:00",
                                            "end": f"{ok}T12:00", "reason": "vergessen"})
    assert r.status_code == 400
    # Begründung ist Pflicht
    assert mia.post("/api/korrekturantraege", {"kind": "nachtragen", "start": f"{old}T08:00",
                                               "end": f"{old}T12:00", "reason": " "}).status_code == 400
    r = mia.post("/api/korrekturantraege", {"kind": "nachtragen", "start": f"{old}T08:00",
                                            "end": f"{old}T12:00", "minutes": 15,
                                            "reason": "Termin außer Haus"})
    assert r.status_code == 200, r.text
    nachtrag = r.json()
    assert nachtrag["status"] == "beantragt" and nachtrag["can_withdraw"]
    assert _entries(mia, old) == []                                      # noch nicht übernommen

    # Partner werden benachrichtigt; Anträge sehen nur Antragsteller und Partner
    titles = [n["title"] for n in paula.get("/api/notifications").json()["items"]]
    assert any("Korrekturantrag: Mia" in t for t in titles)
    assert otto.get("/api/korrekturantraege").json() == []
    assert admin_api.get("/api/korrekturantraege").json() == []
    assert [x["id"] for x in paula.get("/api/korrekturantraege").json()] == [nachtrag["id"]]
    assert paula.get("/api/korrekturantraege").json()[0]["can_decide"]

    # Nur Partner entscheiden; Ablehnung braucht Begründung
    assert mia.post(f"/api/korrekturantraege/{nachtrag['id']}/entscheidung",
                    {"approve": True}).status_code == 403
    assert paula.post(f"/api/korrekturantraege/{nachtrag['id']}/entscheidung",
                      {"approve": False}).status_code == 400
    r = paula.post(f"/api/korrekturantraege/{nachtrag['id']}/entscheidung", {"approve": True})
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "genehmigt" and r.json()["decided_by_name"] == "Paula"
    assert _entries(mia, old) == [("08:00", "12:00")]
    d = next(x for x in mia.get(f"/api/report/month?monat={old[:7]}").json()["days"]
             if x["date"] == old)
    assert d["break_duration"] == 15
    assert paula.post(f"/api/korrekturantraege/{nachtrag['id']}/entscheidung",
                      {"approve": True}).status_code == 409
    log = paula.get(f"/api/audit?user_id={mia_id}").json()
    entry_log = next(x for x in log if x["entity"] == "zeiteintrag")
    assert entry_log["actor_id"] == paula_id
    assert entry_log["reason"] == "Korrekturantrag genehmigt: Termin außer Haus"
    assert any(x["entity"] == "korrekturantrag" and x["action"] == "genehmigt" for x in log)
    titles = [n["title"] for n in mia.get("/api/notifications").json()["items"]]
    assert any("Korrekturantrag genehmigt von Paula" in t for t in titles)

    # Ändern (angrenzend -> wird zusammengeführt), abgelehnt bzw. genehmigt
    eid = mia.get(f"/api/entries?von={old}&bis={old}").json()[0]["id"]
    r = mia.post("/api/korrekturantraege", {"kind": "aendern", "entry_id": eid,
                                            "start": f"{old}T07:00", "end": f"{old}T12:00",
                                            "reason": "früher angefangen"})
    assert r.status_code == 200, r.text
    rej = paula.post(f"/api/korrekturantraege/{r.json()['id']}/entscheidung",
                     {"approve": False, "note": "Bitte Nachweis"})
    assert rej.json()["status"] == "abgelehnt" and rej.json()["decision_note"] == "Bitte Nachweis"
    assert _entries(mia, old) == [("08:00", "12:00")]
    r = mia.post("/api/korrekturantraege", {"kind": "aendern", "entry_id": eid,
                                            "start": f"{old}T08:00", "end": f"{old}T13:00",
                                            "reason": "länger geblieben"})
    assert peter.post(f"/api/korrekturantraege/{r.json()['id']}/entscheidung",
                      {"approve": True}).status_code == 200
    assert _entries(mia, old) == [("08:00", "13:00")]

    # Pause und Löschen; Zurückziehen
    r = mia.post("/api/korrekturantraege", {"kind": "pause", "datum": old, "minutes": 30,
                                            "reason": "Pause falsch"})
    assert r.status_code == 200 and r.json()["old"] == {"pause_min": 15}
    w = mia.post(f"/api/korrekturantraege/{r.json()['id']}/zurueckziehen")
    assert w.json()["status"] == "zurueckgezogen"
    assert paula.post(f"/api/korrekturantraege/{r.json()['id']}/entscheidung",
                      {"approve": True}).status_code == 409
    r = mia.post("/api/korrekturantraege", {"kind": "loeschen", "entry_id": eid,
                                            "reason": "doppelt erfasst"})
    assert otto.post(f"/api/korrekturantraege/{r.json()['id']}/zurueckziehen").status_code == 403
    assert paula.post(f"/api/korrekturantraege/{r.json()['id']}/entscheidung",
                      {"approve": True}).status_code == 200
    assert _entries(mia, old) == []


def test_correction_request_checks_overlap_and_own_partner_request(app, make_user):
    mia, mia_id = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    old = (earliest_date(3) - timedelta(days=1)).isoformat()
    add(app.state.db, mia_id, f"{old}T08:00", f"{old}T12:00")
    r = mia.post("/api/korrekturantraege", {"kind": "nachtragen", "start": f"{old}T11:00",
                                            "end": f"{old}T13:00", "reason": "vergessen"})
    assert r.status_code == 409 and "Überschneidung" in r.json()["detail"]
    assert mia.get("/api/korrekturantraege").json() == []
    # Partner korrigieren direkt und brauchen keinen Antrag
    assert paula.post("/api/korrekturantraege", {"kind": "pause", "datum": old, "minutes": 30,
                                                 "reason": "test"}).status_code == 400
    # Abschnitt einer anderen Person kann nicht beantragt werden
    other = paula.post("/api/entries", {"start": f"{old}T08:00", "end": f"{old}T09:00"}).json()
    assert mia.post("/api/korrekturantraege", {"kind": "loeschen", "entry_id": other["id"],
                                               "reason": "weg"}).status_code == 404
