"""Sondertage: Pflege nur durch Partner, Anzeige im Urlaubskalender für alle."""

from test_vacation import PART_TIME

URL = "/api/vacation/special-days"
XMAS = {"date": "2027-12-24", "name": "Heiligabend", "target_factor": 0.5}
BRUECKE = {"date": "2027-12-27", "name": "Brückentag", "target_factor": 0}


def test_only_partners_manage_special_days(make_user, admin_api):
    anna, _ = make_user("anna")
    paula, _ = make_user("paula", role="partner")

    # Mitarbeitende und Verwaltung (ohne Partnerrolle): weder sehen noch ändern
    for api in (anna, admin_api):
        assert api.get(URL).status_code == 403
        assert api.post(URL, XMAS).status_code == 403
        assert api.delete(f"{URL}/2027-12-24").status_code == 403
    # alte Verwaltungs-Adresse gibt es nicht mehr
    assert admin_api.get("/api/admin/special-days").status_code in (404, 405)

    assert paula.post(URL, XMAS).status_code == 200
    assert paula.post(URL, BRUECKE).status_code == 200
    assert [d["date"] for d in paula.get(URL).json()] == ["2027-12-27", "2027-12-24"]
    assert anna.delete(f"{URL}/2027-12-27").status_code == 403
    assert paula.delete(f"{URL}/2027-12-27").status_code == 200
    assert [d["date"] for d in paula.get(URL).json()] == ["2027-12-24"]

    # Änderungen stehen im Protokoll
    log = paula.get("/api/audit").json()
    assert sum(1 for e in (log.get("entries", log) if isinstance(log, dict) else log)
               if e.get("entity") == "sondertag") == 3


def test_special_days_show_in_everyones_calendar(make_user):
    anna, anna_id = make_user("anna")
    tina, tina_id = make_user("tina", schedule=PART_TIME)
    paula, _ = make_user("paula", role="partner")
    paula.post(URL, XMAS)      # Freitag
    paula.post(URL, BRUECKE)   # Montag

    cal = anna.get("/api/vacation/calendar?monat=2027-12").json()
    me = next(u for u in cal["users"] if u["id"] == anna_id)
    assert me["specials"] == {"2027-12-24": {"l": "Heiligabend", "h": True},
                              "2027-12-27": {"l": "Brückentag", "h": False}}
    day = next(d for d in cal["days"] if d["date"] == "2027-12-24")
    assert day["special"] == "Heiligabend" and day["special_factor"] == 0.5

    # Teilzeit (Mo–Mi): nur an eigenen Arbeitstagen markiert, also nicht am Freitag
    cal = tina.get("/api/vacation/calendar?monat=2027-12").json()
    t = next(u for u in cal["users"] if u["id"] == tina_id)
    assert set(t["specials"]) == {"2027-12-27"}

    # Partner sehen die Sondertage ebenfalls bei allen
    cal = paula.get("/api/vacation/calendar?monat=2027-12").json()
    assert {u["id"]: set(u["specials"]) for u in cal["users"]}[anna_id] == {"2027-12-24",
                                                                            "2027-12-27"}
