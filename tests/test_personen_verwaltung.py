"""Personen löschen, Überstunden-Startsaldo ab Stichtag, Testdaten löschen (0.2.25)."""

from conftest import Api


def _users(admin_api):
    return {u["username"]: u for u in admin_api.get("/api/admin/users").json()}


def _audit(tmp_path, action):
    from zeiterfassung.db import connect
    conn = connect(tmp_path / "zeiterfassung.sqlite3")
    try:
        return conn.execute("SELECT * FROM audit_log WHERE action = ?", (action,)).fetchall()
    finally:
        conn.close()


def _make_partner(app, admin_api, make_user):
    api, pid = make_user("paula", role="partner")
    r = admin_api.put(f"/api/admin/users/{pid}", {
        "display_name": "Paula", "role": "partner", "is_admin": True, "active": True,
        "tracking_start": "2026-01-01"})
    assert r.status_code == 200, r.text
    return api, pid


def test_list_contains_groups(admin_api, make_user):
    _, uid = make_user("mia")
    r = admin_api.post("/api/org-groups", {"name": "Empfang", "member_ids": [uid]})
    assert r.status_code == 200, r.text
    assert [g["name"] for g in _users(admin_api)["mia"]["groups"]] == ["Empfang"]


def test_delete_and_restore(app, admin_api, make_user, tmp_path):
    api, uid = make_user("mia")
    assert api.post("/api/clock/start").status_code == 200
    # eingestempelt → Löschen abgelehnt
    r = admin_api.post(f"/api/admin/users/{uid}/delete", {"confirm": "LÖSCHEN"})
    assert r.status_code == 409, r.text
    assert api.post("/api/clock/stop").status_code == 200
    assert admin_api.post(f"/api/admin/users/{uid}/delete", {"confirm": "ja"}).status_code == 400
    r = admin_api.post(f"/api/admin/users/{uid}/delete", {"confirm": "löschen"})
    assert r.status_code == 200, r.text
    u = _users(admin_api)["mia"]
    assert u["deleted_at"] and not u["active"]
    # abgemeldet und keine Anmeldung mehr möglich
    assert api.get("/api/me").status_code == 401
    assert Api(app).c.post("/api/auth/login", json={"username": "mia", "password": "Mein-Passwort-1"}).status_code == 401
    # nicht mehr in der Personenauswahl
    assert uid not in [p["id"] for p in admin_api.get("/api/people").json()]
    # Benutzername bleibt reserviert, mit Hinweis
    r = admin_api.post("/api/admin/users", {"username": "Mia", "display_name": "Mia Neu",
                                            "tracking_start": "2026-01-01"})
    assert r.status_code == 409 and "gelöschten" in r.json()["detail"]
    # Stammdaten ändern geht nicht mehr
    r = admin_api.put(f"/api/admin/users/{uid}", {"display_name": "Mia", "role": "employee",
                                                  "is_admin": False, "active": True,
                                                  "tracking_start": "2026-01-01"})
    assert r.status_code == 409
    assert _audit(tmp_path, "geloescht")
    # wiederherstellen: bleibt inaktiv
    r = admin_api.post(f"/api/admin/users/{uid}/restore")
    assert r.status_code == 200, r.text
    u = _users(admin_api)["mia"]
    assert not u["deleted_at"] and not u["active"]


def test_delete_self_and_last_admin(admin_api):
    me = _users(admin_api)["admin"]
    r = admin_api.post(f"/api/admin/users/{me['id']}/delete", {"confirm": "LÖSCHEN"})
    assert r.status_code == 409


def test_delete_withdraws_open_requests(admin_api, make_user):
    api, uid = make_user("mia")
    r = api.post("/api/absences", {"type_code": "urlaub", "start_date": "2027-03-01",
                                   "end_date": "2027-03-02"})
    assert r.status_code in (200, 201), r.text
    assert admin_api.post(f"/api/admin/users/{uid}/delete", {"confirm": "LÖSCHEN"}).status_code == 200
    rows = admin_api.get(f"/api/absences?user_id={uid}").json()
    assert rows and all(a["status"] == "storniert" for a in rows)


