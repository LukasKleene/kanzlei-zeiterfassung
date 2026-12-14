"""Feste Arbeitstage, Wochenstunden frei darauf verteilt (Wunsch Alexander 14.12.2026),
z. B. Mo/Di/Do zusammen 18 Std. – an welchem dieser Tage wie lange gearbeitet wird, ist frei."""

from datetime import date

from zeiterfassung.db import connect
from zeiterfassung.holidays import holiday_name
from zeiterfassung.vacation import Person

from test_calc import add, calc


def sched(weekly=18 * 60, workdays=("mon", "tue", "thu"), **kw) -> dict:
    return {"valid_from": "2020-01-01", "weekly_minutes": weekly, "workdays": list(workdays),
            "vacation_days_per_year": 18, **kw}


def test_weekly_hours_spread_over_workdays(make_user, admin_api):
    _, uid = make_user("anna", schedule=sched())
    (s,) = admin_api.get(f"/api/admin/users/{uid}/schedules").json()
    assert [s[d] for d in ("mon", "tue", "wed", "thu", "fri", "sat", "sun")] == [360, 360, 0, 360, 0, 0, 0]
    assert s["workdays"] == ["mon", "tue", "thu"]
    # ungerade Wochenstunden: Restminuten auf die ersten Tage
    _, uid2 = make_user("bert", schedule=sched(weekly=1000, workdays=("thu", "mon", "fri")))
    (s,) = admin_api.get(f"/api/admin/users/{uid2}/schedules").json()
    assert (s["mon"], s["thu"], s["fri"]) == (334, 333, 333) and s["workdays"] == ["mon", "thu", "fri"]


def test_week_is_settled_as_a_whole(app, make_user):
    _, uid = make_user("anna", schedule=sched())
    db = app.state.db
    # 18 Std. ungleich verteilt: Mo 10, Di 2, Do 6 – und ein Mittwoch (kein Arbeitstag) zählt mit
    add(db, uid, "2026-11-16T08:00", "2026-11-16T18:00")
    add(db, uid, "2026-11-17T08:00", "2026-11-17T10:00")
    add(db, uid, "2026-11-18T08:00", "2026-11-18T09:00")
    add(db, uid, "2026-11-19T08:00", "2026-11-19T13:00")
    (w,) = calc(app, uid).weeks(date(2026, 11, 16), date(2026, 11, 16))
    assert w["target"] == 18 * 60 and w["diff"] == 0


def test_holiday_reduces_week_only_on_a_workday(app, make_user):
    _, uid = make_user("anna", schedule=sched())
    assert holiday_name(date(2026, 5, 14)) and holiday_name(date(2026, 12, 25))
    k = calc(app, uid)
    # Christi Himmelfahrt (Do, Arbeitstag): 18 − 18/3 = 12 Std.
    assert k.weeks(date(2026, 5, 11), date(2026, 5, 11))[0]["target"] == 12 * 60
    # 1. Weihnachtstag (Fr, kein Arbeitstag): volles Soll
    assert k.weeks(date(2026, 12, 21), date(2026, 12, 21))[0]["target"] == 18 * 60


def test_vacation_counts_only_workdays_and_reduces_target(app, make_user, admin_api):
    anna, uid = make_user("anna", schedule=sched())
    p = Person(connect(app.state.db.path), uid)
    row = {"start_date": "2026-06-08", "end_date": "2026-06-14", "start_half": 0, "end_half": 0}
    assert sorted(p.days_of(row)) == [date(2026, 6, 8), date(2026, 6, 9), date(2026, 6, 11)]
    assert p.presence(date(2026, 6, 10), []) == []          # Mittwoch: nicht da
    assert p.presence(date(2026, 6, 9), []) != []
    r = admin_api.post("/api/absences", {"type_code": "urlaub", "start_date": "2026-06-08",
                                         "end_date": "2026-06-08", "user_id": uid})
    assert r.status_code == 200, r.text
    with app.state.db.tx() as c:
        c.execute("UPDATE absences SET status = 'genehmigt'")
    (w,) = calc(app, uid).weeks(date(2026, 6, 8), date(2026, 6, 8))
    assert w["target"] == 12 * 60


def test_validation(make_user, admin_api):
    _, uid = make_user("anna")
    url = f"/api/admin/users/{uid}/schedules"
    # Arbeitstage und Stunden je Tag zugleich
    r = admin_api.post(url, sched(mon=360, tue=360, thu=360) | {"valid_from": "2027-01-04"})
    assert r.status_code == 422 and "frei verteilt" in r.text
    # feste Zeiten an einem Tag, der kein Arbeitstag ist
    r = admin_api.post(url, sched(fixed_times={"wed": {"von": "08:00", "bis": "14:00", "pause": 0}})
                       | {"valid_from": "2027-01-04"})
    assert r.status_code == 422 and "Mi" in r.text
    assert admin_api.post(url, sched(workdays=("xyz",)) | {"valid_from": "2027-01-04"}).status_code == 422
    # feste Zeiten an einem Arbeitstag: Rest auf die übrigen Arbeitstage
    r = admin_api.post(url, sched(fixed_times={"thu": {"von": "08:00", "bis": "12:00", "pause": 0}})
                       | {"valid_from": "2027-01-04"})
    assert r.status_code == 200, r.text
    s = next(x for x in admin_api.get(url).json() if x["valid_from"] == "2027-01-04")
    assert (s["mon"], s["tue"], s["wed"], s["thu"], s["fri"]) == (420, 420, 0, 240, 0)


def test_edit_keeps_and_clears_workdays(make_user, admin_api):
    _, uid = make_user("anna", schedule=sched())
    (s,) = admin_api.get(f"/api/admin/users/{uid}/schedules").json()
    r = admin_api.put(f"/api/admin/schedules/{s['id']}", sched(weekly=20 * 60, workdays=("mon", "wed")))
    assert r.status_code == 200, r.text
    (s,) = admin_api.get(f"/api/admin/users/{uid}/schedules").json()
    assert (s["mon"], s["wed"], s["workdays"]) == (600, 600, ["mon", "wed"])
    r = admin_api.put(f"/api/admin/schedules/{s['id']}", {"valid_from": "2020-01-01", "weekly_minutes": 1200})
    assert r.status_code == 200, r.text
    (s,) = admin_api.get(f"/api/admin/users/{uid}/schedules").json()
    assert s["workdays"] is None and s["mon"] == 240 and s["fri"] == 240
