from datetime import timedelta

from tests.conftest import Api
from zeiterfassung.timeutil import local_today


def test_first_login_requires_password_change(app, tmp_path):
    import re
    pw = re.search(r"Passwort:\s+(\S+)", (tmp_path / "ERSTES-ADMIN-PASSWORT.txt").read_text()).group(1)
    api = Api(app)
    api.login("admin", pw)
    assert api.get("/api/clock/status").status_code == 403
    assert api.post("/api/me/password", {"old_password": pw, "new_password": "kurz"}).status_code == 400
    assert api.post("/api/me/password", {"old_password": pw, "new_password": "lang-genug-123"}).status_code == 200
    assert api.get("/api/clock/status").status_code == 200


def test_csrf_header_required_for_cookie_writes(make_user):
    api, _ = make_user()
    r = api.c.post("/api/clock/start", json={})          # ohne X-KZ-Header
    assert r.status_code == 403


def test_wrong_password_and_lockout(app, make_user):
    make_user()
    api = Api(app)
    for _ in range(5):
        r = api.c.post("/api/auth/login", json={"username": "mia", "password": "falsch"})
        assert r.status_code == 401
    r = api.c.post("/api/auth/login", json={"username": "mia", "password": "Mein-Passwort-1"})
    assert r.status_code == 429


def test_device_token_for_tray(app, make_user):
    make_user()
    c = Api(app).c
    r = c.post("/api/auth/login", json={"username": "mia", "password": "Mein-Passwort-1",
                                        "device": True, "label": "PC-Empfang"})
    token = r.json()["token"]
    c.cookies.clear()
    h = {"Authorization": f"Bearer {token}"}
    assert c.post("/api/clock/start", json={"source": "tray"}, headers=h).json()["running"] is True
    assert c.post("/api/clock/stop", headers=h).json()["running"] is False


def test_clock_start_stop(make_user):
    api, _ = make_user()
    assert api.post("/api/clock/start").json()["running"] is True
    assert api.post("/api/clock/start").status_code == 409
    st = api.post("/api/clock/stop").json()
    assert st["running"] is False
    assert api.post("/api/clock/stop").status_code == 409


def test_correction_is_logged_and_visible_to_partners(app, make_user):
    mia, mia_id = make_user("mia")
    partner, _ = make_user("paula", role="partner")
    other, _ = make_user("otto")
    day = (local_today() - timedelta(days=1)).isoformat()

    # Nachtragen ohne Grund ist erlaubt (Begründung freiwillig), wird aber protokolliert
    r = mia.post("/api/entries", {"start": f"{day}T05:00", "end": f"{day}T05:30"})
    assert r.status_code == 200, r.text
    first = r.json()["id"]
    assert mia.delete(f"/api/entries/{first}").status_code == 200
    log = partner.get(f"/api/audit?user_id={mia_id}").json()
    assert [e["action"] for e in log[:2]] == ["geloescht", "nachgetragen"]
    assert log[1]["reason"] is None and log[1]["new"]["beginn"] == f"{day}T05:00"
    r = mia.post("/api/entries", {"start": f"{day}T07:00", "end": f"{day}T08:00",
                                  "reason": "Akte zu Hause bearbeitet"})
    assert r.status_code == 200, r.text
    eid = r.json()["id"]
    # Überschneidung wird abgelehnt
    r = mia.post("/api/entries", {"start": f"{day}T07:30", "end": f"{day}T09:00", "reason": "Test"})
    assert r.status_code == 409
    r = mia.put(f"/api/entries/{eid}", {"start": f"{day}T06:45", "end": f"{day}T08:00",
                                        "reason": "Beginn war früher"})
    assert r.status_code == 200
    r = mia.delete(f"/api/entries/{eid}", {"reason": "doppelt erfasst"})
    assert r.status_code == 200

    log = partner.get(f"/api/audit?user_id={mia_id}").json()
    assert [e["action"] for e in log[:3]] == ["geloescht", "geaendert", "nachgetragen"]
    changed = log[1]
    assert changed["old"]["beginn"] == f"{day}T07:00" and changed["new"]["beginn"] == f"{day}T06:45"
    assert changed["reason"] == "Beginn war früher" and changed["actor"] == "Mia"

    # Nur Partner sehen das Protokoll – Mitarbeitende auch nicht ihr eigenes
    assert other.get(f"/api/audit?user_id={mia_id}").status_code == 403
    assert mia.get("/api/audit").status_code == 403
    assert mia.get(f"/api/audit?user_id={mia_id}").status_code == 403


