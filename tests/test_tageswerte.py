"""Überstunden je Tag gegen das Tagessoll und Summe seit Montag (Wunsch Alexander 30.12.2026)."""
from datetime import date

from test_calc import add, calc

from zeiterfassung.pdf import month_report_pdf

D = date


def _days(k, start, end, today):
    return {d.date.isoformat(): d for d in k.days_with_diffs(start, end, today)}


def test_average_day_and_week_sum(app, make_user):
    """Nur Wochenstunden: Tagesdurchschnitt; die Summe am Sonntag ist der Wochenwert."""
    _, uid = make_user()
    db = app.state.db
    add(db, uid, "2026-11-30T08:00", "2026-11-30T17:00")     # Mo +1:00
    add(db, uid, "2026-12-01T08:00", "2026-12-01T15:30")     # Di -0:30
    add(db, uid, "2026-12-05T10:00", "2026-12-05T12:00")     # Sa +2:00, Mi-Fr nichts
    k = calc(app, uid, now="2026-12-16T12:00")
    # Zeitraum beginnt mitten in der Woche: die Summe zählt trotzdem ab Montag im Vormonat
    d = _days(k, D(2026, 12, 1), D(2026, 12, 20), D(2026, 12, 16))
    assert min(d) == "2026-12-01"
    assert (d["2026-12-01"].day_diff, d["2026-12-01"].week_diff) == (-30, 30)
    assert d["2026-12-02"].day_diff == -480
    assert d["2026-12-05"].day_diff == 120
    w = k.weeks(D(2026, 11, 30), D(2026, 11, 30), D(2026, 12, 16))[0]
    assert d["2026-12-06"].week_diff == w["diff"] == 30 - 3 * 480 + 120
    assert d["2026-12-07"].week_diff == -480                  # neue Woche beginnt bei 0
    assert d["2026-12-17"].day_diff is None and d["2026-12-17"].week_diff is None


def test_different_days_vacation_and_missing_end(app, make_user, admin_api):
    _, uid = make_user(schedule={"valid_from": "2020-01-01", "wed": 480, "thu": 360,
                                 "vacation_days_per_year": 30})
    db = app.state.db
    add(db, uid, "2026-12-02T08:00", "2026-12-02T16:30")
    add(db, uid, "2026-12-03T08:00", "2026-12-03T14:20")
    with db.tx() as c:
        c.execute("INSERT INTO absences (user_id, type_code, start_date, end_date, status, created_at) "
                  "VALUES (?, 'urlaub', '2026-12-09', '2026-12-09', 'genehmigt', 'x')", (uid,))
    add(db, uid, "2026-12-10T08:00", "2026-12-10T08:00")     # Ausstempeln vergessen
    k = calc(app, uid, now="2026-12-16T12:00")
    d = _days(k, D(2026, 11, 30), D(2026, 12, 13), D(2026, 12, 16))
    assert (d["2026-11-30"].day_diff, d["2026-11-30"].week_diff) == (0, 0)
    assert (d["2026-12-02"].day_diff, d["2026-12-02"].week_diff) == (30, 30)
    assert (d["2026-12-03"].day_diff, d["2026-12-03"].week_diff) == (20, 50)
    assert (d["2026-12-09"].due, d["2026-12-09"].day_diff) == (0, 0)
    assert d["2026-12-10"].day_diff is None
    assert d["2026-12-11"].week_diff is None


def test_no_minus_before_first_entry(app, make_user, admin_api):
    _, uid = make_user()
    r = admin_api.put(f"/api/admin/users/{uid}/startsaldo", {"auto": True, "stichtag": None,
                                                              "minutes": 0, "reason": None})
    assert r.status_code == 200, r.text
    add(app.state.db, uid, "2026-12-02T08:00", "2026-12-02T17:00")
    k = calc(app, uid, now="2026-12-16T12:00")
    d = _days(k, D(2026, 11, 30), D(2026, 12, 6), D(2026, 12, 16))
    assert d["2026-12-01"].day_diff is None
    assert d["2026-12-02"].week_diff == 60


def test_report_status_and_pdf(app, make_user):
    api, uid = make_user()
    add(app.state.db, uid, "2026-11-04T08:00", "2026-11-04T16:20")
    rep = api.get("/api/report/month?monat=2026-11").json()
    day = next(d for d in rep["days"] if d["date"] == "2026-11-04")
    assert (day["due"], day["day_diff"]) == (480, 20)
    pdf = month_report_pdf(rep, "Kanzlei")
    assert b"(+/- Tag)" in pdf and b"(+0:20)" in pdf
    assert "day_diff" in api.get("/api/clock/status").json()["today"]
