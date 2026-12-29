"""Ausbildungsplan: Gruppen-Arbeitszeit, Schule, Ferien, lange Tage, Tausch."""

from datetime import date, timedelta

import pytest

from zeiterfassung import langtag
from zeiterfassung.calc import Calculator
from zeiterfassung.timeutil import local_today
from zeiterfassung.vacation import Person

from conftest import FULLTIME

# Feiertagsfreie Schulwoche weit genug in der Zukunft (Montag, 1. Juniwoche ohne Fronleichnam o. Ä.)
Y = local_today().year + 1


def _free_week() -> date:
    from zeiterfassung.holidays import holiday_name
    d = date(Y, 9, 1)
    d += timedelta(days=(7 - d.weekday()) % 7)
    assert not any(holiday_name(d + timedelta(days=i)) for i in range(12))
    return d


MON = _free_week()


def day(i):
    return (MON + timedelta(days=i)).isoformat()


def plan(ids, **kw):
    return {"valid_from": "2026-01-05", "weekly_minutes": 2400,
            "normal": {"von": "08:00", "bis": "16:30", "pause": 30},
            "long": {"von": "09:30", "bis": "18:00", "pause": 30}, "ferien": None,
            "long_days": dict(zip(["mon", "tue", "wed", "thu", "fri"],
                                  [i if isinstance(i, list) else [i] for i in ids]))} | kw


def office(von, bis, pause=30, kind="kanzlei"):
    return {"kind": kind, "von": von, "bis": bis, "pause": pause}


NORMAL = {"von": "08:00", "bis": "16:30", "pause": 30}
LATE = {"von": "09:30", "bis": "18:00", "pause": 30}
# Anna hat laut Einteilung Mo, Mi und Do den langen Tag
SCHOOL = {"mon": office("09:30", "18:00"),
          "tue": {"kind": "schule", "school_von": "08:00", "school_bis": "15:00", "school": 480,
                  "ferien": NORMAL},
          "wed": office("09:30", "18:00"),
          "thu": office("14:00", "18:00", 0, "beides") | {"school_von": "08:00", "school_bis": "12:00",
                                                          "ferien": LATE},
          "fri": office("08:00", "16:30")}


@pytest.fixture
def azubis(app, admin_api, make_user):
    anna, a = make_user("anna")
    ben, b = make_user("ben")
    chef, p = make_user("chef", role="partner")
    otto, _ = make_user("otto")
    gid = admin_api.post("/api/org-groups", {"name": "Auszubildende", "member_ids": [a, b]}).json()["id"]
    r = admin_api.put(f"/api/ausbildung/groups/{gid}/plan", plan([a, b, a, a, b]))
    assert r.status_code == 200, r.text
    r = admin_api.put(f"/api/ausbildung/persons/{a}/plan",
                      {"group_id": gid, "valid_from": "2026-01-05", "days": SCHOOL})
    assert r.status_code == 200, r.text
    return {"otto": otto, "anna": anna, "ben": ben, "chef": chef, "a": a, "b": b, "p": p, "gid": gid,
            "db": app.state.db, "admin": admin_api}


def titles(api):
    return [n["title"] for n in api.get("/api/notifications").json()["items"]]


def test_school_and_office_times(azubis):
    with azubis["db"].conn() as c:
        k = Calculator(c, azubis["a"])
        assert k.fixed_window(MON) == (570, 1080)                      # langer Tag
        assert k.at_school(MON + timedelta(days=1))
        assert k.fixed_window(MON + timedelta(days=1)) is None
        assert k.fixed_window(MON + timedelta(days=3)) == (840, 1080)  # halber Schultag, lang
        assert k.fixed_window(MON + timedelta(days=4)) == (480, 990)
        assert [k.day_base(MON + timedelta(days=i)) for i in range(7)] == [480] * 5 + [0, 0]
        p = Person(c, azubis["a"])
        assert p.presence(MON + timedelta(days=1), []) == []           # nicht als Vertretung
        assert p.presence(MON + timedelta(days=3), []) == [(840, 1080)]
        # Urlaubstage kommen weiter aus dem Sollzeit-Modell
        assert p.entitlement(Y)[0] == 30


def test_holidays_turn_school_into_office(azubis):
    r = azubis["admin"].post("/api/ausbildung/ferien",
                             {"name": "Ferien", "start_date": day(0), "end_date": day(6)})
    assert r.status_code == 200, r.text
    with azubis["db"].conn() as c:
        k = Calculator(c, azubis["a"])
        assert k.fixed_window(MON + timedelta(days=1)) == (480, 990)
        assert k.school_minutes(MON + timedelta(days=1)) == 0
        assert k.fixed_window(MON + timedelta(days=3)) == (570, 1080)   # lange Tage bleiben
        assert k.fixed_window(MON + timedelta(days=10)) == (840, 1080)  # Woche darauf wieder Schule
    r = azubis["admin"].post("/api/ausbildung/ferien",
                             {"name": "Doppelt", "start_date": day(5), "end_date": day(8)})
    assert r.status_code == 409


