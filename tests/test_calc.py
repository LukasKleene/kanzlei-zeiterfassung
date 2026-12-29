from datetime import date, datetime

from zeiterfassung.calc import Calculator, required_break
from zeiterfassung.config import TZ
from zeiterfassung.timeutil import to_db


def local(s):
    return datetime.fromisoformat(s).replace(tzinfo=TZ)


def add(db, uid, start, end):
    with db.tx() as c:
        c.execute("INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, "
                  "updated_at) VALUES (?, ?, ?, 'manuell', 'x', 'x')",
                  (uid, to_db(local(start)), to_db(local(end)) if end else None))


def calc(app, uid, now="2026-12-31T12:00"):
    from zeiterfassung.db import connect
    c = connect(app.state.db.path)
    return Calculator(c, uid, now=local(now))


def test_required_break():
    assert required_break(360) == 0
    assert required_break(361) == 30
    assert required_break(540) == 30
    assert required_break(541) == 45


def test_day_with_break(app, make_user):
    _, uid = make_user()
    db = app.state.db
    add(db, uid, "2026-11-30T08:00", "2026-11-30T12:00")
    add(db, uid, "2026-11-30T12:30", "2026-11-30T17:00")
    d = calc(app, uid).days(date(2026, 11, 30), date(2026, 11, 30))[0]
    assert d.worked == 510 and d.breaks == 30 and d.missing_break == 0
    assert d.target == 480 and d.diff == 30
    assert d.hints == []


def test_missing_break_hint_and_short_breaks(app, make_user):
    _, uid = make_user()
    db = app.state.db
    # 7 h mit zwei 10-Minuten-Unterbrechungen: zählen nicht als Pause (§ 4: mind. 15 Min.)
    add(db, uid, "2026-11-30T08:00", "2026-11-30T10:20")
    add(db, uid, "2026-11-30T10:30", "2026-11-30T12:50")
    add(db, uid, "2026-11-30T13:00", "2026-11-30T15:20")
    d = calc(app, uid).days(date(2026, 11, 30), date(2026, 11, 30))[0]
    assert d.worked == 420 and d.breaks == 20
    assert d.qualifying_breaks == 0 and d.missing_break == 30
    assert d.deducted == 0                       # Standard: nicht abziehen
    # keine gesetzlichen Hinweistexte mehr (Wunsch der Kanzlei), nur die Berechnung
    assert d.hints == []


def test_stamped_break_counts_as_displayed_minutes(app, make_user):
    """Gestempelte Pause 12:00:40–12:15:10 wird als 12:00–12:15 angezeigt und muss als
    15-Minuten-Pause zählen (vorher 14 Min. -> Warnung trotz Pause)."""
    _, uid = make_user()
    db = app.state.db
    add(db, uid, "2026-11-30T08:00:05", "2026-11-30T12:00:40")
    add(db, uid, "2026-11-30T12:15:10", "2026-11-30T15:00:20")
    add(db, uid, "2026-11-30T15:15:50", "2026-11-30T17:30:00")
    d = calc(app, uid).days(date(2026, 11, 30), date(2026, 11, 30))[0]
    assert d.qualifying_breaks == 30 and d.missing_break == 0
    assert not any("6 Stunden am Stück" in h for h in d.hints)


def test_auto_deduct_capped(app, make_user):
    _, uid = make_user()
    db = app.state.db
    with db.tx() as c:
        c.execute("UPDATE settings SET value = '1' WHERE key = 'pausen_automatisch_abziehen'")
    add(db, uid, "2026-11-30T08:00", "2026-11-30T14:10")   # 6:10 ohne Pause
    d = calc(app, uid).days(date(2026, 11, 30), date(2026, 11, 30))[0]
    assert d.missing_break == 30 and d.deducted == 10 and d.net == 360


def test_holiday_and_weekend_target(app, make_user):
    _, uid = make_user()
    days = calc(app, uid).days(date(2026, 12, 24), date(2026, 12, 27))
    assert [d.target for d in days] == [480, 0, 0, 0]   # Do, Fr (1. Weihnachtstag), Sa, So
    assert days[1].holiday == "1. Weihnachtstag"


def test_special_day_half(app, make_user):
    _, uid = make_user()
    with app.state.db.tx() as c:
        c.execute("INSERT INTO special_days VALUES ('2026-12-24', 'Heiligabend', 0.5)")
    d = calc(app, uid).days(date(2026, 12, 24), date(2026, 12, 24))[0]
    assert d.target == 240 and d.special == "Heiligabend"


def test_part_time_and_schedule_change(app, make_user, admin_api):
    _, uid = make_user(schedule={"valid_from": "2026-01-01", "mon": 240, "wed": 240})
    r = admin_api.post(f"/api/admin/users/{uid}/schedules",
                       {"valid_from": "2026-12-01", "mon": 480, "tue": 480})
    assert r.status_code == 200
    k = calc(app, uid)
    nov = k.days(date(2026, 11, 30), date(2026, 11, 30))[0]     # Montag, altes Modell
    dec = k.days(date(2026, 12, 1), date(2026, 12, 1))[0]       # Dienstag, neues Modell
    assert nov.target == 240 and dec.target == 480