def test_adjacent_entries_are_no_overlap(app, make_user):
    """Ende des einen Abschnitts = Beginn des nächsten ist keine Überschneidung –
    auch nicht, wenn die Stempeluhr Sekunden gespeichert hat (Anzeige nur minutengenau)."""
    from zeiterfassung.timeutil import parse_local, to_db
    mia, mia_id = make_user("mia")
    day = (local_today() - timedelta(days=1)).isoformat()
    with app.state.db.tx() as c:
        # Gestempelt 07:10:05 bis 12:00:40, danach seit 12:30:12 laufend (nicht ausgestempelt)
        for start, end in ((f"{day}T07:10:05", f"{day}T12:00:40"), (f"{day}T12:30:12", None)):
            c.execute("INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, "
                      "updated_at) VALUES (?, ?, ?, 'web', ?, ?)",
                      (mia_id, to_db(parse_local(start)), to_db(parse_local(end)) if end else None,
                       to_db(parse_local(start)), to_db(parse_local(start))))
    running = [e for e in mia.get(f"/api/entries?von={day}&bis={day}").json() if e["running"]][0]
    # Korrektur des offenen Abschnitts: Beginn genau beim angezeigten Ende des vorigen (12:00)
    r = mia.put(f"/api/entries/{running['id']}", {"start": f"{day}T12:00", "end": f"{day}T17:00"})
    assert r.status_code == 200, r.text
    # Nachtrag direkt im Anschluss (17:00 bis 18:00) grenzt ebenfalls nur an
    r = mia.post("/api/entries", {"start": f"{day}T17:00", "end": f"{day}T18:00"})
    assert r.status_code == 200, r.text
    # Nachtrag davor, endet genau um 07:10
    r = mia.post("/api/entries", {"start": f"{day}T06:30", "end": f"{day}T07:10"})
    assert r.status_code == 200, r.text
    # Echte Überschneidungen (eine Minute) werden weiter abgelehnt
    r = mia.post("/api/entries", {"start": f"{day}T17:59", "end": f"{day}T18:30"})
    assert r.status_code == 409
    r = mia.post("/api/entries", {"start": f"{day}T11:59", "end": f"{day}T12:00"})
    assert r.status_code == 409
    # Alle Abschnitte grenzen aneinander und sind zu einem zusammengeführt
    entries = mia.get(f"/api/entries?von={day}&bis={day}").json()
    assert [(e["start"][11:], e["end"][11:]) for e in entries] == [("06:30", "18:00")]


def test_cannot_edit_others_or_future(make_user):
    mia, mia_id = make_user("mia")
    partner, _ = make_user("paula", role="partner")
    day = (local_today() - timedelta(days=1)).isoformat()
    eid = mia.post("/api/entries", {"start": f"{day}T07:00", "end": f"{day}T08:00",
                                    "reason": "Nachtrag"}).json()["id"]
    r = partner.put(f"/api/entries/{eid}", {"start": f"{day}T06:00", "end": f"{day}T08:00",
                                            "reason": "Partner ändert"})
    assert r.status_code == 403
    fut = (local_today() + timedelta(days=2)).isoformat()
    r = mia.post("/api/entries", {"start": f"{fut}T07:00", "end": f"{fut}T08:00", "reason": "Zukunft"})
    assert r.status_code == 400


def test_locked_month_blocks_changes(app, make_user):
    mia, _ = make_user()
    day = (local_today() - timedelta(days=1))
    with app.state.db.tx() as c:
        c.execute("INSERT INTO period_locks VALUES (?, 'x', NULL)", (day.strftime("%Y-%m"),))
    r = mia.post("/api/entries", {"start": f"{day}T07:00", "end": f"{day}T08:00", "reason": "Nachtrag"})
    assert r.status_code == 409


def test_permissions_partner_overview_and_reports(make_user):
    mia, mia_id = make_user("mia")
    partner, _ = make_user("paula", role="partner")
    assert mia.get("/api/partner/overview").status_code == 403
    ov = partner.get("/api/partner/overview").json()
    assert {u["display_name"] for u in ov} >= {"Mia", "Paula"}
    month = local_today().strftime("%Y-%m")
    assert partner.get(f"/api/report/month?monat={month}&user_id={mia_id}").status_code == 200
    assert mia.get(f"/api/report/month?monat={month}").status_code == 200
    assert mia.get("/api/admin/users").status_code == 403


def test_last_admin_cannot_be_removed(admin_api):
    users = admin_api.get("/api/admin/users").json()
    me = next(u for u in users if u["username"] == "admin")
    body = {k: me[k] for k in ("display_name", "role", "tracking_start")}
    body.update(is_admin=False, active=True)
    assert admin_api.put(f"/api/admin/users/{me['id']}", body).status_code == 409


def test_audit_log_is_immutable(app, make_user):
    import sqlite3
    import pytest
    make_user()
    with pytest.raises(sqlite3.IntegrityError):
        with app.state.db.tx() as c:
            c.execute("DELETE FROM audit_log")


def test_static_and_security_headers(app):
    r = Api(app).get("/")
    assert r.status_code == 200
    assert "default-src 'self'" in r.headers["content-security-policy"]


def test_status_shows_fresh_running_entry_and_todays_booking(admin_api, make_user):
    mia, mia_id = make_user()
    st = mia.post("/api/clock/start").json()
    assert len(st["today"]["entries"]) == 1 and st["today"]["entries"][0]["running"]
    admin_api.post(f"/api/admin/users/{mia_id}/bookings",
                   {"date": local_today().isoformat(), "minutes": 120, "kind": "startsaldo",
                    "reason": "Übernahme"})
    st2 = mia.get("/api/clock/status").json()
    assert st2["balance_until_yesterday"] - st["balance_until_yesterday"] == 120