def test_own_times_on_vacation_school_days(azubis):
    gid, ids = azubis["gid"], [azubis["a"], azubis["b"]]
    own = {**SCHOOL, "mon": office("08:00", "16:30"),
           "tue": SCHOOL["tue"] | {"ferien": {"von": "09:00", "bis": "17:30", "pause": 30}}}
    assert azubis["admin"].put(f"/api/ausbildung/persons/{ids[0]}/plan", {
        "group_id": gid, "valid_from": "2026-01-05", "days": own}).status_code == 200
    azubis["admin"].post("/api/ausbildung/ferien", {"name": "Ferien", "start_date": day(0), "end_date": day(4)})
    with azubis["db"].conn() as c:
        k = Calculator(c, ids[0])
        assert k.fixed_window(MON + timedelta(days=1)) == (540, 1050)
        assert k.fixed_window(MON) == (480, 990)                       # normaler Kanzleitag


def test_school_counts_as_work_in_week(azubis, monkeypatch):
    """Vergangene Woche: 3 Tage à 8 Std. + Do 4 Std. gearbeitet, Rest zählt die Schule."""
    today = local_today()
    start = today - timedelta(days=today.weekday() + 7)
    with azubis["db"].tx() as c:
        c.execute("DELETE FROM special_days")
        c.execute("DELETE FROM school_holidays")
        from zeiterfassung.holidays import holiday_name
        c.execute("UPDATE azubi_group_plans SET valid_from = '2020-01-06'")
        c.execute("UPDATE azubi_person_plans SET valid_from = '2020-01-06'")
        c.execute("UPDATE users SET tracking_start = '2020-01-06'")
        while any(holiday_name(start + timedelta(days=i)) for i in range(5)):
            start -= timedelta(days=7)
        k = Calculator(c, azubis["a"])
        w = k.weeks(start, start)[0]
        assert (w["target"], w["worked"], w["diff"]) == (2400, 720, -1680)
        # krank am ganzen Schultag und am halben: Gutschrift, Schule nicht doppelt
        c.execute("""INSERT INTO absences (user_id, type_code, start_date, end_date, status, created_at)
                     VALUES (?, 'krank', ?, ?, 'genehmigt', 'x')""",
                  (azubis["a"], (start + timedelta(days=1)).isoformat(),
                   (start + timedelta(days=3)).isoformat()))
        w = Calculator(c, azubis["a"]).weeks(start, start)[0]
        assert (w["target"], w["worked"], w["diff"]) == (960, 0, -960)
        rep = azubis["anna"].get(f"/api/report/month.pdf?monat={start:%Y-%m}")
        assert rep.status_code == 200


def test_afternoon_off_on_half_school_day(azubis):
    r = azubis["admin"].post("/api/absences/check", {
        "type_code": "urlaub", "start_date": day(3), "end_date": day(3), "start_time": "14:00",
        "user_id": azubis["a"]}).json()
    assert r["days"] == 0.5
    codes = {p["code"] for p in r["problems"]}
    assert {"langer_tag", "berufsschule"} <= codes
    # ganzer Tag Überstundenabbau: die Schule am Vormittag zählt weiter
    r = azubis["admin"].post("/api/absences/check", {
        "type_code": "ueberstundenabbau", "start_date": day(3), "end_date": day(3),
        "user_id": azubis["a"]}).json()
    assert r["minutes"] == 240


def test_morning_off_keeps_long_day(azubis):
    r = azubis["admin"].post("/api/absences/check", {
        "type_code": "urlaub", "start_date": day(0), "end_date": day(0), "end_time": "12:00",
        "user_id": azubis["a"]}).json()
    assert "langer_tag" not in {p["code"] for p in r["problems"]}


def test_gap_reported_and_resolved(azubis):
    chef, admin = azubis["chef"], azubis["admin"]
    ab = azubis["anna"].post("/api/absences", {"type_code": "krank", "start_date": day(0),
                                               "end_date": day(2)}).json()
    assert "2 lange Tage nicht besetzt" in titles(chef) and "2 lange Tage nicht besetzt" in titles(admin)
    w = chef.get(f"/api/ausbildung/woche?woche={day(0)}").json()
    assert [x["gap"] for x in w["groups"][0]["long"]] == ["abwesend", None, "abwesend", None, None]
    assert azubis["a"] not in w["groups"][0]["long"][0]["able"]
    r = admin.put("/api/ausbildung/langer-tag", {"group_id": azubis["gid"], "day": day(0),
                                                 "user_ids": [azubis["a"]]})
    assert r.status_code == 400
    r = admin.put("/api/ausbildung/langer-tag", {"group_id": azubis["gid"], "day": day(0),
                                                 "user_ids": [azubis["b"]]})
    assert r.status_code == 200, r.text
    assert "Langer Tag nicht besetzt" in titles(chef)
    assert any("Sie sind eingeteilt" in t for t in titles(azubis["ben"]))
    azubis["anna"].post(f"/api/absences/{ab['id']}/cancel", {})
    assert not [t for t in titles(chef) if "nicht besetzt" in t]


