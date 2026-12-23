"""Vertretung nach Uhrzeit aufteilen und Mittagspause ohne Vertretung (Wunsch Alexander 23.12.2026)."""

from datetime import date, datetime

import pytest

from zeiterfassung.config import TZ
from zeiterfassung.presence import substitutes_on
from zeiterfassung.zeitfenster import DAY, open_parts, trim_lunch

THU, FRI = "2027-03-04", "2027-03-05"
AFTERNOON = {"valid_from": "2020-01-01", "weekly_minutes": 15 * 60, "vacation_days_per_year": 30,
             "fixed_times": {d: {"von": "14:00", "bis": "17:00", "pause": 0}
                             for d in ("mon", "tue", "wed", "thu", "fri")}}
BODY = {"type_code": "urlaub", "start_date": THU, "end_date": THU}


def m(h, mi=0):
    return h * 60 + mi


def test_lunch_helpers():
    assert trim_lunch([(m(12), m(13)), (m(13), m(16)), (m(12, 30), m(14)), (m(8), m(16))]) == [
        (m(12), m(12, 30)), (m(14), m(16)), (m(8), m(16))]
    work = (m(8), m(16, 30))
    assert open_parts(DAY, [], work) == [DAY]
    assert open_parts(DAY, [(0, m(12, 30)), (m(14), 1440)], work) == []
    assert open_parts(DAY, [(m(8), m(12, 30)), (m(14), m(17))], work) == []
    assert open_parts((m(8), m(16)), [(m(8), m(12))], work) == [(m(12), m(12, 30)), (m(14), m(16))]


@pytest.fixture
def team(make_user):
    """Empfang: Anna, Bert (ganztags). Azubi Carl kommt erst um 14 Uhr."""
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    carl, carl_id = make_user("carl", schedule=AFTERNOON)
    paula, _ = make_user("paula", role="partner")
    azubis = paula.post("/api/org-groups", {"name": "Azubis", "member_ids": [carl_id]}).json()
    g = paula.post("/api/org-groups", {
        "name": "Empfang", "min_present": 1, "substitute_mode": "immer",
        "member_ids": [anna_id, bert_id], "support_group_ids": [azubis["id"]]}).json()
    return dict(anna=anna, bert=bert, carl=carl, paula=paula, bert_id=bert_id, carl_id=carl_id,
                gid=g["id"])


def need(api, **kw):
    return api.post("/api/absences/check", BODY | kw).json()["substitution"]


def split(key, *parts):
    return {"substitute_slots": [{"key": key, "von": v, "bis": b, "ids": ids} for v, b, ids in parts]}


def test_split_day_morning_and_afternoon(team, app):
    anna, bert, carl, paula = team["anna"], team["bert"], team["carl"], team["paula"]
    n = need(anna)
    slot = n["slots"][0]
    assert n["lunch"] == ["12:30", "14:00"] and slot["text"].endswith("ganztägig")
    # Carl ist nur nachmittags da: nicht für den ganzen Tag wählbar
    assert [c["name"] for c in slot["candidates"]] == ["Bert"]
    assert [p["name"] for p in slot["people"]] == ["Bert", "Carl"]
    b, c, key = team["bert_id"], team["carl_id"], slot["key"]
    for parts, text in [
        ([(None, "12:30", [c]), ("14:00", None, [b])], "nicht"),            # Carl vormittags
        ([(None, "12:30", [b])], "ab 14:00"),                               # nachmittags fehlt
        ([(None, "15:00", [b]), ("14:00", None, [c])], "überschneiden"),
        ([("12:30", "14:00", [b])], "Mittagspause"),
        ([("11:00", "10:00", [b])], "nach"),
    ]:
        r = anna.post("/api/absences", BODY | split(key, *parts))
        assert r.status_code == 400 and text in r.json()["detail"], r.text
    a = anna.post("/api/absences", BODY | split(key, (None, "12:30", [b]), ("14:00", None, [c]))).json()
    assert [(s["text"], s["name"]) for s in a["substitute"]["slots"]] == [
        ("Do 04.03.2027, bis 12:30 Uhr", "Bert"), ("Do 04.03.2027, ab 14:00 Uhr", "Carl")]
    assert carl.get("/api/substitutions").json()["open"][0]["days_text"] == "04.03.2027 ab 14:00 Uhr"
    for api in (bert, carl):
        assert api.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    x = next(p for p in paula.get("/api/absences/pending").json() if p["id"] == a["id"])
    assert x["can_decide"] and not any(p["level"] == "problem" for p in x["problems"]), x["problems"]
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    # Anwesenheit: Carl zählt nur in seiner Zeit für den Empfang
    with app.state.db.conn() as conn:
        at = lambda h: substitutes_on(conn, date(2027, 3, 4), datetime(2027, 3, 4, h, tzinfo=TZ))  # noqa: E731
        assert at(10) == {} and list(at(15)[team["gid"]]) == [c] and list(at(13)[team["gid"]]) == [c]


