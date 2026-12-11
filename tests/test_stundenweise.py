"""Stundenweise Abwesenheit, Mindestbesetzung mit Uhrzeit, Vertretung je Zeitbereich und
einzeln vertretungsberechtigte Personen (Wunsch Alexander 11.12.2026)."""

THU, FRI = "2027-03-04", "2027-03-05"   # Donnerstag, Freitag


def kinds(api):
    return [n["kind"] for n in api.get("/api/notifications").json()["items"]]


def absence(api, s, e, **kw):
    return api.post("/api/absences", {"type_code": "urlaub", "start_date": s, "end_date": e} | kw)


def test_hours_count_as_part_of_day(make_user, admin_api):
    mia, mia_id = make_user("mia")          # 8 Std. je Tag, keine festen Zeiten
    paula, _ = make_user("paula", role="partner")
    body = {"type_code": "urlaub", "start_date": THU, "end_date": THU}
    r = mia.post("/api/absences/check", body | {"start_time": "08:00", "end_time": "12:00"}).json()
    assert r["days"] == 0.5 and r["minutes"] == 240 and not r["errors"]
    r = mia.post("/api/absences/check", body | {"start_time": "13:00", "end_time": "15:00"}).json()
    assert r["days"] == 0.25 and r["minutes"] == 120
    # „ab“ am ersten Tag: angenommene Arbeitszeit 08:00 + 8 Std. + 30 Min. Pause = bis 16:30
    r = mia.post("/api/absences/check", {"type_code": "urlaub", "start_date": THU,
                                         "end_date": FRI, "start_time": "14:30"}).json()
    assert r["days"] == 1.25
    # bis vor von
    r = mia.post("/api/absences/check", body | {"start_time": "12:00", "end_time": "08:00"}).json()
    assert r["errors"]

    a = absence(mia, THU, THU, start_time="13:00", end_time="15:00").json()
    assert a["days"] == 0.25 and a["start_time"] == "13:00"
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    # Gutschrift im Zeitkonto: 2 Stunden
    month = admin_api.get(f"/api/report/month?user_id={mia_id}&monat=2027-03").json()
    day = next(d for d in month["days"] if d["date"] == THU)
    assert day["credited"] == 120
    # zweite stundenweise Abwesenheit am selben Tag ohne Überschneidung geht, mit nicht
    assert absence(mia, THU, THU, start_time="08:00", end_time="12:00").status_code == 200
    assert absence(mia, THU, THU, start_time="14:00", end_time="16:00").status_code == 400