def test_swap_day_for_day(azubis):
    anna, ben, chef, gid = azubis["anna"], azubis["ben"], azubis["chef"], azubis["gid"]
    opts = anna.get(f"/api/ausbildung/tausch/moeglich?group_id={gid}&give_day={day(0)}").json()
    assert [o["user_id"] for o in opts] == [azubis["b"]]
    assert day(4) in opts[0]["days"] and day(1) not in opts[0]["days"]   # Di hat Anna Schule
    r = anna.post("/api/ausbildung/tausch", {"group_id": gid, "give_day": day(0),
                                             "partner_id": azubis["b"], "take_day": day(4)})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert anna.post("/api/ausbildung/tausch", {"group_id": gid, "give_day": day(0),
                                                "partner_id": azubis["b"]}).status_code == 409
    assert anna.post(f"/api/ausbildung/tausch/{sid}/antwort", {"accept": True}).status_code == 403
    assert chef.post(f"/api/ausbildung/tausch/{sid}/antwort", {"accept": True}).status_code == 403
    assert any("möchte einen langen Tag tauschen" in t for t in titles(ben))
    r = ben.post(f"/api/ausbildung/tausch/{sid}/antwort", {"accept": True})
    assert r.status_code == 200, r.text
    assert not any("möchte einen langen Tag" in t for t in titles(ben))
    assert any("übernimmt Ihren langen Tag" in t for t in titles(anna))
    assert "Langer Tag getauscht: Anna und Ben" in titles(chef)
    w = ben.get(f"/api/ausbildung/woche?woche={day(0)}").json()
    assert [x["people"][0]["user_id"] for x in w["groups"][0]["long"]] == [azubis["b"], azubis["b"], azubis["a"],
                                                              azubis["a"], azubis["a"]]
    with azubis["db"].conn() as c:
        assert Calculator(c, azubis["b"]).fixed_window(MON) == (570, 1080)
        assert Calculator(c, azubis["a"]).fixed_window(MON) == (480, 990)
        assert Calculator(c, azubis["a"]).fixed_window(MON + timedelta(days=7)) == (570, 1080)
    assert ben.post(f"/api/ausbildung/tausch/{sid}/antwort", {"accept": True}).status_code == 409


def test_swap_one_way_decline_and_stale(azubis):
    anna, ben, gid = azubis["anna"], azubis["ben"], azubis["gid"]
    body = {"group_id": gid, "give_day": day(0), "partner_id": azubis["b"]}
    sid = anna.post("/api/ausbildung/tausch", body).json()["id"]
    assert ben.post(f"/api/ausbildung/tausch/{sid}/antwort",
                    {"accept": False, "note": "Arzttermin"}).status_code == 200
    # Ben hat dienstags lange, Anna ist dann ganztags in der Schule
    r = ben.post("/api/ausbildung/tausch", {"group_id": gid, "give_day": day(1), "partner_id": azubis["a"]})
    assert r.status_code == 400
    sid = anna.post("/api/ausbildung/tausch", body).json()["id"]
    azubis["admin"].put("/api/ausbildung/langer-tag", {"group_id": gid, "day": day(0),
                                                       "user_ids": [azubis["b"]]})
    assert ben.post(f"/api/ausbildung/tausch/{sid}/antwort", {"accept": True}).status_code == 409
    assert any("hat sich erledigt" in t for t in titles(anna))


def test_rights_and_privacy(azubis):
    other = azubis["otto"]
    gid = azubis["gid"]
    assert azubis["anna"].get("/api/ausbildung/setup").status_code == 403
    assert azubis["anna"].put(f"/api/ausbildung/groups/{gid}/plan", plan([])).status_code == 403
    assert azubis["anna"].put("/api/ausbildung/langer-tag",
                              {"group_id": gid, "day": day(0)}).status_code == 403
    assert azubis["anna"].post("/api/ausbildung/ferien", {
        "name": "xx", "start_date": day(0), "end_date": day(0)}).status_code == 403
    assert other.get("/api/ausbildung/woche").json()["groups"] == []
    assert not other.get("/api/me").json()["user"]["ausbildungsplan"]
    assert azubis["anna"].get("/api/me").json()["user"]["ausbildungsplan"]
    azubis["ben"].post("/api/absences", {"type_code": "krank", "start_date": day(0), "end_date": day(0)})
    txt = azubis["anna"].get(f"/api/ausbildung/woche?woche={day(0)}").text.lower()
    assert "krank" not in txt and "abwesend" in txt
    with azubis["db"].tx() as c:
        c.execute("UPDATE org_groups SET hide_in_calendar = 1")
    assert "abwesend" not in azubis["anna"].get(f"/api/ausbildung/woche?woche={day(0)}").text


