"""Vertretung trotz früherem regulärem Arbeitsende (Wunsch Alexander 28.12.2026)."""

import pytest

THU = "2027-03-04"
DAYS = ("mon", "tue", "wed", "thu", "fri")
BODY = {"type_code": "urlaub", "start_date": THU, "end_date": THU}


def fixed(von, bis, hours):
    return {"valid_from": "2020-01-01", "weekly_minutes": hours * 5 * 60, "vacation_days_per_year": 30,
            "fixed_times": {d: {"von": von, "bis": bis, "pause": 0} for d in DAYS}}


@pytest.fixture(params=["fest", "offen"])
def team(request, make_user):
    """Anna bis 17 Uhr (fest bzw. ohne feste Zeiten), Bert nur bis 12:30 Uhr."""
    anna, anna_id = make_user("anna", **({"schedule": fixed("08:00", "17:00", 9)}
                                         if request.param == "fest" else {}))
    bert, bert_id = make_user("bert", schedule=fixed("08:00", "12:30", 4.5))
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Empfang", "substitute_mode": "immer",
                                   "member_ids": [anna_id, bert_id]})
    return anna, bert, bert_id, paula


def test_earlier_end_can_be_asked_and_confirm(team):
    anna, bert, bert_id, paula = team
    slot = anna.post("/api/absences/check", BODY).json()["substitution"]["slots"][0]
    assert [c["name"] for c in slot["candidates"]] == ["Bert"]
    a = anna.post("/api/absences", BODY | {"substitute_slots": [{"key": slot["key"], "ids": [bert_id]}]}).json()
    assert a["waiting_substitute"] is True
    r = bert.post(f"/api/absences/{a['id']}/substitution", {"accept": True})
    assert r.status_code == 200, r.text
    x = next(p for p in paula.get("/api/absences/pending").json() if p["id"] == a["id"])
    assert x["can_decide"]
    sub = [p for p in x["problems"] if p["code"].startswith("vertretung_")]
    assert [p["level"] for p in sub] == ["info"]
    assert "Bert 04.03.2027 bis 12:30 Uhr" in sub[0]["text"]


def test_afternoon_only_and_without_substitute(team):
    anna, _, bert_id, _ = team
    key = anna.post("/api/absences/check", BODY).json()["substitution"]["slots"][0]["key"]
    parts = [{"key": key, "von": None, "bis": "12:30", "ids": [bert_id]},
             {"key": key, "von": "14:00", "bis": None, "ids": [bert_id]}]
    a = anna.post("/api/absences", BODY | {"substitute_slots": parts})
    assert a.status_code == 200, a.text
    # niemand ist laut Arbeitszeit durchgehend da: auch bewusst ohne Vertretung möglich
    r = anna.post(f"/api/absences/{a.json()['id']}/substitute",
                  {"substitute_slots": [{"key": key, "ids": []}]})
    assert r.status_code == 200 and r.json()["waiting_substitute"] is False, r.text


def test_own_absence_still_excludes(team):
    anna, bert, _, paula = team
    b = bert.post("/api/absences", BODY | {"start_time": "10:00", "end_time": "12:30", "substitute_slots": [
        {"key": s["key"], "all": True}
        for s in bert.post("/api/absences/check", BODY | {"start_time": "10:00", "end_time": "12:30"})
        .json()["substitution"]["slots"]]})
    assert b.status_code == 200, b.text
    slot = anna.post("/api/absences/check", BODY).json()["substitution"]["slots"][0]
    assert slot["candidates"] == []