def _group(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    carl, carl_id = make_user("carl")       # Auszubildender
    dora, dora_id = make_user("dora")       # Auszubildende
    eva, eva_id = make_user("eva")          # Sekretariat, einzeln vertretungsberechtigt
    paula, _ = make_user("paula", role="partner")
    azubis = paula.post("/api/org-groups", {"name": "Azubis", "member_ids": [carl_id, dora_id]}).json()
    paula.post("/api/org-groups", {"name": "Sekretariat", "member_ids": [eva_id]})
    grp = {"name": "Empfang", "min_present": 1, "member_ids": [anna_id, bert_id],
           "support_group_ids": [azubis["id"]]}
    g = paula.post("/api/org-groups", grp).json()
    return dict(anna=anna, bert=bert, carl=carl, dora=dora, eva=eva, paula=paula, grp=grp, g=g,
                ids=dict(anna=anna_id, bert=bert_id, carl=carl_id, dora=dora_id, eva=eva_id))


def test_min_staffing_hint_names_exact_time(make_user):
    p = _group(make_user)
    b = absence(p["bert"], THU, THU, start_time="12:00", end_time="16:00").json()
    p["paula"].post(f"/api/absences/{b['id']}/decision", {"approve": True})
    body = {"type_code": "urlaub", "start_date": THU, "end_date": THU}
    # Anna ganztägig: von 12 bis 16 Uhr wäre niemand da
    probs = [x for x in p["anna"].post("/api/absences/check", body).json()["problems"]
             if x["code"] == "vertretung"]
    assert probs and probs[0]["level"] == "problem"
    assert "Mindestbesetzung unterschritten: 04.03.2027 12:00–16:00 Uhr" in probs[0]["text"]
    # Anna nur vormittags: keine Überschneidung mit Bert
    probs = [x for x in p["anna"].post("/api/absences/check", body | {
        "start_time": "08:00", "end_time": "11:00"}).json()["problems"] if x["code"] == "vertretung"]
    assert probs == []
    # Anna ab 15 Uhr: nur 15–16 Uhr zu wenige da
    probs = [x for x in p["anna"].post("/api/absences/check", body | {
        "start_time": "15:00"}).json()["problems"] if x["code"] == "vertretung"]
    assert "15:00–16:00 Uhr" in probs[0]["text"]
    # Bert ganztägig weg -> „ganztägig“
    b2 = absence(p["bert"], FRI, FRI).json()
    p["paula"].post(f"/api/absences/{b2['id']}/decision", {"approve": True})
    probs = [x for x in p["anna"].post("/api/absences/check", {**body, "start_date": FRI,
             "end_date": FRI}).json()["problems"] if x["code"] == "vertretung"]
    assert "05.03.2027 ganztägig" in probs[0]["text"]


def test_individual_substitute_permission(make_user):
    p = _group(make_user)
    paula, ids = p["paula"], p["ids"]
    p["paula"].put(f"/api/org-groups/{p['g']['id']}", p["grp"] | {"substitute_mode": "immer"})
    body = {"type_code": "urlaub", "start_date": THU, "end_date": THU}
    names = lambda: [c["name"] for c in p["anna"].post("/api/absences/check", body).json()  # noqa: E731
                     ["substitution"]["candidates"]]
    assert names() == ["Bert", "Carl", "Dora"]
    g = paula.put(f"/api/org-groups/{p['g']['id']}", p["grp"] | {
        "substitute_mode": "immer", "support_user_ids": [ids["eva"]]}).json()
    assert [u["display_name"] for u in g["support_users"]] == ["Eva"]
    assert names() == ["Bert", "Carl", "Dora", "Eva"]
    # Eva ist nicht im Empfang (zählt erst nach Zusage), ihre Gruppe bleibt unberührt
    assert [m["display_name"] for m in g["members"]] == ["Anna", "Bert"]
    sek = next(x for x in paula.get("/api/org-groups").json() if x["name"] == "Sekretariat")
    assert sek["support_users"] == []


def test_substitution_per_time_slot(make_user):
    p = _group(make_user)
    anna, bert, carl, dora, eva, paula, ids = (p[k] for k in
                                               ("anna", "bert", "carl", "dora", "eva", "paula", "ids"))
    paula.put(f"/api/org-groups/{p['g']['id']}", p["grp"] | {
        "substitute_mode": "knapp", "support_user_ids": [ids["eva"]]})
    # Bert ist Do nachmittags und Fr ganz weg
    for kw in ({"start_date": THU, "end_date": THU, "start_time": "12:00", "end_time": "16:00"},
               {"start_date": FRI, "end_date": FRI}):
        b = bert.post("/api/absences", {"type_code": "urlaub"} | kw).json()
        paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    # Carl ist Freitag selbst krank
    carl.post("/api/absences", {"type_code": "krank", "start_date": FRI, "end_date": FRI})

    body = {"type_code": "urlaub", "start_date": THU, "end_date": FRI}
    need = anna.post("/api/absences/check", body).json()["substitution"]
    slots = {s["text"]: s for s in need["slots"]}
    assert list(slots) == ["Do 04.03.2027, 12:00–16:00 Uhr", "Fr 05.03.2027, ganztägig"]
    assert [c["name"] for c in slots["Do 04.03.2027, 12:00–16:00 Uhr"]["candidates"]] == ["Carl", "Dora", "Eva"]
    assert [c["name"] for c in slots["Fr 05.03.2027, ganztägig"]["candidates"]] == ["Dora", "Eva"]
    thu, fri = (s["key"] for s in need["slots"])

    # Do: Carl persönlich; Fr: Dora und Eva gemeinsam angefragt (wer zuerst zusagt)
    a = anna.post("/api/absences", body | {"substitute_slots": [
        {"key": thu, "ids": [ids["carl"]]}, {"key": fri, "ids": [ids["dora"], ids["eva"]]}]}).json()
    assert a["waiting_substitute"]
    assert [(s["text"], s["status"]) for s in a["substitute"]["slots"]] == [
        ("Do 04.03.2027, 12:00–16:00 Uhr", "offen"), ("Fr 05.03.2027, ganztägig", "offen")]

    s = carl.get("/api/substitutions").json()["open"]
    assert [x["text"] for x in s[0]["slots"]] == ["Do 04.03.2027, 12:00–16:00 Uhr"]
    assert [x["text"] for x in eva.get("/api/substitutions").json()["open"][0]["slots"]] == [
        "Fr 05.03.2027, ganztägig"]

    assert carl.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    mine = anna.get("/api/absences").json()[0]
    assert mine["waiting_substitute"] and "antrag_neu" not in kinds(paula)[:1]
    # Dora lehnt ab -> Eva bleibt angefragt; dann sagt Eva zu
    assert dora.post(f"/api/absences/{a['id']}/substitution", {"accept": False}).status_code == 200
    assert eva.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    mine = anna.get("/api/absences").json()[0]
    assert not mine["waiting_substitute"] and mine["substitute"]["status"] == "bestaetigt"
    assert mine["substitute"]["name"] == "Carl, Eva"
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}[a["id"]]
    assert pend["can_decide"]
    info = [q for q in pend["problems"] if q["code"] == "vertretung_bestaetigt"]
    assert "Carl für 04.03.2027 12:00–16:00 Uhr" in info[0]["text"] and "Eva" in info[0]["text"]
    # Nach Zusagen ist die Mindestbesetzung erreicht -> nur noch Hinweis
    assert [q["level"] for q in pend["problems"] if q["code"] == "vertretung"] == ["info"]
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    assert "vertretung_steht" in kinds(carl) and "vertretung_steht" in kinds(eva)
    # Carl plant später selbst Urlaub Do nachmittags -> Hinweis mit Uhrzeit
    probs = carl.post("/api/absences/check", {"type_code": "urlaub", "start_date": THU,
                                              "end_date": THU, "start_time": "14:00"}).json()["problems"]
    assert any(q["code"] == "vertretung_zugesagt" and "12:00–16:00" in q["text"] for q in probs)
    # vormittags stört es nicht
    probs = carl.post("/api/absences/check", {"type_code": "urlaub", "start_date": THU,
                                              "end_date": THU, "start_time": "08:00",
                                              "end_time": "11:00"}).json()["problems"]
    assert not any(q["code"] == "vertretung_zugesagt" for q in probs)