def test_versions_and_end_of_training(azubis):
    admin, a, gid = azubis["admin"], azubis["a"], azubis["gid"]
    r = admin.put(f"/api/ausbildung/groups/{gid}/plan",
                  plan([a] * 5, valid_from=day(7), weekly_minutes=2100))
    assert r.status_code == 200, r.text
    with azubis["db"].conn() as c:
        k = Calculator(c, a)
        assert k.day_base(MON) == 480 and k.day_base(MON + timedelta(days=7)) == 420
    # Übernahme nach der Ausbildung: neues Sollzeit-Modell beendet den Plan
    r = admin.post(f"/api/admin/users/{a}/schedules", FULLTIME | {"valid_from": day(14)})
    assert r.status_code == 200, r.text
    with azubis["db"].conn() as c:
        k = Calculator(c, a)
        assert k.plan_day(MON + timedelta(days=13 - 2)) is not None
        assert k.plan_day(MON + timedelta(days=14)) is None
        assert k.day_base(MON + timedelta(days=14)) == 480
    r = admin.put(f"/api/ausbildung/persons/{a}/plan",
                  {"group_id": gid, "valid_from": "2026-02-02", "days": SCHOOL})
    assert r.status_code == 409


def test_validation_and_group_delete(azubis):
    admin, a, gid = azubis["admin"], azubis["a"], azubis["gid"]
    bad = {**SCHOOL, "thu": {"kind": "beides", "school": 240}}
    body = {"group_id": gid, "valid_from": "2026-01-05"}
    url = f"/api/ausbildung/persons/{a}/plan"
    assert admin.put(url, body | {"days": bad}).status_code == 400
    assert admin.put(url, body | {"days": {**SCHOOL, "tue": {"kind": "schule"}}}).status_code == 400
    for mon in ({"kind": "kanzlei"}, {"kind": "kanzlei", "von": "08:00"}, office("17:00", "16:30")):
        assert admin.put(url, body | {"days": {**SCHOOL, "mon": mon}}).status_code == 400
    clash = SCHOOL["thu"] | {"von": "11:00"}
    r = admin.put(url, body | {"days": {**SCHOOL, "thu": clash}})
    assert r.status_code == 400 and "überschneiden" in r.json()["detail"]
    no_ferien = {k: v for k, v in SCHOOL["tue"].items() if k != "ferien"}
    assert admin.put(url, body | {"days": {**SCHOOL, "tue": no_ferien}}).status_code == 400
    assert admin.put(f"/api/ausbildung/groups/{gid}/plan", plan([azubis["p"]])).status_code == 400
    assert admin.delete(f"/api/org-groups/{gid}").status_code == 409


def test_plan_without_schedule(app, admin_api, make_user):
    """Ohne Sollzeit-Modell reicht der Plan; Personen ohne Plan bleiben unberührt."""
    api, uid = make_user("cem", schedule=None)
    gid = admin_api.post("/api/org-groups", {"name": "Azubis", "member_ids": [uid]}).json()["id"]
    wed = (MON + timedelta(days=2)).isoformat()
    assert admin_api.put(f"/api/ausbildung/groups/{gid}/plan",
                         plan([uid], valid_from=wed)).status_code == 200
    with app.state.db.conn() as c:
        k = Calculator(c, uid)
        assert k.day_base(MON) == 480 and k.schedule_for(MON - timedelta(days=1)) is None
        assert Person(c, uid).entitlement(Y)[0] == 0


def test_reset_and_user_delete(azubis):
    admin, chef = azubis["admin"], azubis["chef"]
    azubis["anna"].post("/api/ausbildung/tausch", {"group_id": azubis["gid"], "give_day": day(0),
                                                   "partner_id": azubis["b"]})
    r = admin.post(f"/api/admin/users/{azubis['b']}/delete", {"confirm": "LÖSCHEN"})
    assert r.status_code == 200, r.text
    assert any("hat sich erledigt" in t for t in titles(azubis["anna"]))
    w = chef.get(f"/api/ausbildung/woche?woche={day(0)}").json()
    assert w["groups"][0]["long"][1]["gap"] == "nicht im Plan"
    r = chef.post("/api/admin/testdaten-loeschen", {"confirm": "TESTDATEN LÖSCHEN", "start": "2026-01-01"})
    assert r.status_code == 200, r.text
    with azubis["db"].conn() as c:
        assert c.execute("SELECT COUNT(*) FROM azubi_group_plans").fetchone()[0] == 1
        assert langtag.group_ids(c) == [azubis["gid"]]