def test_midnight_split_and_rest_period(app, make_user):
    _, uid = make_user()
    db = app.state.db
    add(db, uid, "2026-11-26T20:00", "2026-11-27T01:00")
    add(db, uid, "2026-11-27T08:00", "2026-11-27T12:00")
    days = calc(app, uid).days(date(2026, 11, 26), date(2026, 11, 27))
    assert days[0].worked == 240 and days[1].worked == 60 + 240
    assert not any("Ruhezeit" in h for h in days[1].hints)


def test_balance_with_booking_and_tracking_start(app, make_user, admin_api):
    _, uid = make_user(tracking_start="2026-11-30")
    db = app.state.db
    add(db, uid, "2026-11-27T08:00", "2026-11-27T18:00")  # vor Erfassungsbeginn: zählt nicht
    add(db, uid, "2026-11-30T08:00", "2026-11-30T12:00")
    add(db, uid, "2026-11-30T12:30", "2026-11-30T17:30")
    admin_api.post(f"/api/admin/users/{uid}/bookings",
                   {"date": "2026-11-30", "minutes": 600, "kind": "startsaldo",
                    "reason": "Übernahme aus Excel"})
    b = calc(app, uid).balance(date(2026, 11, 30))
    assert b["days"] == 60 and b["bookings"] == 600 and b["total"] == 660


def test_dst_day_length(app, make_user):
    _, uid = make_user()
    add(app.state.db, uid, "2026-10-25T00:00", "2026-10-25T23:59")  # 25-Stunden-Tag
    d = calc(app, uid).days(date(2026, 10, 25), date(2026, 10, 25))[0]
    assert d.worked == 24 * 60 + 59


def test_approved_vacation_credits_target(app, make_user):
    _, uid = make_user()
    with app.state.db.tx() as c:
        c.execute("INSERT INTO absences (user_id, type_code, start_date, end_date, end_half, status,"
                  " created_at) VALUES (?, 'urlaub', '2026-11-30', '2026-12-01', 1, 'genehmigt', 'x')",
                  (uid,))
    days = calc(app, uid).days(date(2026, 11, 30), date(2026, 12, 1))
    assert days[0].credited == 480 and days[0].diff == 0
    assert days[1].credited == 240 and days[1].diff == -240


def test_pdf_text_wrap_fits_width():
    from zeiterfassung.pdf import text_width, wrap
    name = "Mustermann, Beispielhaber, Musterfrau, Wäldner Rechtsanwälte und Notare"
    assert abs(text_width("Arbeitszeitnachweis", 16, bold=True) - 153.824) < 0.01   # Adobe-Metrik
    lines = wrap(name, 9.5, 200)
    assert len(lines) == 2 and " ".join(lines) == name
    assert all(text_width(line, 9.5) <= 200 for line in lines)


def test_weeks_with_balance_after(app, make_user, admin_api):
    """Je abgeschlossener Woche: Überstunden der Woche und Kontostand nach dem Sonntag."""
    _, uid = make_user(tracking_start="2026-12-02")   # Mittwoch -> Konto ab Mo 30.11.
    db = app.state.db
    add(db, uid, "2026-11-23T08:00", "2026-11-23T18:00")  # Woche vor Kontostart
    for day in ("30", "01", "02", "03", "04"):
        m = "11" if day == "30" else "12"
        add(db, uid, f"2026-{m}-{day}T08:00", f"2026-{m}-{day}T17:00")   # 9 h = +1 h
    add(db, uid, "2026-12-07T08:00", "2026-12-07T12:00")               # Woche 2: nur 4 h
    r = admin_api.post(f"/api/admin/users/{uid}/bookings",
                       {"date": "2026-12-02", "minutes": 600, "kind": "startsaldo", "reason": "Start"})
    assert r.status_code == 200, r.text
    k = calc(app, uid, now="2026-12-16T12:00")
    weeks = k.weeks(date(2026, 11, 23), date(2026, 12, 20), date(2026, 12, 16), with_balance=True)
    by = {w["start"]: w for w in weeks}
    assert by["2026-11-23"]["balance_after"] is None              # vor Start Konto
    assert by["2026-11-30"]["diff"] == 300
    assert by["2026-11-30"]["balance_after"] == 900                # 600 Start + 300
    assert by["2026-12-07"]["diff"] == 240 - 2400
    assert by["2026-12-07"]["balance_after"] == 900 + 240 - 2400
    assert by["2026-12-14"]["balance_after"] is None              # Woche läuft noch
    for w in weeks[1:3]:
        assert w["balance_after"] == k.balance(date.fromisoformat(w["end"]))["total"]
    assert "balance_after" not in k.weeks(date(2026, 11, 30), date(2026, 11, 30))[0]
