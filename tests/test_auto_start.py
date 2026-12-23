"""Überstundenkonto automatisch ab der ersten Zeiteintragung (Wunsch Alexander 23.12.2026)."""

from datetime import date

import pytest

from tests.test_calc import add, calc

FULL = [("08:00", "12:00"), ("12:30", "16:30")]


def work(db, uid, *days):
    for d in days:
        for a, b in FULL:
            add(db, uid, f"{d}T{a}", f"{d}T{b}")


def auto(admin_api, uid, minutes=0):
    r = admin_api.put(f"/api/admin/users/{uid}/startsaldo", {"auto": True, "minutes": minutes})
    assert r.status_code == 200, r.text
    return r.json()["changed"]


def person(admin_api, uid):
    return next(u for u in admin_api.get("/api/admin/users").json() if u["id"] == uid)


@pytest.fixture
def mia(app, admin_api, make_user):
    """Erste Eintragung am Mittwoch, 09.12.2026; bisheriger Stichtag 01.12."""
    api, uid = make_user("mia", tracking_start="2026-12-01")
    work(app.state.db, uid, "2026-12-09", "2026-12-10", "2026-12-11")
    return api, uid


def test_start_mid_week_has_no_minus(app, admin_api, mia):
    api, uid = mia
    # fester Stichtag bleibt unverändert, bis umgestellt wird (Mo 30.11. – Di 08.12. = 7 Tage)
    assert calc(app, uid).balance(date(2026, 12, 13))["total"] == -7 * 480
    assert auto(admin_api, uid)
    c = calc(app, uid)
    assert c.account_start() == date(2026, 12, 9)
    assert c.balance(date(2026, 12, 13))["total"] == 0
    before, wk = c.weeks(date(2026, 12, 1), date(2026, 12, 13), date(2026, 12, 20),
                         with_balance=True)
    assert (before["account"], before["target"], before["balance_after"]) == ("nein", 0, None)
    assert wk["target"] == 3 * 480 and wk["worked"] == 3 * 480 and wk["diff"] == 0
    assert wk["account_begin"] == "2026-12-09" and wk["account"] == "ja"
    assert wk["balance_after"] == 0
    # danach wird normal gerechnet: nächste Woche nichts gearbeitet
    assert c.balance(date(2026, 12, 20))["total"] == -5 * 480
    # Monatssummen: Soll ohne die Tage vor dem Beginn (09.–11. und Folgetage)
    rep = api.get("/api/report/month?monat=2026-12").json()
    assert rep["weeks"][1]["account_begin"] == "2026-12-09"
    assert rep["totals"]["target_full_month"] == sum(
        d["target"] for d in rep["days"] if d["date"] >= "2026-12-09")
    assert api.get("/api/report/month.pdf?monat=2026-12").status_code == 200


def test_startsaldo_kept_when_start_moves(app, admin_api, mia):
    _, uid = mia
    auto(admin_api, uid, 600)
    assert calc(app, uid).balance(date(2026, 12, 13))["total"] == 600
    # frühere Zeit nachgetragen: Beginn rückt vor, Tage dazwischen (Di 08.12.) zählen mit
    work(app.state.db, uid, "2026-12-07")
    c = calc(app, uid)
    assert c.account_start() == date(2026, 12, 7)
    assert c.balance(date(2026, 12, 13))["total"] == 600 - 480
    wk = c.weeks(date(2026, 12, 7), date(2026, 12, 7), date(2026, 12, 20), with_balance=True)[0]
    assert wk["account_begin"] is None and wk["balance_after"] == 600 - 480
    # erste Eintragungen gelöscht: Beginn rückt nach hinten, Startsaldo bleibt
    with app.state.db.tx() as con:
        con.execute("UPDATE time_entries SET deleted_at = 'x' WHERE user_id = ? "
                    "AND start_utc < '2026-12-10'", (uid,))
    c = calc(app, uid)
    assert c.account_start() == date(2026, 12, 10)
    assert c.balance(date(2026, 12, 13))["total"] == 600
    wk = c.weeks(date(2026, 12, 7), date(2026, 12, 7), date(2026, 12, 20), with_balance=True)[0]
    assert wk["balance_after"] == 600


def test_other_bookings_still_count_by_date(app, admin_api, mia):
    _, uid = mia
    auto(admin_api, uid, 600)
    r = admin_api.post(f"/api/admin/users/{uid}/bookings", {
        "date": "2026-12-15", "minutes": -120, "kind": "auszahlung", "reason": "Auszahlung"})
    assert r.status_code == 200
    c = calc(app, uid)
    assert c.balance(date(2026, 12, 13))["total"] == 600
    weeks = c.weeks(date(2026, 12, 7), date(2026, 12, 20), date(2026, 12, 21), with_balance=True)
    assert [w["balance_after"] for w in weeks] == [600, 600 - 120 - 5 * 480]


def test_no_entries_no_minus(app, admin_api, make_user):
    api, uid = make_user("tom", tracking_start="2026-01-01")
    auto(admin_api, uid, 90)
    c = calc(app, uid)
    assert c.balance(date(2026, 12, 30))["total"] == 90
    assert c.weeks(date(2026, 12, 7), date(2026, 12, 7), date(2026, 12, 30))[0]["account"] == "nein"
    assert api.get("/api/clock/status").json()["balance_until_last_week"] == 90
    assert person(admin_api, uid)["first_entry"] is None


def test_entries_before_first_schedule(app, admin_api, make_user):
    """Nachgetragene Zeiten vor dem ersten Sollzeit-Modell sind nicht komplett Überstunden."""
    sched = {"valid_from": "2026-12-16", "mon": 480, "tue": 480, "wed": 480, "thu": 480,
             "fri": 480, "vacation_days_per_year": 30}
    _, uid = make_user("ida", schedule=sched, tracking_start="2026-12-16")
    work(app.state.db, uid, "2026-12-10", "2026-12-11")
    auto(admin_api, uid)
    assert calc(app, uid).balance(date(2026, 12, 13))["total"] == 0


def test_switch_and_defaults(app, admin_api, mia):
    _, uid = mia
    assert not person(admin_api, uid)["tracking_auto"]
    assert auto(admin_api, uid) and not auto(admin_api, uid)       # zweites Mal: nichts zu tun
    p = person(admin_api, uid)
    assert p["tracking_auto"] and p["first_entry"] == "2026-12-09"
    assert p["tracking_start"] == "2026-12-01"                     # Urlaubskonto unverändert
    # zurück auf festen Stichtag, auch auf denselben wie vorher
    r = admin_api.put("/api/admin/startsalden", [
        {"user_id": uid, "stichtag": "2026-12-01", "minutes": 0}])
    assert r.json()["changed"] == 1
    assert not person(admin_api, uid)["tracking_auto"]
    # weder Stichtag noch automatisch
    r = admin_api.put(f"/api/admin/users/{uid}/startsaldo", {"minutes": 0})
    assert r.status_code == 422
    # neue Person ohne Stichtag: automatisch
    r = admin_api.post("/api/admin/users", {"username": "neu", "display_name": "Neu"})
    assert r.json()["user"]["tracking_auto"] is True