def test_own_times_every_day(azubis):
    """Jede Person hat ihre eigenen Zeiten, auch am langen Tag; die Vorgaben der Gruppe gelten nur
    noch nach Tausch oder Ersatz."""
    admin, a, b, gid = azubis["admin"], azubis["a"], azubis["b"], azubis["gid"]
    own = {**SCHOOL, "mon": office("10:00", "18:30", 45), "fri": office("07:30", "15:00", 30)}
    r = admin.put(f"/api/ausbildung/persons/{a}/plan",
                  {"group_id": gid, "valid_from": "2026-01-05", "days": own})
    assert r.status_code == 200, r.text
    def windows(uid):
        with azubis["db"].conn() as c:
            k = Calculator(c, uid)
            return [k.fixed_window(MON + timedelta(days=i)) for i in range(5)]
    assert windows(a) == [(600, 1110), None, (570, 1080), (840, 1080), (450, 900)]
    w = azubis["anna"].get(f"/api/ausbildung/woche?woche={day(0)}").json()["groups"][0]
    cells = next(r for r in w["rows"] if r["user_id"] == a)["cells"]
    assert cells[1]["school_times"] == {"von": "08:00", "bis": "15:00"}
    # Ben übernimmt Montag und bekommt den langen Tag der Vorgabe, Anna den normalen
    assert admin.put("/api/ausbildung/langer-tag",
                     {"group_id": gid, "day": day(0), "user_ids": [b]}).status_code == 200
    assert windows(a)[0] == (480, 990) and windows(b)[0] == (570, 1080)
    # Anna übernimmt Freitag
    assert admin.put("/api/ausbildung/langer-tag",
                     {"group_id": gid, "day": day(4), "user_ids": [a]}).status_code == 200
    assert windows(a)[4] == (570, 1080)


def test_long_day_with_too_early_end_is_shown(azubis):
    admin, a, gid = azubis["admin"], azubis["a"], azubis["gid"]
    admin.put(f"/api/ausbildung/persons/{a}/plan", {"group_id": gid, "valid_from": "2026-01-05",
              "days": {**SCHOOL, "mon": office("08:00", "16:30")}})
    w = azubis["chef"].get(f"/api/ausbildung/woche?woche={day(0)}").json()["groups"][0]
    assert w["long"][0]["gap"] == "laut Plan nur bis 16:30 Uhr da"
    assert w["long"][2]["gap"] is None


def test_setup_fills_group_defaults(azubis):
    """Ben hat noch keine eigenen Zeiten: Die Vorgaben stehen ausgeschrieben da."""
    g = next(g for g in azubis["chef"].get("/api/ausbildung/setup").json()["groups"]
             if g["id"] == azubis["gid"])
    anna, ben = (next(p for p in g["persons"] if p["user_id"] == azubis[k]) for k in "ab")
    assert anna["current"]["from_group"] == [] and len(ben["current"]["from_group"]) == 5
    assert ben["current"]["days"]["mon"]["bis"] == "16:30"
    assert ben["current"]["days"]["tue"]["bis"] == "18:00"
    assert anna["planned_school"] == anna["planned_ferien"] == 2400
    # Schulstunden leer = ganze Schulzeit
    days = {**SCHOOL, "tue": {**SCHOOL["tue"], "school": None}}
    azubis["admin"].put(f"/api/ausbildung/persons/{azubis['a']}/plan", {
        "group_id": azubis["gid"], "valid_from": "2026-01-05", "days": days})
    with azubis["db"].conn() as c:
        assert Calculator(c, azubis["a"]).school_minutes(MON + timedelta(days=1)) == 420


def test_plans_from_first_version_still_work(azubis):
    """Bis 0.2.68 gespeicherte Pläne ohne Schulzeiten und mit leeren Uhrzeiten."""
    import json
    old = {"mon": {"kind": "kanzlei", "von": None, "bis": None, "pause": None},
           "tue": {"kind": "schule", "school": 480}, "wed": {"kind": "frei"},
           "thu": {"kind": "beides", "von": "14:00", "bis": None, "pause": None, "school": 240},
           "fri": {"kind": "kanzlei", "von": None, "bis": None, "pause": None}}
    with azubis["db"].tx() as c:
        c.execute("UPDATE azubi_person_plans SET days = ? WHERE user_id = ?",
                  (json.dumps(old), azubis["a"]))
        k = Calculator(c, azubis["a"])
        assert [k.fixed_window(MON + timedelta(days=i)) for i in range(5)] == [
            (570, 1080), None, None, (840, 1080), (480, 990)]
    assert azubis["chef"].get("/api/ausbildung/setup").status_code == 200
    assert azubis["chef"].get(f"/api/ausbildung/woche?woche={day(0)}").status_code == 200


