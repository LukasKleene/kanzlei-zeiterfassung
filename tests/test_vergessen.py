"""Vergessenes Ausstempeln: kein Abschnitt über Mitternacht."""

from datetime import date, datetime, timedelta

from zeiterfassung.timeutil import local_today, parse_local, to_db
from zeiterfassung.vergessen import suggestion


def _running_since(app, uid, local: str):
    now = to_db(datetime.now().astimezone())
    with app.state.db.tx() as c:
        cur = c.execute("INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, "
                        "updated_at) VALUES (?, ?, NULL, 'web', ?, ?)",
                        (uid, to_db(parse_local(local)), now, now))
        return cur.lastrowid


def _last_workday() -> date:
    d = local_today() - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def test_forgotten_shown_with_suggestion_and_fixed(app, make_user):
    mia, mia_id = make_user()
    day = _last_workday()
    eid = _running_since(app, mia_id, f"{day.isoformat()}T08:00")
    st = mia.get("/api/clock/status").json()
    v = st["vergessen"]
    assert v["entry_id"] == eid and v["datum"] == day.isoformat()
    # 8 h Soll + 30 Min. Pause (sofern der Tag kein Feiertag ist)
    if v["soll"] == 480:
        assert v["ende_vorschlag"] == f"{day.isoformat()}T16:30" and v["pause_vorschlag"] == 30
    assert "hoechstarbeitszeit" not in st
    # läuft heute nicht, zählt heute nicht
    assert st["running"] is False and st["today"]["entries"] == [] and st["today"]["worked"] == 0
    # Stempeln "Feierabend" für den Vortag geht nicht
    assert mia.post("/api/clock/stop").status_code == 409
    # Ende vor Beginn geht nicht
    assert mia.post("/api/clock/vergessen", {"entry_id": eid, "ende": "07:00"}).status_code == 400
    now = datetime.now().astimezone()
    begin = (now - timedelta(minutes=5)).strftime("%H:%M") if now.hour >= 1 else None
    r = mia.post("/api/clock/vergessen", {"entry_id": eid, "ende": "16:45", "pause": 30,
                                          "beginn_heute": begin, "begruendung": "vergessen"})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["vergessen"] is None
    assert st["running"] is bool(begin)
    entries = mia.get(f"/api/entries?von={day}&bis={day}").json()
    assert entries[0]["end"] == f"{day.isoformat()}T16:45"
    rep = mia.get(f"/api/report/month?monat={day.strftime('%Y-%m')}").json()
    d = next(x for x in rep["days"] if x["date"] == day.isoformat())
    assert d["break_duration"] == 30 and d["net"] == 8 * 60 + 15
    paula, _ = make_user("paula", role="partner")
    log = paula.get(f"/api/audit?user_id={mia_id}").json()
    assert any(e["reason"].startswith("Ausstempeln vergessen") for e in log if e["reason"])
    # zweites Mal: nichts mehr offen
    assert mia.post("/api/clock/vergessen", {"entry_id": eid, "ende": "17:00"}).status_code == 409


def test_forgotten_outside_window_notifies_partners(app, make_user):
    mia, mia_id = make_user()
    paula, _ = make_user("paula", role="partner")
    day = local_today() - timedelta(days=10)
    eid = _running_since(app, mia_id, f"{day.isoformat()}T09:00")
    v = mia.get("/api/clock/status").json()["vergessen"]
    assert v["ausserhalb_frist"] is True
    r = mia.post("/api/clock/vergessen", {"entry_id": eid, "ende": "17:00"})
    assert r.status_code == 200, r.text
    notes = paula.get("/api/notifications").json()
    items = notes if isinstance(notes, list) else notes.get("items", [])
    assert any("nachgetragen" in n["title"] for n in items)


