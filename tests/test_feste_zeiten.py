"""Feste Arbeitszeiten je Wochentag (z. B. Do 08:00–16:00 mit 30 Min. Pause) und ihre
Berücksichtigung bei der Vertretungsprüfung."""

from datetime import date

THU = "2027-03-04"   # Donnerstag


def sched(fixed: dict, weekly: int = 40 * 60) -> dict:
    return {"valid_from": "2020-01-01", "weekly_minutes": weekly, "fixed_times": fixed,
            "vacation_days_per_year": 30}


def test_fixed_times_set_day_hours_and_rest_is_distributed(app, make_user, admin_api):
    _, uid = make_user("anna", schedule=sched({"thu": {"von": "08:00", "bis": "16:00", "pause": 30}}))
    (s,) = admin_api.get(f"/api/admin/users/{uid}/schedules").json()
    assert s["thu"] == 450
    # restliche 32:30 Std. gleichmäßig auf Mo, Di, Mi, Fr
    assert [s[d] for d in ("mon", "tue", "wed", "fri")] == [488, 488, 487, 487]
    assert s["fixed_times"] == {"thu": {"von": "08:00", "bis": "16:00", "pause": 30}}


def test_fixed_times_validation(make_user, admin_api):
    _, uid = make_user("anna")
    url = f"/api/admin/users/{uid}/schedules"
    bad = [
        {"thu": {"von": "16:00", "bis": "08:00", "pause": 0}},                # bis vor von
        {"thu": {"von": "08:00", "bis": "09:00", "pause": 60}},               # Pause zu lang
        {"xyz": {"von": "08:00", "bis": "16:00", "pause": 0}},                # kein Wochentag
    ]
    for i, ft in enumerate(bad):
        r = admin_api.post(url, sched(ft) | {"valid_from": f"2027-01-0{i + 1}"})
        assert r.status_code == 422, (ft, r.text)
    # Tagesstunden passen nicht zu den festen Zeiten
    r = admin_api.post(url, {"valid_from": "2027-02-01", "weekly_minutes": 2400, "mon": 480,
                             "tue": 480, "wed": 480, "thu": 480, "fri": 480,
                             "fixed_times": {"thu": {"von": "08:00", "bis": "16:00", "pause": 30}}})
    assert r.status_code == 422 and "Do" in r.text
    # feste Zeiten an allen Tagen, Woche passt nicht
    every = {d: {"von": "08:00", "bis": "12:00", "pause": 0} for d in ("mon", "tue", "wed", "thu", "fri")}
    assert admin_api.post(url, sched(every) | {"valid_from": "2027-03-01"}).status_code == 422
    assert admin_api.post(url, sched(every, 20 * 60) | {"valid_from": "2027-03-01"}).status_code == 200


def test_entry_suggestion_uses_fixed_times(make_user):
    anna, _ = make_user("anna", schedule=sched({"thu": {"von": "08:00", "bis": "16:00", "pause": 30}}))
    v = anna.get("/api/entries/vorschlag?datum=2026-11-26").json()     # Donnerstag
    assert v["start"] == "2026-11-26T08:00" and v["end"] == "2026-11-26T16:00" and v["pause"] == 30


def _empfang(make_user, mode="knapp"):
    anna, anna_id = make_user("anna", schedule=sched({"thu": {"von": "08:00", "bis": "16:00", "pause": 30}}))
    bert, bert_id = make_user("bert", schedule=sched({"thu": {"von": "12:00", "bis": "18:00", "pause": 0}}))
    carl, carl_id = make_user("carl", schedule=sched({"thu": {"von": "07:30", "bis": "12:30", "pause": 0}}))
    dora, dora_id = make_user("dora", schedule=sched({"thu": {"von": "13:00", "bis": "17:00", "pause": 0}}))
    paula, _ = make_user("paula", role="partner")
    azubis = paula.post("/api/org-groups", {"name": "Azubis", "member_ids": [carl_id, dora_id]}).json()
    g = paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1, "substitute_mode": mode,
                                       "support_group_ids": [azubis["id"]],
                                       "member_ids": [anna_id, bert_id]}).json()
    return dict(anna=anna, bert=bert, carl_id=carl_id, dora_id=dora_id, paula=paula, group=g)


def test_substitution_needed_only_for_uncovered_hours(make_user):
    p = _empfang(make_user)
    body = {"type_code": "urlaub", "start_date": THU, "end_date": THU}
    chk = p["anna"].post("/api/absences/check", body).json()
    need = chk["substitution"]
    # Bert ist donnerstags erst ab 12 Uhr da: 08:00–12:00 fehlt jemand
    assert need is not None and need["days"] == [THU]
    assert need["times"] == {THU: [["08:00", "12:00"]]}
    assert "08:00–12:00 Uhr" in need["days_text"]
    # Carl (Azubi, Do 07:30–12:30) deckt die Lücke, Dora (ab 13 Uhr) nicht, Bert auch nicht
    # (späterer Beginn zählt weiterhin, früheres Ende nicht)
    assert [c["name"] for c in need["candidates"]] == ["Carl"]
    # Partner sehen den Problempunkt mit Uhrzeit
    probs = [x for x in chk["problems"] if x["code"] == "vertretung"]
    assert probs and "08:00–12:00 Uhr" in probs[0]["text"]


def test_gap_at_end_of_day_earlier_end_is_no_obstacle(make_user):
    p = _empfang(make_user)
    body = {"type_code": "urlaub", "start_date": THU, "end_date": THU}
    # Bert beantragt: Anna ist Do 08–16 da, Bert 12–18 -> 16–18 fehlt jemand
    need = p["bert"].post("/api/absences/check", body).json()["substitution"]
    assert need["times"] == {THU: [["16:00", "18:00"]]}
    # Anna (bis 16), Carl (bis 12:30) und Dora (bis 17 Uhr) dürfen trotz früherem Ende
    assert [c["name"] for c in need["candidates"]] == ["Anna", "Carl", "Dora"]


def test_without_fixed_times_whole_day_logic_unchanged(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert", schedule=sched({"thu": {"von": "12:00", "bis": "18:00", "pause": 0}}))
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1, "substitute_mode": "knapp",
                                   "member_ids": [anna_id, bert_id]})
    # Anna ohne feste Zeiten: Bert arbeitet am Donnerstag -> genug da
    body = {"type_code": "urlaub", "start_date": THU, "end_date": THU}
    assert anna.post("/api/absences/check", body).json()["substitution"] is None
    assert date.fromisoformat(THU).weekday() == 3