def test_two_people_on_long_day(azubis):
    """Zwei Personen eingeteilt, besetzt schon mit einer: Warnung erst, wenn beide fehlen."""
    admin, chef, a, b, gid = (azubis[k] for k in ("admin", "chef", "a", "b", "gid"))
    url = f"/api/ausbildung/groups/{gid}/plan"
    assert admin.put(url, plan([[a, b], b, a, a, b])).status_code == 200
    assert admin.put(url, plan([[a, b, azubis["p"]]])).status_code == 400
    with azubis["db"].conn() as c:
        assert [Calculator(c, u).fixed_window(MON) for u in (a, b)] == [(570, 1080)] * 2

    def monday():
        return chef.get(f"/api/ausbildung/woche?woche={day(0)}").json()["groups"][0]["long"][0]
    assert [p["user_id"] for p in monday()["people"]] == [a, b]
    # Anna fehlt: kein Problempunkt, keine Meldung
    body = {"type_code": "urlaub", "start_date": day(0), "end_date": day(0)}
    r = admin.post("/api/absences/check", body | {"user_id": a}).json()
    assert "langer_tag" not in {p["code"] for p in r["problems"]}
    azubis["anna"].post("/api/absences", body | {"type_code": "krank"})
    m = monday()
    assert m["gap"] is None and [p["why"] for p in m["people"]] == ["abwesend", None]
    assert not [t for t in titles(chef) if "nicht besetzt" in t]
    # jetzt auch Ben: Problempunkt und nach der Krankmeldung die Warnung
    r = admin.post("/api/absences/check", body | {"user_id": b}).json()
    assert "langer_tag" in {p["code"] for p in r["problems"]}
    azubis["ben"].post("/api/absences", body | {"type_code": "krank"})
    assert monday()["gap"] == "abwesend" and "Langer Tag nicht besetzt" in titles(chef)


def test_two_people_single_day_and_swap(azubis, make_user):
    admin, anna, a, b, gid = (azubis[k] for k in ("admin", "anna", "a", "b", "gid"))
    cem, c_id = make_user("cem", group_ids=[gid])
    assert admin.put(f"/api/ausbildung/groups/{gid}/plan", plan([[a, b], b, a, a, c_id])).status_code == 200

    def people(i):
        w = azubis["chef"].get(f"/api/ausbildung/woche?woche={day(0)}").json()
        return [p["user_id"] for p in w["groups"][0]["long"][i]["people"]]
    # Ben ist montags schon eingeteilt, also bleibt nur Cem zum Tauschen
    opts = anna.get(f"/api/ausbildung/tausch/moeglich?group_id={gid}&give_day={day(0)}").json()
    assert [o["user_id"] for o in opts] == [c_id]
    sid = anna.post("/api/ausbildung/tausch", {"group_id": gid, "give_day": day(0),
                                               "partner_id": c_id, "take_day": day(4)}).json()["id"]
    assert cem.post(f"/api/ausbildung/tausch/{sid}/antwort", {"accept": True}).status_code == 200
    assert sorted(people(0)) == sorted([b, c_id]) and people(4) == [a]
    # einzelner Tag mit zwei Personen, zurück nach Wochenplan
    body = {"group_id": gid, "day": day(4)}
    assert admin.put("/api/ausbildung/langer-tag", body | {"user_ids": [b, c_id]}).status_code == 200
    assert sorted(people(4)) == sorted([b, c_id])
    assert admin.put("/api/ausbildung/langer-tag", body | {"user_ids": [a, b, c_id]}).status_code == 400
    assert admin.put("/api/ausbildung/langer-tag", body).status_code == 200
    assert people(4) == [c_id]


def test_single_person_plans_from_before_still_work(azubis):
    import json
    with azubis["db"].tx() as c:
        c.execute("UPDATE azubi_group_plans SET long_days = ?",
                  (json.dumps({"mon": azubis["b"], "tue": azubis["b"]}),))
        assert langtag.Team(c, azubis["gid"]).assigned(MON) == [azubis["b"]]
        assert langtag.Team(c, azubis["gid"]).assigned(MON + timedelta(days=2)) == []


