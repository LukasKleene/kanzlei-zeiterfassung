"""Regel „Vertretung ist Pflicht“ (z. B. Empfang): Wäre sonst niemand aus der Gruppe da,
muss eine Vertretung selbst bestätigen, bevor der Antrag an die Partner geht."""

from test_vacation import req


def kinds(api):
    return [n["kind"] for n in api.get("/api/notifications").json()["items"]]


def setup(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    otto, otto_id = make_user("otto")
    carl, carl_id = make_user("carl")
    paula, _ = make_user("paula", role="partner")
    g = paula.post("/api/org-groups", {"name": "Empfang", "member_ids": [anna_id, bert_id]}).json()
    r = paula.post("/api/check-rules", {"rule_type": "vertretung_pflicht", "group_id": g["id"]})
    assert r.status_code == 200, r.text
    # Bert ist 01.–05.03.2027 im Urlaub (genehmigt), Carl am 04.03.
    for api, s, e in ((bert, "2027-03-01", "2027-03-05"), (carl, "2027-03-04", "2027-03-04")):
        a = req(api, s, e).json()
        assert a["waiting_substitute"] is False
        assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    return dict(anna=anna, bert=bert, otto=otto, carl=carl, paula=paula, otto_id=otto_id,
                carl_id=carl_id, anna_id=anna_id, group=g)


def test_full_flow(make_user):
    p = setup(make_user)
    anna, otto, carl, paula, bert = p["anna"], p["otto"], p["carl"], p["paula"], p["bert"]
    body = {"type_code": "urlaub", "start_date": "2027-03-03", "end_date": "2027-03-10",
            "comment": "Familienfeier"}

    # Vorschau: Vertretung nötig nur an den Tagen ohne Bert; Carl fehlt am 04.03.
    need = anna.post("/api/absences/check", body).json()["substitution"]
    assert need["group"] == "Empfang" and need["days"] == ["2027-03-03", "2027-03-04", "2027-03-05"]
    assert [c["name"] for c in need["candidates"]] == ["Otto"]   # ohne Partner, Bert, Carl

    # ohne Vertretung geht es nicht; Carl kommt nicht infrage
    assert anna.post("/api/absences", body).status_code == 400
    assert anna.post("/api/absences", body | {"substitute_id": p["carl_id"]}).status_code == 400

    a = anna.post("/api/absences", body | {"substitute_id": p["otto_id"]}).json()
    assert a["waiting_substitute"] and a["substitute"]["name"] == "Otto"
    # Partner: noch nicht zur Entscheidung, keine Benachrichtigung
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    assert pend[a["id"]]["waiting_substitute"] and not pend[a["id"]]["can_decide"]
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 409
    assert kinds(paula).count("antrag_neu") == 2          # nur Bert und Carl aus setup()

    # Otto sieht die Anfrage – ohne Begründung; andere sehen nichts und dürfen nicht antworten
    s = otto.get("/api/substitutions").json()
    assert [x["id"] for x in s["open"]] == [a["id"]] and "Familienfeier" not in str(s)
    assert "vertretung_anfrage" in kinds(otto)
    assert carl.get("/api/substitutions").json()["open"] == []
    assert carl.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 403

    # Otto lehnt ab -> zurück an Anna
    assert otto.post(f"/api/absences/{a['id']}/substitution",
                     {"accept": False, "note": "Termin"}).status_code == 200
    mine = anna.get("/api/absences").json()[0]
    assert mine["waiting_substitute"] and mine["substitute"]["status"] == "abgelehnt"
    assert mine["substitute"]["note"] == "Termin" and "vertretung_abgelehnt" in kinds(anna)

    # Anna fragt offen an; Otto übernimmt (muss selbst bestätigen)
    opts = anna.get(f"/api/absences/{a['id']}/substitute-options").json()["substitution"]
    assert [c["name"] for c in opts["candidates"]] == ["Otto"]
    r = anna.post(f"/api/absences/{a['id']}/substitute", {"substitute_team": True}).json()
    assert r["waiting_substitute"] and r["substitute"]["team"]
    assert otto.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    assert "vertretung_bestaetigt" in kinds(anna) and kinds(paula).count("antrag_neu") == 3

    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    x = pend[a["id"]]
    assert x["can_decide"] and not x["waiting_substitute"]
    info = [q for q in x["problems"] if q["code"] == "vertretung_bestaetigt"]
    assert info and "Otto" in info[0]["text"] and info[0]["level"] == "info"
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    assert "vertretung_steht" in kinds(otto)
    assert otto.get("/api/substitutions").json()["confirmed"][0]["status"] == "genehmigt"

    # Otto plant später selbst Urlaub an einem zugesagten Tag -> Problempunkt
    probs = otto.post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-03-04",
                                              "end_date": "2027-03-04"}).json()["problems"]
    assert any(q["code"] == "vertretung_zugesagt" and "Anna" in q["text"] for q in probs)
    # Bert (Gruppenkollege) sieht von der Vertretung nichts
    assert bert.get("/api/substitutions").json() == {"open": [], "confirmed": []}


