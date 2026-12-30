"""Sollzeit-Modelle direkt bearbeiten (statt löschen und neu anlegen)."""

from datetime import date

from zeiterfassung.calc import Calculator


def _target(app, uid, d):
    with app.state.db.conn() as c:
        return Calculator(c, uid).days(d, d)[0].target


def test_edit_schedule_changes_hours_and_is_logged(app, make_user, admin_api):
    _, uid = make_user("anna")
    (s,) = admin_api.get(f"/api/admin/users/{uid}/schedules").json()
    assert _target(app, uid, date(2026, 11, 26)) == 480          # Donnerstag
    r = admin_api.put(f"/api/admin/schedules/{s['id']}", {
        "valid_from": "2020-01-01", "mon": 450, "tue": 450, "wed": 450, "vacation_days_per_year": 28,
        "note": "Teilzeit", "fixed_times": {"thu": {"von": "08:00", "bis": "16:00", "pause": 30}}})
    assert r.status_code == 200, r.text
    new = r.json()
    assert new["thu"] == 450 and new["vacation_days_per_year"] == 28 and new["note"] == "Teilzeit"
    assert new["fixed_times"]["thu"]["von"] == "08:00"
    assert len(admin_api.get(f"/api/admin/users/{uid}/schedules").json()) == 1
    assert _target(app, uid, date(2026, 11, 26)) == 450
    paula, _ = make_user("paula", role="partner")
    log = paula.get(f"/api/audit?user_id={uid}").json()
    e = next(x for x in log if x["entity"] == "sollzeit" and x["action"] == "geaendert")
    assert e["old"]["thu"] == 480 and e["new"]["thu"] == 450


def test_edit_schedule_date_conflict_and_validation(make_user, admin_api):
    _, uid = make_user("anna")
    url = f"/api/admin/users/{uid}/schedules"
    second = admin_api.post(url, {"valid_from": "2027-01-01", "weekly_minutes": 1200}).json()["id"]
    # Datum eines anderen Modells
    r = admin_api.put(f"/api/admin/schedules/{second}", {"valid_from": "2020-01-01",
                                                         "weekly_minutes": 1200})
    assert r.status_code == 409
    # ungültige Eingabe
    r = admin_api.put(f"/api/admin/schedules/{second}", {"valid_from": "2027-01-01",
                                                         "weekly_minutes": 1200, "mon": 100})
    assert r.status_code == 422
    assert admin_api.put("/api/admin/schedules/9999", {"valid_from": "2027-01-01",
                                                      "weekly_minutes": 1200}).status_code == 404


def test_locked_months_are_protected(app, make_user, admin_api):
    _, uid = make_user("anna")
    url = f"/api/admin/users/{uid}/schedules"
    (old,) = admin_api.get(url).json()
    newer = admin_api.post(url, {"valid_from": "2027-01-01", "weekly_minutes": 1200}).json()["id"]
    with app.state.db.tx() as c:
        c.execute("INSERT INTO period_locks (month, locked_at, locked_by) VALUES "
                  "('2026-10', '2026-11-05T10:00:00+00:00', NULL)")
    body = {"valid_from": "2020-01-01", "weekly_minutes": 1800}
    r = admin_api.put(f"/api/admin/schedules/{old['id']}", body)
    assert r.status_code == 409 and "2026-10" in r.json()["detail"]
    assert admin_api.delete(f"/api/admin/schedules/{old['id']}").status_code == 409
    # Das spätere Modell betrifft den abgeschlossenen Monat nicht
    r = admin_api.put(f"/api/admin/schedules/{newer}", {"valid_from": "2027-02-01",
                                                        "weekly_minutes": 1500})
    assert r.status_code == 200, r.text