def test_migration_keeps_single_days(tmp_path):
    import sqlite3
    from zeiterfassung import db as dbmod
    path = tmp_path / "alt.db"
    c = sqlite3.connect(path, isolation_level=None)
    for sql in dbmod.MIGRATIONS[:21]:
        for stmt in dbmod._split_sql(sql):
            c.execute(stmt)
    c.execute("PRAGMA user_version = 21")
    c.execute("INSERT INTO org_groups (id, name, kind) VALUES (1, 'Auszubildende', 'team')")
    c.execute("INSERT INTO users (id, username, display_name, password_hash, role, created_at, tracking_start) "
              "VALUES (7, 'anna', 'Anna', 'x', 'employee', 'x', '2026-01-01')")
    c.execute("INSERT INTO long_day_overrides (group_id, day, user_id) VALUES (1, '2027-01-11', 7)")
    c.close()
    dbmod.migrate(path)
    c = sqlite3.connect(path)
    assert c.execute("SELECT group_id, day, user_id FROM long_day_overrides").fetchall() == [
        (1, "2027-01-11", 7)]
    c.close()


def test_all_group_members_see_but_cannot_change(azubis, make_user):
    """Wer neu in die Gruppe kommt, sieht den Plan sofort, auch ohne eigene Zeiten."""
    admin, a, b, gid = (azubis[k] for k in ("admin", "a", "b", "gid"))
    neu, n = make_user("neu", group_ids=[gid])
    assert neu.get("/api/me").json()["user"]["ausbildungsplan"]
    w = neu.get(f"/api/ausbildung/woche?woche={day(0)}").json()
    assert not w["can_edit"] and w["mine"] == []
    assert w["groups"][0]["no_plan"] and {r["user_id"] for r in w["groups"][0]["rows"]} >= {a, b}
    # nichts davon dürfen Mitglieder ändern, auch nicht am eigenen Plan
    for api, uid in ((neu, n), (azubis["anna"], a)):
        body = {"group_id": gid, "valid_from": "2026-01-05", "days": SCHOOL}
        assert api.put(f"/api/ausbildung/persons/{uid}/plan", body).status_code == 403
        assert api.put(f"/api/ausbildung/groups/{gid}/plan", plan([uid])).status_code == 403
        assert api.put("/api/ausbildung/langer-tag",
                       {"group_id": gid, "day": day(0), "user_ids": [uid]}).status_code == 403
        assert api.delete("/api/ausbildung/groups/plan/1").status_code == 403
        assert api.delete("/api/ausbildung/persons/plan/1").status_code == 403
    # ohne Plan kein Tausch, mit Plan geht es
    ask = {"group_id": gid, "give_day": day(0), "partner_id": n}
    assert azubis["anna"].post("/api/ausbildung/tausch", ask).status_code == 400
    days = {k: office("08:00", "16:30") for k in SCHOOL}
    assert admin.put(f"/api/ausbildung/persons/{n}/plan", {
        "group_id": gid, "valid_from": "2026-01-05", "days": days}).status_code == 200
    r = azubis["anna"].post("/api/ausbildung/tausch", ask)
    assert r.status_code == 200, r.text
    assert neu.post(f"/api/ausbildung/tausch/{r.json()['id']}/antwort", {"accept": True}).status_code == 200
    # außerhalb der Gruppe: weder sehen noch anfragen
    assert azubis["otto"].get("/api/ausbildung/woche").json()["groups"] == []
    assert azubis["otto"].post("/api/ausbildung/tausch", ask).status_code == 403


def test_members_see_general_plan(azubis, make_user):
    neu, n = make_user("neu", group_ids=[azubis["gid"]])
    for api in (azubis["anna"], neu, azubis["chef"]):
        g = api.get("/api/ausbildung/plan").json()["groups"][0]
        who = {p["user_id"]: p for p in g["persons"]}
        days = who[azubis["a"]]["plans"][0]["days"]
        assert days["tue"]["school_von"] == "08:00" and days["thu"]["bis"] == "18:00"
        assert who[azubis["b"]]["plans"][0]["days"]["tue"]["bis"] == "18:00"     # noch Vorgabe
        assert who[n]["plans"] == [] and g["long_until"] == "18:00"
    assert "weekly_minutes" not in neu.get("/api/ausbildung/plan").text
    assert azubis["otto"].get("/api/ausbildung/plan").json()["groups"] == []
    # nächster Stand steht mit Datum daneben
    azubis["admin"].put(f"/api/ausbildung/persons/{azubis['a']}/plan", {
        "group_id": azubis["gid"], "valid_from": day(0), "days": SCHOOL})
    g = neu.get("/api/ausbildung/plan").json()["groups"][0]
    plans = next(p for p in g["persons"] if p["user_id"] == azubis["a"])["plans"]
    assert [p["future"] for p in plans] == [False, True] and plans[1]["valid_from"] == day(0)