def test_no_substitute_needed_when_colleague_present(make_user):
    p = setup(make_user)
    r = p["anna"].post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-03-08",
                                               "end_date": "2027-03-12"}).json()
    assert r["substitution"] is None
    # Krankheit braucht keine Vertretungsbestätigung
    r = p["anna"].post("/api/absences/check", {"type_code": "krank", "start_date": "2027-03-03",
                                               "end_date": "2027-03-03"}).json()
    assert r["substitution"] is None


def test_substitute_must_be_present_and_withdraw_informs(make_user):
    p = setup(make_user)
    anna, otto, paula = p["anna"], p["otto"], p["paula"]
    a = req(anna, "2027-03-03", "2027-03-03", substitute_id=p["otto_id"]).json()
    # Otto wird inzwischen selbst krank gemeldet -> kann nicht mehr bestätigen
    k = req(otto, "2027-03-03", "2027-03-03", type_code="krank").json()
    r = otto.post(f"/api/absences/{a['id']}/substitution", {"accept": True})
    assert r.status_code == 409
    otto.post(f"/api/absences/{k['id']}/cancel", {"reason": "Irrtum"})
    assert otto.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    # Anna zieht zurück -> Otto erfährt, dass die Vertretung entfällt
    anna.post(f"/api/absences/{a['id']}/cancel", {"reason": "anders geplant"})
    assert "vertretung_entfaellt" in kinds(otto)
    assert paula.get("/api/absences/pending").json() == []


def test_rule_needs_group_and_pool_group(make_user):
    p = setup(make_user)
    paula = p["paula"]
    assert paula.post("/api/check-rules", {"rule_type": "vertretung_pflicht"}).status_code == 400
    # Vertretung nur aus Gruppe „Springer“ (nur Carl)
    pool = paula.post("/api/org-groups", {"name": "Springer", "member_ids": [p["carl_id"]]}).json()
    for r in paula.get("/api/check-rules").json():
        paula.delete(f"/api/check-rules/{r['id']}")
    assert paula.post("/api/check-rules", {"rule_type": "vertretung_pflicht", "group_id": p["group"]["id"],
                                           "params": {"pool": str(pool["id"])}}).status_code == 200
    rules = paula.get("/api/check-rules").json()
    assert rules[0]["params_shown"] == {"Vertretung kommt aus": "Springer"}
    need = p["anna"].post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-03-03",
                                                  "end_date": "2027-03-03"}).json()["substitution"]
    assert [c["name"] for c in need["candidates"]] == ["Carl"]
    # niemand verfügbar (Carl am 04.03. im Urlaub) -> Antrag geht mit Problempunkt an die Partner
    a = req(p["anna"], "2027-03-04", "2027-03-04").json()
    assert a["waiting_substitute"] is False
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    assert any(q["code"] == "vertretung_fehlt" for q in pend[a["id"]]["problems"])


def test_group_without_kind(make_user):
    paula, _ = make_user("paula", role="partner")
    g = paula.post("/api/org-groups", {"name": "Empfang"}).json()
    assert "Empfang" == g["name"]