def test_exact_times_cover_assumed_working_day(team):
    anna, bert, carl, paula = team["anna"], team["bert"], team["carl"], team["paula"]
    # Bert ist an dem Tag nachmittags weg -> niemand ganztags, aber beide zusammen
    b = bert.post("/api/absences", BODY | {"start_time": "14:00", "end_time": "17:00",
                                          "substitute_slots": []})
    assert b.status_code == 400                                    # „immer“: auch hier nötig
    key = need(bert, start_time="14:00", end_time="17:00")["slots"][0]["key"]
    b = bert.post("/api/absences", BODY | {"start_time": "14:00", "end_time": "17:00",
                  "substitute_slots": [{"key": key, "ids": [team["carl_id"]]}]}).json()
    slot = need(anna)["slots"][0]
    assert slot["candidates"] == []
    r = anna.post("/api/absences", BODY)
    assert r.status_code == 400 and "aufteilen" in r.json()["detail"]
    a = anna.post("/api/absences", BODY | split(slot["key"], ("08:00", "12:30", [team["bert_id"]]),
                                                ("14:00", "17:00", [team["carl_id"]]))).json()
    for api in (bert, carl):
        assert api.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    x = next(p for p in paula.get("/api/absences/pending").json() if p["id"] == a["id"])
    assert not [p for p in x["problems"] if p["code"] == "vertretung_fehlt"]
    assert not any("Mindestbesetzung" in p["text"] for p in x["problems"]), x["problems"]


def test_no_substitute_needed_during_lunch(team):
    anna = team["anna"]
    assert need(anna, start_time="12:30", end_time="14:00") is None
    a = anna.post("/api/absences", BODY | {"start_time": "12:30", "end_time": "14:00"}).json()
    assert a["waiting_substitute"] is False and a["substitute"] is None
    # ragt in die Pause hinein: nur der Rest zählt
    n = need(team["bert"], start_time="11:00", end_time="13:00")
    assert [s["text"] for s in n["slots"]] == ["Do 04.03.2027, 11:00–12:30 Uhr"]


def test_no_staffing_problem_during_lunch(team):
    anna, bert, paula = team["anna"], team["bert"], team["paula"]
    # Bert fehlt nur in der Mittagspause -> bei Annas ganzem Tag keine Unterschreitung
    b = bert.post("/api/absences", BODY | {"start_time": "12:30", "end_time": "14:00"}).json()
    paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    r = anna.post("/api/absences/check", BODY).json()
    assert not any("Mindestbesetzung" in p["text"] for p in r["problems"])
    # und Bert kann trotzdem den ganzen Tag vertreten
    assert [c["name"] for c in r["substitution"]["slots"][0]["candidates"]] == ["Bert"]


def test_reassign_only_declined_part(team):
    anna, bert, carl = team["anna"], team["bert"], team["carl"]
    b, c = team["bert_id"], team["carl_id"]
    body = BODY | {"end_date": FRI}
    keys = [s["key"] for s in anna.post("/api/absences/check", body).json()["substitution"]["slots"]]
    slots = split(keys[0], (None, "12:30", [b]), ("14:00", None, [c]))["substitute_slots"]
    a = anna.post("/api/absences", body | {"substitute_slots": [*slots, {"key": keys[1], "ids": [b]}]}).json()
    assert len(a["substitute"]["slots"]) == 3
    bert.post(f"/api/absences/{a['id']}/substitution", {"accept": True})
    carl.post(f"/api/absences/{a['id']}/substitution", {"accept": False, "note": "Berufsschule"})
    opts = anna.get(f"/api/absences/{a['id']}/substitute-options").json()["substitution"]["slots"]
    assert [(p["von"], p["bis"], p["status"]) for p in opts[0]["parts"]] == [
        (None, "12:30", "bestaetigt"), ("14:00", None, "abgelehnt")]
    assert opts[1]["status"] == "bestaetigt" and opts[1]["parts"] == []
    url = f"/api/absences/{a['id']}/substitute"
    # bestätigte Zeit darf nicht überschrieben werden
    r = anna.post(url, {"substitute_slots": [{"key": keys[0], "ids": [b]}]})
    assert r.status_code == 400 and "zugesagt" in r.json()["detail"]
    r = anna.post(url, split(keys[0], ("14:00", None, [b]))).json()
    assert [s["status"] for s in r["substitute"]["slots"]] == ["bestaetigt", "offen", "bestaetigt"]