def test_open_entry_from_yesterday_is_always_forgotten(app, make_user):
    """Auch ein kurzer Abschnitt kurz vor Mitternacht gilt als vergessen."""
    mia, mia_id = make_user()
    day = local_today() - timedelta(days=1)
    eid = _running_since(app, mia_id, f"{day.isoformat()}T23:30")
    st = mia.get("/api/clock/status").json()
    assert st["vergessen"]["entry_id"] == eid and st["running"] is False
    assert st["today"]["entries"] == []
    rep = mia.get(f"/api/report/month?monat={day.strftime('%Y-%m')}").json()
    d = next(x for x in rep["days"] if x["date"] == day.isoformat())
    assert d["worked"] == 0 and d["missing_end"] is True
    assert d["entries"][0]["end"] is None and d["entries"][0]["missing_end"] is True


def test_clock_in_next_day_starts_fresh_and_asks_only_for_end(app, make_user):
    mia, mia_id = make_user()
    day = _last_workday()
    eid = _running_since(app, mia_id, f"{day.isoformat()}T08:00")
    r = mia.post("/api/clock/start", {"source": "tray"})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["running"] is True
    today = st["today"]
    # Heute nur der neue Abschnitt, mit heutigem Datum
    assert len(today["entries"]) == 1 and today["entries"][0]["id"] != eid
    assert today["entries"][0]["start"].startswith(local_today().isoformat())
    v = st["vergessen"]
    assert v["entry_id"] == eid and v["noch_offen"] is False
    # Ende des Vortags fehlt (in der Liste ohne Ende)
    ent = mia.get(f"/api/entries?von={day}&bis={day}").json()
    assert ent[0]["missing_end"] is True and ent[0]["end"] is None
    r = mia.post("/api/clock/vergessen", {"entry_id": eid, "ende": "16:30", "pause": 30,
                                          "beginn_heute": "07:00"})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["vergessen"] is None
    ent = mia.get(f"/api/entries?von={day}&bis={day}").json()
    assert ent[0]["end"] == f"{day.isoformat()}T16:30" and ent[0]["missing_end"] is False
    # beginn_heute wird ignoriert, weil die Erfassung heute schon läuft
    assert len(mia.get(f"/api/entries?von={local_today()}&bis={local_today()}").json()) == 1
    assert mia.post("/api/clock/stop", {"feierabend": False}).status_code == 200


def test_no_entry_over_midnight(app, make_user):
    mia, _ = make_user()
    with app.state.db.tx() as c:      # festes Datum: ohne Korrekturfrist prüfen
        c.execute("UPDATE settings SET value = '0' WHERE key = 'korrektur_werktage'")
    r = mia.post("/api/entries", {"start": "2026-11-30T22:00", "end": "2026-12-01T01:00"})
    assert r.status_code == 400 and "Mitternacht" in r.json()["detail"]
    r = mia.post("/api/entries", {"start": "2026-11-30T22:00", "end": "2026-11-30T23:59"})
    assert r.status_code == 200, r.text


def test_suggestion_counts_earlier_work_and_caps_at_10h(app, make_user):
    mia, mia_id = make_user()
    day = date(2026, 11, 30)   # Montag, 8 h Soll
    with app.state.db.tx() as c:      # festes Datum: ohne Korrekturfrist prüfen
        c.execute("UPDATE settings SET value = '0' WHERE key = 'korrektur_werktage'")
    mia.post("/api/entries", {"start": "2026-11-30T07:00", "end": "2026-11-30T12:00"})
    eid = _running_since(app, mia_id, "2026-11-30T12:30")
    with app.state.db.conn() as c:
        row = c.execute("SELECT * FROM time_entries WHERE id = ?", (eid,)).fetchone()
        v = suggestion(c, mia_id, row)
    # 5 h schon erfasst, 30 Min. Lücke = Pause -> noch 3 h
    assert v["ende_vorschlag"] == "2026-11-30T15:30" and v["pause_vorschlag"] == 0
    assert v["bereits_erfasst"] == 300 and v["datum"] == day.isoformat()