def test_school_day_for_everyone(azubis):
    admin, anna, chef, a, b, gid = (azubis[k] for k in ("admin", "anna", "chef", "a", "b", "gid"))
    sid = anna.post("/api/ausbildung/tausch", {"group_id": gid, "give_day": day(0),
                                               "partner_id": b}).json()["id"]
    body = {"group_id": gid, "day": day(0), "name": "Prüfungstag", "von": "08:00", "bis": "14:00"}
    assert anna.post("/api/ausbildung/schultage", body).status_code == 403
    # auch in den Ferien
    admin.post("/api/ausbildung/ferien", {"name": "Ferien", "start_date": day(0), "end_date": day(1)})
    r = admin.post("/api/ausbildung/schultage", body)
    assert r.status_code == 200, r.text
    assert admin.post("/api/ausbildung/schultage", body).status_code == 409
    with azubis["db"].conn() as c:
        for u in (a, b):
            k = Calculator(c, u)
            assert k.at_school(MON) and k.fixed_window(MON) is None and k.school_minutes(MON) == 360
            assert k.day_base(MON) == 480
            assert not k.at_school(MON + timedelta(days=7))
        assert c.execute("SELECT status FROM long_day_swaps WHERE id = ?", (sid,)).fetchone()[0] == "hinfaellig"
    w = anna.get(f"/api/ausbildung/woche?woche={day(0)}").json()["groups"][0]
    assert w["long"][0] is None and w["school_days"][0] == "Prüfungstag"
    assert all(x["cells"][0]["kind"] == "schule" for x in w["rows"])
    assert any("Schultag für alle" in t for t in titles(anna))
    assert not [t for t in titles(chef) if "nicht besetzt" in t]
    assert anna.get("/api/ausbildung/plan").json()["groups"][0]["school_days"][0]["day"] == day(0)
    for bad in ({"day": day(5)}, {"day": f"{Y}-12-25"}, {"day": day(1), "bis": "07:00"}):
        assert admin.post("/api/ausbildung/schultage", body | bad).status_code == 400
    r = admin.delete(f"/api/ausbildung/schultage/{r.json()['id']}")
    assert r.status_code == 200 and any("entfällt" in t for t in titles(anna))
    with azubis["db"].conn() as c:
        assert Calculator(c, a).fixed_window(MON) == (570, 1080)


def test_nrw_holidays(app, admin_api):
    from zeiterfassung import schulferien as sf
    db = app.state.db

    def fill(today, *manual, lock=None):
        with db.tx() as c:
            c.execute("DELETE FROM school_holidays")
            c.execute("DELETE FROM school_holidays_auto")
            c.execute("DELETE FROM period_locks")
            if lock:
                c.execute("INSERT INTO period_locks (month, locked_at) VALUES (?, 'x')", (lock,))
            c.executemany("INSERT INTO school_holidays (name, start_date, end_date) VALUES ('eigene', ?, ?)",
                          manual)
            sf.add_missing(c, date.fromisoformat(today))
            assert sf.add_missing(c, date.fromisoformat(today)) == 0       # nur einmal
            return [(r["name"], r["start_date"], r["end_date"]) for r in c.execute(
                "SELECT * FROM school_holidays ORDER BY start_date")]
    rows = fill("2026-12-29")
    assert len(rows) == len(sf.NRW) and rows[0] == ("Weihnachtsferien 2026/27", "2026-12-23", "2027-01-06")
    assert all(s <= e for _, s, e in sf.NRW) and [n[1] for n in sf.NRW] == sorted(n[1] for n in sf.NRW)
    assert fill("2027-04-04")[0][0] == "Pfingstferien 2027"                # vergangene nicht
    # von Hand eingetragen: nicht doppelt; ein einzelner Tag lässt den Rest dazukommen
    rows = fill("2026-12-29", ("2026-12-23", "2027-01-05"), ("2027-03-24", "2027-03-24"))
    assert rows[0] == ("eigene", "2026-12-23", "2027-01-05") and rows[1:4] == [
        ("Osterferien 2027", "2027-03-22", "2027-03-23"), ("eigene", "2027-03-24", "2027-03-24"),
        ("Osterferien 2027", "2027-03-25", "2027-04-03")]
    # abgeschlossener Dezember bleibt unberührt
    assert fill("2027-01-02", lock="2026-12")[0][1:] == ("2027-01-01", "2027-01-06")
    # entfernte Ferien kommen nicht wieder
    first = admin_api.get("/api/ausbildung/setup").json()["ferien"][1]
    assert first["source"] == "nrw"
    assert admin_api.delete(f"/api/ausbildung/ferien/{first['id']}").status_code == 200
    with db.tx() as c:
        assert sf.add_missing(c, date(2027, 1, 2)) == 0
