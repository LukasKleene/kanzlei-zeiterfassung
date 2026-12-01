"""Gruppe mit „Vertretung aus der Gruppe muss bestätigen“ (z. B. Empfang): Bevor ein Antrag an
die Partner geht, muss ein anderes Gruppenmitglied, das an den Tagen da ist, selbst bestätigen."""

from test_vacation import req


def kinds(api):
    return [n["kind"] for n in api.get("/api/notifications").json()["items"]]


def setup(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    otto, otto_id = make_user("otto")
    carl, carl_id = make_user("carl")
    paula, _ = make_user("paula", role="partner")
    g = paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1, "needs_substitute": True,
                                       "member_ids": [anna_id, bert_id, otto_id, carl_id]}).json()
    assert g["needs_substitute"] == 1
    # Vor der Regel: Bert ist 01.–05.03.2027 im Urlaub (genehmigt), Carl am 04.03.
    paula.put(f"/api/org-groups/{g['id']}", {"name": "Empfang", "min_present": 1,
                                            "member_ids": [anna_id, bert_id, otto_id, carl_id]})
    for api, s, e in ((bert, "2027-03-01", "2027-03-05"), (carl, "2027-03-04", "2027-03-04")):
        a = req(api, s, e).json()
        assert a["waiting_substitute"] is False
        assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    g = paula.put(f"/api/org-groups/{g['id']}", {"name": "Empfang", "min_present": 1,
                                                "needs_substitute": True,
                                                "member_ids": [anna_id, bert_id, otto_id, carl_id]}).json()
    dora, _ = make_user("dora")          # nicht in der Gruppe
    return dict(dora=dora, anna=anna, bert=bert, otto=otto, carl=carl, paula=paula, otto_id=otto_id,
                carl_id=carl_id, anna_id=anna_id, group=g)


def test_full_flow(make_user):
    p = setup(make_user)
    anna, otto, carl, paula, bert = p["anna"], p["otto"], p["carl"], p["paula"], p["bert"]
    body = {"type_code": "urlaub", "start_date": "2027-03-03", "end_date": "2027-03-10",
            "comment": "Familienfeier"}

    # Vorschau: Vertretung für alle Arbeitstage; nur Otto ist an allen da (Bert/Carl im Urlaub)
    need = anna.post("/api/absences/check", body).json()["substitution"]
    assert need["group"] == "Empfang" and len(need["days"]) == 6
    assert [c["name"] for c in need["candidates"]] == ["Otto"]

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
    assert p["dora"].post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 403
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
    # Bert (nicht angefragt) sieht von der Vertretung nichts
    assert bert.get("/api/substitutions").json() == {"open": [], "confirmed": []}


def test_only_for_groups_with_setting_and_not_for_sickness(make_user):
    p = setup(make_user)
    r = p["anna"].post("/api/absences/check", {"type_code": "krank", "start_date": "2027-03-03",
                                               "end_date": "2027-03-03"}).json()
    assert r["substitution"] is None
    # Dora ist in keiner solchen Gruppe
    r = p["dora"].post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-03-03",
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


def test_nobody_in_group_available(make_user):
    p = setup(make_user)
    anna, paula = p["anna"], p["paula"]
    # Otto ist am 04.03. ebenfalls weg -> niemand aus der Gruppe an allen Tagen da
    o = req(p["otto"], "2027-03-04", "2027-03-04", substitute_id=p["anna_id"]).json()
    assert o["waiting_substitute"]
    need = anna.post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-03-04",
                                             "end_date": "2027-03-04"}).json()["substitution"]
    assert need["candidates"] == []
    a = req(anna, "2027-03-04", "2027-03-04").json()
    assert a["waiting_substitute"] is False
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    assert any(q["code"] == "vertretung_fehlt" for q in pend[a["id"]]["problems"])


def test_group_without_kind(make_user):
    paula, _ = make_user("paula", role="partner")
    g = paula.post("/api/org-groups", {"name": "Empfang"}).json()
    assert "Empfang" == g["name"]


def test_support_group_can_substitute_and_counts_as_present(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    eva, eva_id = make_user("eva")
    paula, _ = make_user("paula", role="partner")
    azubis = paula.post("/api/org-groups", {"name": "Auszubildende", "member_ids": [eva_id]}).json()
    emp = paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1,
                                         "member_ids": [anna_id, bert_id]}).json()
    b = req(bert, "2027-03-01", "2027-03-05").json()
    paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    body = {"type_code": "urlaub", "start_date": "2027-03-03", "end_date": "2027-03-03"}
    # ohne übergreifende Gruppe: „mindestens 1 anwesend“ verletzt, keine Vertretungspflicht
    r = paula.post("/api/absences/check", body | {"user_id": anna_id}).json()
    assert [q["level"] for q in r["problems"] if q["code"] == "vertretung"] == ["problem"]

    g = paula.put(f"/api/org-groups/{emp['id']}", {
        "name": "Empfang", "min_present": 1, "needs_substitute": True,
        "member_ids": [anna_id, bert_id], "support_group_ids": [azubis["id"]]}).json()
    assert [s["name"] for s in g["support_groups"]] == ["Auszubildende"]
    r = paula.post("/api/absences/check", body | {"user_id": anna_id}).json()
    # Eva ist da -> nur noch Hinweis; und Eva kann vertreten
    assert [q["level"] for q in r["problems"] if q["code"] == "vertretung"] == ["info"]
    assert [c["name"] for c in r["substitution"]["candidates"]] == ["Eva"]
    a = anna.post("/api/absences", body | {"substitute_id": eva_id}).json()
    assert eva.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    # Gruppe löschen entfernt auch die Verknüpfung
    assert paula.delete(f"/api/org-groups/{azubis['id']}").status_code == 200
    assert paula.get("/api/org-groups").json()[0]["support_groups"] == []