def test_backfill_only_start(app, make_user):
    from datetime import datetime
    from zeiterfassung.config import TZ
    mia, _ = make_user()
    now = datetime.now(TZ)
    if now.hour < 1:   # kurz nach Mitternacht nicht sinnvoll prüfbar
        return
    today = now.date().isoformat()
    t0 = (now - timedelta(minutes=50)).strftime("%H:%M")
    t1 = (now - timedelta(minutes=20)).strftime("%H:%M")
    # Erfassung läuft nicht: nur Beginn -> Erfassung läuft ab diesem Zeitpunkt
    r = mia.post("/api/entries", {"start": f"{today}T{t1}"})
    assert r.status_code == 200, r.text
    assert r.json()["running"] is True
    # Erfassung läuft: früherer Beginn füllt die Lücke bis zum laufenden Abschnitt –
    # beide grenzen aneinander und werden zu einem laufenden Abschnitt zusammengeführt
    r = mia.post("/api/entries", {"start": f"{today}T{t0}"})
    assert r.status_code == 200, r.text
    assert r.json()["running"] is True and r.json()["start"] == f"{today}T{t0}"
    assert len(mia.get(f"/api/entries?von={today}&bis={today}").json()) == 1
    # Beginn nach dem laufenden Abschnitt geht nicht
    assert mia.post("/api/entries", {"start": f"{today}T{t1}"}).status_code == 409
    # Für zurückliegende Tage ist ein Ende nötig
    old = (now.date() - timedelta(days=3)).isoformat()
    assert mia.post("/api/entries", {"start": f"{old}T08:00"}).status_code == 400


def test_entry_suggestion(make_user):
    mia, _ = make_user()
    r = mia.get("/api/entries/vorschlag?datum=2026-11-30").json()   # Montag, 8 h Soll
    assert r == {"start": "2026-11-30T08:00", "end": "2026-11-30T16:30", "target": 480,
                 "pause": 30}
    r = mia.get("/api/entries/vorschlag?datum=2026-11-29").json()   # Sonntag
    assert r["end"] is None


def test_month_pdf(admin_api, make_user):
    mia, mia_id = make_user("mia")
    day = (local_today() - timedelta(days=1)).isoformat()
    mia.post("/api/entries", {"start": f"{day}T07:00", "end": f"{day}T15:00"})
    month = local_today().strftime("%Y-%m")
    r = mia.get(f"/api/report/month.pdf?monat={month}")
    assert r.status_code == 200 and r.content.startswith(b"%PDF-1.4")
    assert r.content.count(b"/Type /Page ") == 1                      # genau eine Seite
    assert "Arbeitszeit_" in r.headers["content-disposition"]
    other, _ = make_user("otto")
    assert other.get(f"/api/report/month.pdf?monat={month}&user_id={mia_id}").status_code == 403


def test_month_pdf_ohne_wochenende_und_unterschrift():
    """Sa/So ohne Zeit fehlen, mit Zeit bleiben sie; keine Unterschriftszeilen."""
    from zeiterfassung.pdf import month_report_pdf

    def day(date, wd, entries=()):
        worked = 60 if entries else 0
        return {"date": date, "weekday": wd, "target": 0 if wd in ("Sa", "So") else 480,
                "worked": worked, "net": worked, "credited": 0, "breaks": 0, "entries": list(entries),
                "holiday": None, "special": None, "absence": None, "hints": []}
    e = {"start": "2026-11-07T10:00", "end": "2026-11-07T11:00"}
    rep = {"month": "2026-11", "user": {"display_name": "Mia"}, "locked": False,
           "days": [day("2026-11-05", "Do"), day("2026-11-06", "Fr"), day("2026-11-07", "Sa", [e]),
                    day("2026-11-08", "So"), day("2026-11-09", "Mo")],
           "weeks": [{"start": "2026-11-02", "end": "2026-11-08", "target": 2400, "complete": True,
                      "started": True, "diff": 0, "open": 0, "worked": 60},
                     {"start": "2026-11-09", "end": "2026-11-15", "target": 2400, "complete": False,
                      "started": True, "diff": 0, "open": 2400, "worked": 0}],
           "totals": {"target_full_month": 9600, "worked": 60, "credited": 0}}
    pdf = month_report_pdf(rep, "Kanzlei")
    assert b"(Sa 07.11.) Tj" in pdf and b"(So 08.11.) Tj" not in pdf
    assert b"Unterschrift" not in pdf
    assert pdf.count(b"(Woche ") == 2


def test_clock_start_with_earlier_time(app, make_user):
    from datetime import datetime
    from zeiterfassung.config import TZ
    mia, mia_id = make_user()
    now = datetime.now(TZ)
    if now.hour < 1:
        return
    # Abgeschlossener Abschnitt von gestern beeinflusst den Beginn heute nicht
    y = (now.date() - timedelta(days=1)).isoformat()
    mia.post("/api/entries", {"start": f"{y}T08:00", "end": f"{y}T17:00"})
    at = (now - timedelta(minutes=45)).strftime("%H:%M")
    st = mia.post("/api/clock/start", {"source": "web", "start": at})
    assert st.status_code == 200, st.text
    assert st.json()["running_since"] == f"{now.date().isoformat()}T{at}"
    assert mia.post("/api/clock/stop").status_code == 200
    paula, _ = make_user("paula", role="partner")
    log = paula.get(f"/api/audit?user_id={mia_id}").json()
    assert log[0]["reason"] == "Arbeitsbeginn beim Einstempeln geändert"
    fut = (now + timedelta(hours=1)).strftime("%H:%M") if now.hour < 23 else None
    if fut:
        assert mia.post("/api/clock/start", {"start": fut}).status_code == 400


