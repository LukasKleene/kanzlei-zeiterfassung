"""Vertretung je Gruppe (z. B. Empfang): keine, nur wenn sonst zu wenige da sind, oder immer.
Bevor ein Antrag an die Partner geht, muss die Vertretung selbst bestätigen."""

from test_vacation import req


def kinds(api):
    return [n["kind"] for n in api.get("/api/notifications").json()["items"]]


def setup(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    otto, otto_id = make_user("otto")
    carl, carl_id = make_user("carl")
    paula, _ = make_user("paula", role="partner")
    dora, _ = make_user("dora")          # nicht in der Gruppe
    g = paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1, "substitute_mode": "immer",
                                       "member_ids": [anna_id, bert_id, otto_id, carl_id]}).json()
    assert g["substitute_mode"] == "immer"
    # Vor der Regel: Bert ist 01.–05.03.2027 im Urlaub (genehmigt), Carl am 04.03.
    paula.put(f"/api/org-groups/{g['id']}", {"name": "Empfang", "min_present": 1,
                                            "member_ids": [anna_id, bert_id, otto_id, carl_id]})
    for api, s, e in ((bert, "2027-03-01", "2027-03-05"), (carl, "2027-03-04", "2027-03-04")):
        a = req(api, s, e).json()
        assert a["waiting_substitute"] is False
        assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    g = paula.put(f"/api/org-groups/{g['id']}", {"name": "Empfang", "min_present": 1,
                                                "substitute_mode": "immer",
                                                "member_ids": [anna_id, bert_id, otto_id, carl_id]}).json()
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
    # Bert und Carl aus setup() sind entschieden -> ihre Anträge stehen nicht mehr in der Glocke
    assert kinds(paula).count("antrag_neu") == 0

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
    assert "vertretung_bestaetigt" in kinds(anna) and kinds(paula).count("antrag_neu") == 1
    assert "vertretung_anfrage" not in kinds(otto)        # erledigt -> verschwunden

    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    x = pend[a["id"]]
    assert x["can_decide"] and not x["waiting_substitute"]
    info = [q for q in x["problems"] if q["code"] == "vertretung_bestaetigt"]
    assert info and "Otto" in info[0]["text"] and info[0]["level"] == "info"
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    assert "vertretung_steht" in kinds(otto) and "antrag_neu" not in kinds(paula)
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


def test_support_group_counts_only_as_confirmed_substitute(make_user):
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
        "name": "Empfang", "min_present": 1, "substitute_mode": "immer",
        "member_ids": [anna_id, bert_id], "support_group_ids": [azubis["id"]]}).json()
    assert [s["name"] for s in g["support_groups"]] == ["Auszubildende"]
    r = paula.post("/api/absences/check", body | {"user_id": anna_id}).json()
    # Eva kann vertreten, zählt aber erst nach ihrer Zusage als anwesend
    assert [q["level"] for q in r["problems"] if q["code"] == "vertretung"] == ["problem"]
    assert [c["name"] for c in r["substitution"]["candidates"]] == ["Eva"]
    a = anna.post("/api/absences", body | {"substitute_id": eva_id}).json()
    assert eva.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    # nach der Zusage: Mindestbesetzung erreicht -> nur noch Hinweis
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    assert [q["level"] for q in pend[a["id"]]["problems"] if q["code"] == "vertretung"] == ["info"]
    # Gruppe löschen entfernt auch die Verknüpfung
    assert paula.delete(f"/api/org-groups/{azubis['id']}").status_code == 200
    assert paula.get("/api/org-groups").json()[0]["support_groups"] == []