def test_decline_one_slot_and_reassign_only_that(make_user):
    p = _group(make_user)
    anna, carl, dora, paula, ids = (p[k] for k in ("anna", "carl", "dora", "paula", "ids"))
    paula.put(f"/api/org-groups/{p['g']['id']}", p["grp"] | {"substitute_mode": "immer"})
    body = {"type_code": "urlaub", "start_date": THU, "end_date": FRI}
    keys = [s["key"] for s in anna.post("/api/absences/check", body).json()["substitution"]["slots"]]
    # unbekannte Person bzw. Zeitbereich ohne Auswahl
    assert anna.post("/api/absences", body | {"substitute_slots": [
        {"key": keys[0], "ids": [999]}, {"key": keys[1], "all": True}]}).status_code == 400
    r = anna.post("/api/absences", body | {"substitute_slots": [{"key": keys[0], "all": True}]})
    assert r.status_code == 400 and "Fr 05.03.2027" in r.json()["detail"]
    a = anna.post("/api/absences", body | {"substitute_id": ids["carl"]}).json()
    assert len(a["substitute"]["slots"]) == 2
    first, second = a["substitute"]["slots"]
    # Carl sagt nur Donnerstag zu, Freitag ab
    assert carl.post(f"/api/absences/{a['id']}/substitution",
                     {"accept": True, "slot_ids": [first["id"]]}).status_code == 200
    assert carl.post(f"/api/absences/{a['id']}/substitution",
                     {"accept": False, "slot_ids": [second["id"]], "note": "Berufsschule"}).status_code == 200
    mine = anna.get("/api/absences").json()[0]
    assert mine["substitute"]["status"] == "abgelehnt"
    assert [s["status"] for s in mine["substitute"]["slots"]] == ["bestaetigt", "abgelehnt"]
    # nur Freitag neu anfragen; Donnerstag bleibt bestätigt
    opts = anna.get(f"/api/absences/{a['id']}/substitute-options").json()["substitution"]
    fri = next(s for s in opts["slots"] if s["day"] == FRI)
    assert fri["status"] == "abgelehnt"
    r = anna.post(f"/api/absences/{a['id']}/substitute",
                  {"substitute_slots": [{"key": fri["key"], "ids": [ids["dora"]]}]}).json()
    assert [s["status"] for s in r["substitute"]["slots"]] == ["bestaetigt", "offen"]
    assert dora.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    assert not anna.get("/api/absences").json()[0]["waiting_substitute"]
