"""Urlaub-Start: Urlaubsstände aller Personen bei Einführung übernehmen (0.2.27)."""

from datetime import date

from conftest import FULLTIME


def _rows(api, year=2026):
    r = api.get(f"/api/vacation/start?jahr={year}")
    assert r.status_code == 200, r.text
    return {x["display_name"]: x for x in r.json()["rows"]}


def _audit(tmp_path, action):
    from zeiterfassung.db import connect
    conn = connect(tmp_path / "zeiterfassung.sqlite3")
    try:
        return conn.execute("SELECT * FROM audit_log WHERE action = ?", (action,)).fetchall()
    finally:
        conn.close()


def _save(api, rows, **kw):
    return api.put("/api/vacation/start", {"year": 2026, "rows": rows, **kw})


def test_model_starts_at_go_live(admin_api, make_user, tmp_path):
    """Modell erst ab 01.12.2026, ohne Urlaubstage: Anspruch wird fürs ganze Jahr angeglichen,
    Urlaubstage gelten ohne neues Modell auch 2027."""
    sched = dict(FULLTIME, valid_from="2026-12-01", vacation_days_per_year=None)
    _, uid = make_user("mia", schedule=sched, tracking_start="2026-12-01")
    r = _save(admin_api, [{"user_id": uid, "days_per_year": 30, "carry": 4, "taken": 22,
                           "open_days": 12}])
    assert r.status_code == 200, r.text
    assert r.json()["changed"] == 1
    st = _rows(admin_api)["Mia"]
    assert st["days_per_year"] == 30
    assert st["carried_over"] == 4 and st["taken_before"] == 22
    assert st["entitlement"] == 30
    assert st["open_at_start"] == 12
    # 2027: voller Anspruch aus dem Modell, Übertrag = Rest 2026
    acc = admin_api.get(f"/api/vacation/account?jahr=2027&user_id={uid}").json()
    assert acc["entitlement"] == 30
    assert acc["carried_over"] == 12
    # protokolliert
    assert len(_audit(tmp_path, "uebernahme_gesetzt")) == 1
    # unverändert erneut speichern → nichts geändert, nichts doppelt
    r = _save(admin_api, [{"user_id": uid, "days_per_year": 30, "carry": 4, "taken": 22,
                           "open_days": 12}])
    assert r.json()["changed"] == 0
    assert _rows(admin_api)["Mia"]["open_at_start"] == 12


def test_deviation_booked_only_on_request(admin_api, make_user):
    _, uid = make_user("mia")
    row = {"user_id": uid, "days_per_year": 28, "carry": 3, "taken": 20, "open_days": 10}
    assert _save(admin_api, [row]).status_code == 200
    st = _rows(admin_api)["Mia"]
    assert st["entitlement"] == 28 and st["open_at_start"] == 11   # 3 + 28 − 20
    assert _save(admin_api, [row], book_deviation=True).status_code == 200
    st = _rows(admin_api)["Mia"]
    assert st["open_at_start"] == 10
    # Korrigieren ersetzt die frühere Buchung statt sie zu addieren
    row["taken"] = 21
    row["open_days"] = 10
    assert _save(admin_api, [row], book_deviation=True).status_code == 200
    st = _rows(admin_api)["Mia"]
    assert st["open_at_start"] == 10 and st["taken_before"] == 21


def test_two_decimals_and_rights(admin_api, make_user):
    api, uid = make_user("mia")
    r = _save(admin_api, [{"user_id": uid, "days_per_year": 30, "carry": 1.333, "taken": 0}])
    assert r.status_code == 400
    assert api.get("/api/vacation/start").status_code == 403
    r = _save(api, [{"user_id": uid, "days_per_year": 30, "taken": 0}])
    assert r.status_code == 403


def test_no_schedule(admin_api, make_user):
    _, uid = make_user("mia", schedule=None)
    st = _rows(admin_api)["Mia"]
    assert st["has_schedule"] is False
    r = _save(admin_api, [{"user_id": uid, "days_per_year": 30, "taken": 0}])
    assert r.status_code == 400 and "Sollzeit" in r.json()["detail"]


def test_part_year_entry(admin_api, make_user):
    """Eintritt 01.07.2026: Anspruch 2026 anteilig (6/12), 2027 voll."""
    _, uid = make_user("mia", tracking_start="2026-12-01")
    from zeiterfassung.db import connect  # noqa: F401
    r = admin_api.get("/api/admin/users").json()
    u = next(x for x in r if x["id"] == uid)
    assert admin_api.put(f"/api/admin/users/{uid}", {
        "display_name": u["display_name"], "role": "employee", "is_admin": False, "active": True,
        "entry_date": "2026-07-01", "tracking_start": "2026-12-01"}).status_code == 200
    assert _save(admin_api, [{"user_id": uid, "days_per_year": 30, "taken": 5}]).status_code == 200
    st = _rows(admin_api)["Mia"]
    assert st["months"] == 6 and st["entitlement"] == 15 and st["open_at_start"] == 10
    acc = admin_api.get(f"/api/vacation/account?jahr=2027&user_id={uid}").json()
    assert acc["entitlement"] == 30
    assert date(2027, 1, 1)