def test_only_when_otherwise_nobody_there(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    eva, eva_id = make_user("eva")
    paula, _ = make_user("paula", role="partner")
    azubis = paula.post("/api/org-groups", {"name": "Auszubildende", "member_ids": [eva_id]}).json()
    grp = {"name": "Empfang", "member_ids": [anna_id, bert_id], "support_group_ids": [azubis["id"]]}
    g = paula.post("/api/org-groups", grp).json()
    assert g["substitute_mode"] == "keine"
    b = req(bert, "2027-03-01", "2027-03-05").json()
    paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    paula.put(f"/api/org-groups/{g['id']}", grp | {"substitute_mode": "knapp"})

    def need(s, e):
        return anna.post("/api/absences/check", {"type_code": "urlaub", "start_date": s,
                                                 "end_date": e}).json()["substitution"]
    # Bert ist da -> keine Vertretung nötig
    assert need("2027-03-08", "2027-03-10") is None
    # nur die Tage ohne Bert; vertreten kann dann nur Eva (Auszubildende)
    n = need("2027-03-03", "2027-03-10")
    assert n["days"] == ["2027-03-03", "2027-03-04", "2027-03-05"]
    assert [c["name"] for c in n["candidates"]] == ["Eva"]
    # mit „mindestens 2 anwesend“ ist schon ein normaler Tag knapp (nur Bert da)
    paula.put(f"/api/org-groups/{g['id']}", grp | {"substitute_mode": "knapp", "min_present": 2})
    assert need("2027-03-08", "2027-03-08")["days"] == ["2027-03-08"]
    # „keine“ schaltet es ab
    paula.put(f"/api/org-groups/{g['id']}", grp | {"substitute_mode": "keine"})
    assert need("2027-03-03", "2027-03-10") is None


def test_new_employee_needs_group(make_user, admin_api):
    paula, _ = make_user("paula", role="partner")
    body = {"username": "neu", "display_name": "Neu", "role": "employee",
            "tracking_start": "2026-12-01"}
    assert admin_api.post("/api/admin/users", body).status_code == 200      # noch keine Gruppen
    g = paula.post("/api/org-groups", {"name": "Empfang"}).json()
    r = admin_api.post("/api/admin/users", body | {"username": "neu2"})
    assert r.status_code == 400 and "Gruppe" in r.json()["detail"]
    assert admin_api.post("/api/admin/users", body | {"username": "neu3", "group_ids": [999]}).status_code == 400
    r = admin_api.post("/api/admin/users", body | {"username": "neu4", "group_ids": [g["id"]]})
    assert r.status_code == 200
    members = paula.get("/api/org-groups").json()[0]["members"]
    assert [m["id"] for m in members] == [r.json()["user"]["id"]]
    # Partner ohne Gruppe ist erlaubt
    assert admin_api.post("/api/admin/users", body | {"username": "p2", "role": "partner"}).status_code == 200


def test_confirmed_substitute_of_colleague_counts_for_min_present(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    eva, eva_id = make_user("eva")
    paula, _ = make_user("paula", role="partner")
    azubis = paula.post("/api/org-groups", {"name": "Auszubildende", "member_ids": [eva_id]}).json()
    paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1, "substitute_mode": "immer",
                                   "member_ids": [anna_id, bert_id],
                                   "support_group_ids": [azubis["id"]]})
    body = {"type_code": "urlaub", "start_date": "2027-03-03", "end_date": "2027-03-03"}
    b = bert.post("/api/absences", body | {"substitute_id": eva_id}).json()
    eva.post(f"/api/absences/{b['id']}/substitution", {"accept": True})
    paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    # Eva vertritt Bert am 03.03. -> zählt für den Empfang; Annas Antrag bleibt im Rahmen
    r = paula.post("/api/absences/check", body | {"user_id": anna_id}).json()
    assert [q["level"] for q in r["problems"] if q["code"] == "vertretung"] == ["info"]
    # am 04.03. vertritt Eva niemanden -> Bert ist da, auch im Rahmen; ohne Bert wäre es knapp
    r = paula.post("/api/absences/check", {**body, "start_date": "2027-03-04",
                                           "end_date": "2027-03-04", "user_id": anna_id}).json()
    assert [q for q in r["problems"] if q["code"] == "vertretung"] == []