def test_ui_is_revalidated_and_version_reported(app, make_user):
    r = Api(app).get("/app.js")
    assert r.headers["cache-control"] == "no-cache"
    mia, _ = make_user()
    from zeiterfassung import __version__
    assert mia.get("/api/me").json()["version"] == __version__


def test_schedule_from_weekly_hours(admin_api, make_user):
    _, uid = make_user()
    r = admin_api.post(f"/api/admin/users/{uid}/schedules",
                       {"valid_from": "2026-07-01", "weekly_minutes": 2310})   # 38,5 Std.
    assert r.status_code == 200, r.text
    r = admin_api.post(f"/api/admin/users/{uid}/schedules",
                       {"valid_from": "2026-09-01", "weekly_minutes": 1202})
    s = {x["valid_from"]: x for x in admin_api.get(f"/api/admin/users/{uid}/schedules").json()}
    a = s["2026-07-01"]
    assert [a[d] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")] == [462] * 5 + [0, 0]
    assert sum(s["2026-09-01"][d] for d in ("mon", "tue", "wed", "thu", "fri")) == 1202
    # Verteilung auf Tage freiwillig: Mo–Mi je 6,5 Std. = 19,5 Std.
    r = admin_api.post(f"/api/admin/users/{uid}/schedules",
                       {"valid_from": "2026-10-01", "weekly_minutes": 1170,
                        "mon": 390, "tue": 390, "wed": 390})
    assert r.status_code == 200, r.text
    s = {x["valid_from"]: x for x in admin_api.get(f"/api/admin/users/{uid}/schedules").json()}
    assert [s["2026-10-01"][d] for d in ("mon", "tue", "wed", "thu", "fri")] == [390] * 3 + [0, 0]
    r = admin_api.post(f"/api/admin/users/{uid}/schedules",           # Summe passt nicht
                       {"valid_from": "2026-11-01", "weekly_minutes": 1200, "mon": 390})
    assert r.status_code in (400, 422)


def test_weekly_accounting_ignores_distribution(app, make_user):
    """Es zählt nur die Wochensumme: 4 lange Tage statt 5 normale = Woche ausgeglichen."""
    from datetime import date
    from tests.test_calc import add, calc
    _, uid = make_user()
    for d in (16, 17, 18, 19):                       # Mo–Do je 10 Std., Fr frei
        add(app.state.db, uid, f"2026-11-{d}T07:00", f"2026-11-{d}T12:00")
        add(app.state.db, uid, f"2026-11-{d}T12:30", f"2026-11-{d}T17:30")
    wk = calc(app, uid).weeks(date(2026, 11, 16), date(2026, 11, 16), today=date(2026, 11, 30))[0]
    assert wk["target"] == 2400 and wk["worked"] == 2400 and wk["diff"] == 0 and wk["complete"]
    # Feiertag (1. Mai 2026, Fr) mindert das Wochensoll um 1/5
    wk = calc(app, uid).weeks(date(2026, 4, 27), date(2026, 4, 27), today=date(2026, 11, 30))[0]
    assert wk["target"] == 4 * 480


def test_backfill_with_break_stores_duration(make_user):
    mia, mia_id = make_user()
    day = (local_today() - timedelta(days=1)).isoformat()
    v = mia.get(f"/api/entries/vorschlag?datum={day}").json()
    assert "pause" in v
    r = mia.post("/api/entries", {"start": f"{day}T08:00", "end": f"{day}T17:00",
                                  "break_minutes": 60})
    assert r.status_code == 200, r.text
    # Ein Abschnitt, die Pause liegt ohne Uhrzeit als Dauer am Tag
    entries = mia.get(f"/api/entries?von={day}&bis={day}").json()
    assert [(e["start"][11:], e["end"][11:]) for e in entries] == [("08:00", "17:00")]
    month = day[:7]
    d = next(x for x in mia.get(f"/api/report/month?monat={month}").json()["days"]
             if x["date"] == day)
    assert d["worked"] == 480 and d["net"] == 480 and d["breaks"] == 60
    assert d["break_duration"] == 60 and d["missing_break"] == 0 and not d["hints"]
    paula, _ = make_user("paula", role="partner")
    log = paula.get(f"/api/audit?user_id={mia_id}").json()
    assert log[0]["entity"] == "pause" and log[0]["new"] == {"datum": day, "pause_min": 60}
    assert log[1]["entity"] == "zeiteintrag" and log[1]["new"]["ende"] == f"{day}T17:00"
    assert mia.post("/api/entries", {"start": f"{day}T18:00", "end": f"{day}T18:30",
                                     "break_minutes": 30}).status_code == 400
    # weiteres Nachtragen mit Pause addiert zur Dauer des Tages
    assert mia.post("/api/entries", {"start": f"{day}T18:00", "end": f"{day}T19:00",
                                     "break_minutes": 15}).status_code == 200
    d = next(x for x in mia.get(f"/api/report/month?monat={month}").json()["days"]
             if x["date"] == day)
    assert d["break_duration"] == 75 and d["breaks"] == 75 + 60


def test_day_break_duration_correction(app, make_user, admin_api):
    from tests.test_calc import add
    mia, mia_id = make_user()
    day = (local_today() - timedelta(days=1)).isoformat()
    add(app.state.db, mia_id, f"{day}T08:00", f"{day}T12:00")
    add(app.state.db, mia_id, f"{day}T12:10", f"{day}T17:00")   # Lücke 10 Min. zählt nicht

    def today_row():
        return next(x for x in mia.get(f"/api/report/month?monat={day[:7]}").json()["days"]
                    if x["date"] == day)

    d = today_row()
    assert d["worked"] == 530 and d["missing_break"] == 30
    assert d["hints"] == []                     # keine gesetzlichen Hinweise mehr

    r = mia.put(f"/api/days/{day}/pause", {"minutes": 20, "reason": "Mittag"})
    assert r.status_code == 200, r.text
    d = today_row()
    # 530 − 20 = 510 Arbeit; Pause 20 (Dauer) + 10 (Lücke) angezeigt; § 4: 20 < 30
    assert d["worked"] == 510 and d["net"] == 510 and d["breaks"] == 30
    assert d["missing_break"] == 10
    assert not any("6 Stunden am Stück" in h for h in d["hints"])

    # Lücke ab 15 Min. + Dauer zählen zusammen
    add(app.state.db, mia_id, f"{day}T17:30", f"{day}T18:00")
    d = today_row()
    assert d["missing_break"] == 0 and d["breaks"] == 20 + 10 + 30

    assert mia.put(f"/api/days/{day}/pause", {"minutes": 45}).status_code == 200
    assert mia.put(f"/api/days/{day}/pause", {"minutes": 0}).status_code == 200
    d = today_row()
    assert d["break_duration"] == 0
    paula, _ = make_user("paula", role="partner")
    log = [x for x in paula.get(f"/api/audit?user_id={mia_id}").json() if x["entity"] == "pause"]
    assert [x["action"] for x in log] == ["geloescht", "geaendert", "nachgetragen"]
    assert log[1]["old"]["pause_min"] == 20 and log[1]["new"]["pause_min"] == 45
    assert log[2]["reason"] == "Mittag"

    # Wochensumme berücksichtigt die Pause
    mia.put(f"/api/days/{day}/pause", {"minutes": 60})
    rep = mia.get(f"/api/report/month?monat={day[:7]}").json()
    wk = next(w for w in rep["weeks"] if w["start"] <= day <= w["end"])
    d = today_row()
    assert d["net"] == 560 - 60
    assert wk["worked"] >= d["net"]
    pdf = mia.get(f"/api/report/month.pdf?monat={day[:7]}")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

    # Zukunft, fremde Person und abgeschlossener Monat
    future = (local_today() + timedelta(days=1)).isoformat()
    assert mia.put(f"/api/days/{future}/pause", {"minutes": 30}).status_code == 400
    assert mia.put(f"/api/days/{day}/pause", {"minutes": 30, "user_id": 1}).status_code == 403
    assert admin_api.put(f"/api/days/{day}/pause",
                         {"minutes": 30, "user_id": mia_id}).status_code == 200
    assert mia.put(f"/api/days/{day}/pause", {"minutes": 601}).status_code == 422


def test_pc_minutes_added_on_first_clock_in_and_feierabend(app, make_user, admin_api):
    from datetime import datetime
    from zeiterfassung.config import TZ
    now = datetime.now(TZ)
    if now.hour < 1 or now.hour >= 23:
        return
    mia, _ = make_user()
    day = now.date().isoformat()

    def entries(api):
        return api.get(f"/api/entries?von={day}&bis={day}").json()

    def mins(a, b):
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 60

    stamp = datetime.now(TZ).strftime("%Y-%m-%dT%H:%M")
    assert mia.post("/api/clock/start").status_code == 200
    e = entries(mia)[0]
    assert 0 <= mins(e["start"], stamp) - 1 <= 1                     # 1 Minute früher
    assert mia.post("/api/clock/stop", {"feierabend": False}).status_code == 200
    e = entries(mia)[0]
    assert 0 <= mins(e["start"], e["end"]) - 1 <= 1                  # Pause: kein Zuschlag
    assert mia.post("/api/clock/start").status_code == 200           # nach Pause: kein Zuschlag
    # Weiterstempeln in derselben Minute: grenzt an, wird zu einem Abschnitt zusammengeführt;
    # der Beginn (mit Zuschlag fürs Hochfahren) bleibt erhalten
    (e2,) = entries(mia)
    assert e2["running"] and e2["start"] == e["start"]
    assert mia.post("/api/clock/stop").status_code == 200            # Feierabend: +1 Minute
    (e2,) = entries(mia)
    assert 0 <= mins(datetime.now(TZ).strftime("%Y-%m-%dT%H:%M"), e2["end"]) - 1 <= 1

    # in den Einstellungen abschaltbar
    s = admin_api.get("/api/admin/settings").json()
    s.update(rechner_minuten_start=0, rechner_minuten_ende=0)
    assert admin_api.put("/api/admin/settings", s).status_code == 200, s
    otto, _ = make_user("otto")
    stamp = datetime.now(TZ).strftime("%Y-%m-%dT%H:%M")
    otto.post("/api/clock/start")
    otto.post("/api/clock/stop")
    e = entries(otto)[0]
    assert 0 <= mins(stamp, e["start"]) <= 1 and 0 <= mins(e["start"], e["end"]) <= 1


def test_username_with_umlauts(app, admin_api, make_user):
    make_user("jürgen.müller")
    # Anmeldung unabhängig von Groß-/Kleinschreibung, auch bei Umlauten
    for name in ("jürgen.müller", "JÜRGEN.MÜLLER", "Jürgen.Müller",
                 "jürgen.müller"):        # zerlegte Form (u + Trema)
        Api(app).login(name, "Mein-Passwort-1")
    # Gleicher Name in anderer Schreibweise ist schon vergeben
    r = admin_api.post("/api/admin/users", {"username": "JÜRGEN.MÜLLER", "display_name": "X Y"})
    assert r.status_code == 409
    # Zerlegt eingegebene Namen werden zusammengesetzt (NFC) gespeichert
    r = admin_api.post("/api/admin/users", {"username": "Straße-ö", "display_name": "X Y"})
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "Straße-ö"
    # Andere Sonderzeichen bleiben verboten
    for bad in ("an na", "anna@kanzlei", "Zoë"):
        r = admin_api.post("/api/admin/users", {"username": bad, "display_name": "X Y"})
        assert r.status_code == 422, bad


def test_ascii_usernames_still_case_insensitive(app, make_user):
    make_user("mia")
    Api(app).login("MIA", "Mein-Passwort-1")


def test_rename_user_keeps_data(app, admin_api, make_user):
    api, uid = make_user("mia")
    make_user("tom")
    api.post("/api/clock/start", {})
    base = {"display_name": "Mia", "role": "employee", "is_admin": False, "active": True,
            "tracking_start": "2026-01-01"}
    # Schon vergeben (auch in anderer Schreibweise) -> abgelehnt
    assert admin_api.put(f"/api/admin/users/{uid}", {**base, "username": "TOM"}).status_code == 409
    assert admin_api.put(f"/api/admin/users/{uid}", {**base, "username": "a b"}).status_code == 422
    # Umbenennen klappt, Groß-/Kleinschreibung des eigenen Namens ändern auch
    r = admin_api.put(f"/api/admin/users/{uid}", {**base, "username": "mia.müller"})
    assert r.status_code == 200, r.text
    assert r.json()["username"] == "mia.müller"
    assert admin_api.put(f"/api/admin/users/{uid}", {**base, "username": "Mia.Müller"}).status_code == 200
    # Ohne Benutzername bleibt er unverändert (ältere Oberfläche)
    assert admin_api.put(f"/api/admin/users/{uid}", base).json()["username"] == "Mia.Müller"
    # Bestehende Anmeldung und laufende Zeit bleiben erhalten
    assert api.get("/api/clock/status").json()["running"] is True
    # Anmeldung nur noch mit dem neuen Namen
    assert Api(app).c.post("/api/auth/login", json={"username": "mia", "password": "Mein-Passwort-1"}).status_code == 401
    Api(app).login("mia.müller", "Mein-Passwort-1")
    # Änderung steht im Protokoll
    assert admin_api.get(f"/api/audit?user_id={uid}").status_code == 403   # Verwaltung: nein
    paula, _ = make_user("paula", role="partner")
    log = paula.get(f"/api/audit?user_id={uid}")
    assert log.status_code == 200 and "Mia.Müller" in log.text


def test_oberflaeche_mit_versionsnummer(app):
    from fastapi.testclient import TestClient
    from zeiterfassung import __version__
    client = TestClient(app)
    r = client.get("/")
    assert r.status_code == 200
    assert f'app.js?v={__version__}' in r.text and f'style.css?v={__version__}' in r.text
    assert r.headers["cache-control"] == "no-cache"
    sw = client.get("/sw.js").text
    assert f'"{__version__}"' in sw and "__VERSION__" not in sw
    assert client.get(f"/app.js?v={__version__}").status_code == 200


def test_ui_has_only_one_live_timer():
    """Nach „Zeit nachtragen“ wird die Stempeluhr neu aufgebaut. Ohne Aufräumen liefen
    alte Takte weiter und die Anzeige sprang zwischen mehreren Werten hin und her.
    Jeder Takt muss daher über startTimer() laufen, das den vorherigen beendet."""
    import re
    from pathlib import Path
    js = (Path(__file__).parent.parent / "zeiterfassung" / "static" / "app.js").read_text("utf-8")
    assert js.count("setInterval(") == 1, "setInterval nur in startTimer() verwenden"
    m = re.search(r"function startTimer\([^)]*\)\s*\{(.*?)\n\}", js, re.S)
    assert m and m.group(1).index("stopTimer()") < m.group(1).index("setInterval(")
    clock = js[js.index("async function viewClock()"):]
    assert clock.index("stopTimer()") < clock.index('await api("GET", "/api/clock/status")')


def test_week_totals_before_overtime_start(app, make_user):
    """Wochensummen (Soll/Ist) erscheinen auch vor dem Start des Überstundenkontos –
    vorher stand dort bei neu angelegten Personen 0 (Fehlermeldung 11.12.2026)."""
    from datetime import date
    from tests.test_calc import add, calc
    _, uid = make_user(tracking_start="2026-11-19")   # Do
    for d in (16, 17, 18, 19, 20):
        add(app.state.db, uid, f"2026-11-{d}T08:00", f"2026-11-{d}T12:00")
        add(app.state.db, uid, f"2026-11-{d}T12:30", f"2026-11-{d}T16:30")
    c = calc(app, uid)
    wk = c.weeks(date(2026, 11, 16), date(2026, 11, 16), today=date(2026, 11, 30))[0]
    # Ganze Woche: Stichtag Do zählt fürs Konto ab Montag (Wunsch Alexander 11.12.2026)
    assert wk["target"] == 5 * 480 and wk["worked"] == 5 * 480 and wk["account"] == "ja"
    wk = c.weeks(date(2026, 11, 9), date(2026, 11, 9), today=date(2026, 11, 30))[0]
    assert wk["target"] == 5 * 480 and wk["worked"] == 0 and wk["account"] == "nein"
    assert c.balance(date(2026, 11, 22))["days"] == 0


def test_month_report_totals_before_overtime_start(make_user):
    api, _ = make_user(tracking_start="2027-01-01")
    rep = api.get("/api/report/month?monat=2026-11").json()
    assert rep["totals"]["target_full_month"] > 0
    assert all(w["target"] > 0 for w in rep["weeks"][1:-1])


PART_8H = {"valid_from": "2026-11-01", "mon": 96, "tue": 96, "wed": 96, "thu": 96, "fri": 96,
           "vacation_days_per_year": 30}


def test_week_across_month_whole_week(app, make_user):
    """Beispiel Alexander 11.12.2026: 8 Std./Woche (unverändert über den Monatswechsel), die
    ganze Woche 30.11.–06.12. nur am Freitag gearbeitet. Die Woche ist ausgeglichen, auch in
    der Dezember- und November-Ansicht."""
    from datetime import date
    from tests.test_calc import add, calc
    api, uid = make_user(schedule=PART_8H, tracking_start="2026-11-30")
    add(app.state.db, uid, "2026-12-04T08:00", "2026-12-04T12:00")
    add(app.state.db, uid, "2026-12-04T12:30", "2026-12-04T16:30")
    c = calc(app, uid)
    wk = c.weeks(date(2026, 12, 1), date(2026, 12, 1), today=date(2026, 12, 11))[0]
    assert wk["start"] == "2026-11-30" and wk["target"] == 480 and wk["worked"] == 480
    assert wk["diff"] == 0 and wk["account"] == "ja" and wk["account_diff"] == 0
    assert c.balance(date(2026, 12, 6))["days"] == 0
    # Monatsansicht Dezember und November: Woche ganz, nur einmal im Konto (Monat des Sonntags)
    for monat in ("2026-12", "2026-11"):
        rep = api.get(f"/api/report/month?monat={monat}").json()
        w = next(w for w in rep["weeks"] if w["start"] == "2026-11-30")
        assert w["target"] == 480 and w["diff"] == 0
    rep = api.get("/api/report/month?monat=2026-11").json()
    assert rep["totals"]["diff"] == 0
    assert api.get("/api/report/month.pdf?monat=2026-12").status_code == 200


def test_week_across_month_counted_once(app, make_user):
    """Minusstunden einer Woche über den Monatswechsel zählen genau einmal: im Monat ihres
    Sonntags, und im Konto nur einmal."""
    from datetime import date
    from tests.test_calc import add, calc
    api, uid = make_user(schedule=PART_8H, tracking_start="2026-11-30")
    add(app.state.db, uid, "2026-12-04T08:00", "2026-12-04T12:00")   # 4 von 8 Std.
    nov = api.get("/api/report/month?monat=2026-11").json()
    dec = api.get("/api/report/month?monat=2026-12").json()
    assert nov["totals"]["diff"] == 0
    # Dezember: Woche 30.11. (-4 Std.) plus die folgenden Wochen ohne Arbeit bis heute
    first = next(w for w in dec["weeks"] if w["start"] == "2026-11-30")
    assert first["diff"] == -240
    k = calc(app, uid)
    assert k.balance(date(2026, 12, 6))["days"] == -240


def test_week_schedule_change_mid_week_is_prorated(app, make_user, admin_api):
    """Wechselt das Sollzeit-Modell mitten in der Woche (z. B. zum Monatswechsel auf neue
    Sollstunden), wird das Wochensoll tageweise aus altem und neuem Modell gerechnet. Nur das
    allererste Modell gilt für die ganze Woche, in der es beginnt (Wunsch Alexander 11.12.2026)."""
    from datetime import date
    from tests.test_calc import calc
    _, uid = make_user(schedule={"valid_from": "2026-01-01", "mon": 96, "tue": 96, "wed": 96,
                                 "thu": 96, "fri": 96})            # 8 Std./Woche
    r = admin_api.post(f"/api/admin/users/{uid}/schedules",
                       {"valid_from": "2026-12-01", "mon": 240, "tue": 240, "wed": 240,
                        "thu": 240, "fri": 240})                   # ab Di 01.12.: 20 Std./Woche
    assert r.status_code == 200, r.text
    wk = calc(app, uid).weeks(date(2026, 12, 1), date(2026, 12, 1), today=date(2026, 12, 11))[0]
    assert wk["start"] == "2026-11-30" and wk["target"] == 96 + 4 * 240   # Mo alt, Di–Fr neu


def test_first_schedule_mid_week_counts_whole_week(app, make_user):
    """Gab es vorher kein Modell, gilt das erste ab Di 01.12. für die ganze Woche, Eintritt
    und Konto ab 01.12. ebenso: 8 Std./Woche ohne feste Tage, nur Freitag gearbeitet → Soll
    8:00, ausgeglichen (Wunsch Alexander 11.12.2026)."""
    from datetime import date
    from tests.test_calc import add, calc
    sched = dict(PART_8H, valid_from="2026-12-01")
    _, uid = make_user(schedule=sched, tracking_start="2026-12-01")
    with app.state.db.tx() as c:
        c.execute("UPDATE users SET entry_date = '2026-12-01' WHERE id = ?", (uid,))
    add(app.state.db, uid, "2026-12-04T08:00", "2026-12-04T16:00")
    k = calc(app, uid)
    wk = k.weeks(date(2026, 12, 1), date(2026, 12, 1), today=date(2026, 12, 11))[0]
    assert wk["target"] == 480 and wk["diff"] == 0 and wk["account"] == "ja"
    assert k.balance(date(2026, 12, 6))["days"] == 0


def test_week_split_on_change_with_fixed_days(app, make_user, admin_api):
    """Feste Arbeitstage und Wechsel mitten in der Woche: Soll vor und nach dem Wechsel
    getrennt (Wunsch Alexander 14.12.2026). Nur Wochenstunden: eine Summe."""
    from datetime import date
    from tests.test_calc import calc
    # vorher Mo + Di je 4 Std. (feste Tage), ab Mi 02.12. Mi–Fr je 6 Std.
    _, uid = make_user(schedule={"valid_from": "2026-01-01", "mon": 240, "tue": 240})
    r = admin_api.post(f"/api/admin/users/{uid}/schedules",
                       {"valid_from": "2026-12-02", "wed": 360, "thu": 360, "fri": 360})
    assert r.status_code == 200, r.text
    wk = calc(app, uid).weeks(date(2026, 12, 2), date(2026, 12, 2), today=date(2026, 12, 14))[0]
    assert wk["target"] == 480 + 1080
    assert wk["target_split"] == [
        {"from": "2026-11-30", "to": "2026-12-01", "target": 480},
        {"from": "2026-12-02", "to": "2026-12-06", "target": 1080}]
    # nur Wochenstunden: ebenfalls getrennt (Rückmeldung Alexander 14.12.: 40 → 18 Std.)
    _, uid2 = make_user("ben", schedule={"valid_from": "2026-01-01", "mon": 96, "tue": 96,
                                         "wed": 96, "thu": 96, "fri": 96})
    admin_api.post(f"/api/admin/users/{uid2}/schedules",
                   {"valid_from": "2026-12-02", "mon": 240, "tue": 240, "wed": 240, "thu": 240,
                    "fri": 240})
    wk = calc(app, uid2).weeks(date(2026, 12, 2), date(2026, 12, 2), today=date(2026, 12, 14))[0]
    assert wk["target"] == 2 * 96 + 3 * 240
    assert [p["target"] for p in wk["target_split"]] == [2 * 96, 3 * 240]


def test_vacation_reduces_week_target(app, make_user):
    """Urlaub mindert das Soll und zählt nicht als Arbeitszeit (Wunsch Alexander 14.12.2026):
    8 Std./Woche, Mo 07.12. Urlaub, Fr 6:24 gearbeitet → Soll 6:24, Ist 6:24, ausgeglichen."""
    from datetime import date
    from tests.test_calc import add, calc
    api, uid = make_user(schedule=PART_8H, tracking_start="2026-11-30")
    with app.state.db.tx() as c:
        c.execute("INSERT INTO absences (user_id, type_code, start_date, end_date, status,"
                  " created_at) VALUES (?, 'urlaub', '2026-12-07', '2026-12-07', 'genehmigt', 'x')",
                  (uid,))
    add(app.state.db, uid, "2026-12-11T08:00", "2026-12-11T14:24")
    wk = calc(app, uid).weeks(date(2026, 12, 7), date(2026, 12, 7), today=date(2026, 12, 14))[0]
    assert wk["target"] == 384 and wk["worked"] == 384 and wk["credited"] == 96 and wk["diff"] == 0
    rep = api.get("/api/report/month?monat=2026-12").json()
    mo = next(d for d in rep["days"] if d["date"] == "2026-12-07")
    assert mo["credited"] == 96 and mo["net"] == 0
    assert rep["totals"]["credited_full_month"] >= 96
    assert api.get("/api/report/month.pdf?monat=2026-12").status_code == 200