def test_startsaldo(admin_api, make_user, tmp_path):
    api, uid = make_user("mia", tracking_start="2026-01-01")
    r = admin_api.put(f"/api/admin/users/{uid}/startsaldo",
                      {"stichtag": "2026-11-02", "minutes": 750})
    assert r.status_code == 200 and r.json()["changed"], r.text
    u = _users(admin_api)["mia"]
    assert u["tracking_start"] == "2026-11-02" and u["startsaldo"] == 750
    b = admin_api.get(f"/api/admin/users/{uid}/bookings").json()
    assert [(x["date"], x["minutes"], x["kind"]) for x in b] == [("2026-11-02", 750, "startsaldo")]
    # erneut setzen ersetzt den alten Startsaldo
    r = admin_api.put("/api/admin/startsalden", [
        {"user_id": uid, "stichtag": "2026-12-01", "minutes": -90, "reason": "Liste Nov."}])
    assert r.status_code == 200 and r.json()["changed"] == 1, r.text
    b = admin_api.get(f"/api/admin/users/{uid}/bookings").json()
    assert [(x["date"], x["minutes"]) for x in b] == [("2026-12-01", -90)]
    # unverändert → nichts protokolliert
    r = admin_api.put("/api/admin/startsalden", [
        {"user_id": uid, "stichtag": "2026-12-01", "minutes": -90}])
    assert r.json()["changed"] == 0
    assert len(_audit(tmp_path, "startsaldo_gesetzt")) == 2
    # Saldo der Person: Startsaldo ist enthalten
    from datetime import date
    from zeiterfassung.calc import Calculator
    from zeiterfassung.db import connect
    conn = connect(tmp_path / "zeiterfassung.sqlite3")
    try:
        calc = Calculator(conn, uid)
        # Tage vor der Stichtag-Woche zählen nicht mehr, nur der Startsaldo
        assert calc.balance(date(2026, 11, 29), bookings_until=date(2026, 12, 1))["total"] == -90
        # ab Montag der Stichtag-Woche laufen die Tage dazu (Mo 30.11. + Di 01.12., nichts gearbeitet)
        assert calc.balance(date(2026, 12, 1))["total"] == -90 - 2 * 480
    finally:
        conn.close()


def test_reset_test_data(app, admin_api, make_user, tmp_path):
    papi, pid = _make_partner(app, admin_api, make_user)
    api, uid = make_user("mia")
    _, tid = make_user("tom")
    api.post("/api/absences", {"type_code": "urlaub", "start_date": "2027-03-01",
                               "end_date": "2027-03-02"})
    admin_api.put(f"/api/admin/users/{uid}/startsaldo", {"stichtag": "2026-11-02", "minutes": 60})
    admin_api.post(f"/api/admin/users/{tid}/delete", {"confirm": "LÖSCHEN"})
    # nur Partner
    r = admin_api.post("/api/admin/testdaten-loeschen",
                       {"confirm": "TESTDATEN LÖSCHEN", "start": "2026-12-07"})
    assert r.status_code == 403
    r = papi.post("/api/admin/testdaten-loeschen", {"confirm": "nein", "start": "2026-12-07"})
    assert r.status_code == 400
    r = papi.post("/api/admin/testdaten-loeschen",
                  {"confirm": "Testdaten löschen", "start": "2026-12-07"})
    assert r.status_code == 200, r.text
    assert (tmp_path / "sicherungen" / r.json()["backup"]).is_file()
    users = _users(admin_api)
    assert "tom" not in users                          # gelöschte Person endgültig entfernt
    assert users["mia"]["tracking_start"] == "2026-12-07"
    assert users["mia"]["startsaldo"] is None
    assert admin_api.get(f"/api/admin/users/{uid}/schedules").json()   # Sollzeit bleibt
    log = papi.get("/api/audit").json()
    log = log["entries"] if isinstance(log, dict) else log
    assert [a["action"] for a in log] == ["testdaten_geloescht"]
    # Protokoll ist danach wieder geschützt
    from zeiterfassung.db import connect
    import sqlite3
    import pytest
    conn = connect(tmp_path / "zeiterfassung.sqlite3")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_log")
    conn.close()
    # Anmeldung bleibt
    assert api.get("/api/me").status_code == 200
