"""Wer darf was sehen: Partner alles, Mitarbeitende nur Eigenes (plus genehmigte
Abwesenheiten ihrer Gruppenkollegen, nie deren Anträge)."""

from test_vacation import req


def vertretung(problems):
    return [p for p in problems if p["code"] == "vertretung"]


def test_employee_sees_only_own_data(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    paula, _ = make_user("paula", role="partner")
    a = req(anna, "2027-05-03", "2027-05-04", comment="Hochzeit").json()

    # fremde Abwesenheiten, Anträge, Urlaubskonto, Zeiten: gesperrt
    for url in (f"/api/absences?user_id={anna_id}", "/api/absences?user_id=0",
                "/api/absences/pending", "/api/vacation/overview?jahr=2027",
                f"/api/vacation/account?jahr=2027&user_id={anna_id}",
                f"/api/entries?user_id={anna_id}&von=2027-05-01&bis=2027-05-31",
                f"/api/report/month?monat=2027-05&user_id={anna_id}"):
        assert bert.get(url).status_code == 403, url
    assert bert.post(f"/api/absences/{a['id']}/cancel", {"reason": "Test"}).status_code == 403

    # eigene Liste enthält nur Eigenes
    assert bert.get("/api/absences").json() == []
    assert [x["user_id"] for x in anna.get("/api/absences").json()] == [anna_id]

    # Partner sehen alles
    assert paula.get(f"/api/absences?user_id={anna_id}").status_code == 200
    assert [x["id"] for x in paula.get("/api/absences/pending").json()] == [a["id"]]
    assert paula.get(f"/api/vacation/account?jahr=2027&user_id={bert_id}").status_code == 200

    # ohne gemeinsame Gruppe: im Kalender nur sich selbst
    cal = bert.get("/api/vacation/calendar?monat=2027-05").json()
    assert [u["id"] for u in cal["users"]] == [bert_id] and cal["full"] is False


def test_check_never_reveals_colleagues_requests(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    otto, _ = make_user("otto")
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Sekretariat", "max_absent": 1,
                                   "member_ids": [anna_id, bert_id]})
    body = {"type_code": "urlaub", "start_date": "2027-08-09", "end_date": "2027-08-13"}

    # Anna hat nur beantragt: Bert erfährt davon nichts
    a = req(anna, "2027-08-02", "2027-08-13").json()
    r = bert.post("/api/absences/check", body).json()
    assert vertretung(r["problems"]) == []
    assert "Anna" not in str(r)
    mine = bert.post("/api/absences", body).json()
    assert vertretung(mine["problems"]) == []

    # Partner sehen die Überschneidung mit dem offenen Antrag
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    txt = vertretung(pend[mine["id"]]["problems"])[0]["text"]
    assert "Anna" in txt and "beantragt" in txt

    # nach Genehmigung: Bert sieht Anna als Gruppenkollegin, aber ohne Status/Begründung
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    bert.post(f"/api/absences/{mine['id']}/cancel", {"reason": "neu planen"})
    r = bert.post("/api/absences/check", body).json()
    probs = vertretung(r["problems"])
    assert len(probs) == 1 and probs[0]["level"] == "problem"
    assert "Anna (Urlaub, 02.08." in probs[0]["text"]
    assert "genehmigt" not in probs[0]["text"]

    # Abgelehnte Anträge der Kollegin bleiben unsichtbar – auch im Kalender
    a2 = req(anna, "2027-09-06", "2027-09-08").json()
    paula.post(f"/api/absences/{a2['id']}/decision", {"approve": False, "note": "Fristsache"})
    cal = bert.get("/api/vacation/calendar?monat=2027-09").json()
    anna_cells = next(u for u in cal["users"] if u["id"] == anna_id)["cells"]
    assert anna_cells == {}
    assert "Fristsache" not in str(bert.post("/api/absences/check", {
        "type_code": "urlaub", "start_date": "2027-09-06", "end_date": "2027-09-06"}).json())

    # Otto (keine Gruppe) bekommt nie Hinweise auf Anna
    r = otto.post("/api/absences/check", body).json()
    assert vertretung(r["problems"]) == []


def test_partner_entry_shows_employee_only_own_view(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Team", "member_ids": [anna_id, bert_id]})
    req(anna, "2027-10-04", "2027-10-08")                              # offen
    r = paula.post("/api/absences", {"type_code": "urlaub", "start_date": "2027-10-04",
                                     "end_date": "2027-10-05", "user_id": bert_id}).json()
    assert "Anna" in str(vertretung(r["problems"]))                    # Partner: voll
    own = bert.get("/api/absences").json()
    assert vertretung(own[0]["problems"]) == []                        # Bert: nichts von Anna


def test_colleagues_hidden_without_staffing_limit(make_user):
    """Fremder Urlaub (und „abwesend“) nur, wenn die eigene Gruppe eine Untergrenze hat."""
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    carl, carl_id = make_user("carl")
    paula, _ = make_user("paula", role="partner")
    g = paula.post("/api/org-groups", {"name": "Team A",
                                       "member_ids": [anna_id, bert_id]}).json()
    a = req(anna, "2027-03-08", "2027-03-09").json()
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    req(anna, "2027-03-01", "2027-03-02", type_code="krank")

    def names(api):
        return [u["display_name"] for u in api.get("/api/vacation/calendar?monat=2027-03")
                .json()["users"]]

    # ohne Untergrenze: Bert sieht nur sich – im Kalender, im PDF und bei der Prüfung
    assert names(bert) == ["Bert"]
    pdf = bert.get("/api/vacation/calendar.pdf?monat=2027-03").content
    assert b"(Anna) Tj" not in pdf and b"(Bert) Tj" in pdf
    body = {"type_code": "urlaub", "start_date": "2027-03-08", "end_date": "2027-03-09"}
    assert "Anna" not in str(bert.post("/api/absences/check", body).json())
    # Partner sehen weiterhin alles, auch die Überschneidung
    assert "Anna" in names(paula)
    mine = bert.post("/api/absences", body).json()
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    assert "Anna" in vertretung(pend[mine["id"]]["problems"])[0]["text"]
    assert "Anna" not in str(bert.get("/api/absences").json())
    bert.post(f"/api/absences/{mine['id']}/cancel", {"reason": "neu planen"})

    # jede Art von Untergrenze macht den Urlaub der Gruppe sichtbar
    for extra in ({"min_present": 1}, {"max_absent": 1}, {"substitute_mode": "knapp"}):
        paula.put(f"/api/org-groups/{g['id']}", {"name": "Team A",
                                                 "member_ids": [anna_id, bert_id], **extra})
        assert names(bert) == ["Anna", "Bert"], extra
        assert "Anna" in str(bert.post("/api/absences/check", body).json()), extra
    # „mindestens 0 anwesend“ bzw. Vertretung bei jedem Antrag ist keine Untergrenze
    for extra in ({"min_present": 0}, {"substitute_mode": "immer"}):
        paula.put(f"/api/org-groups/{g['id']}", {"name": "Team A",
                                                 "member_ids": [anna_id, bert_id], **extra})
        assert names(bert) == ["Bert"], extra

    # Wer in einer zweiten Gruppe mit Untergrenze ist, sieht nur deren Mitglieder
    paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1,
                                   "member_ids": [bert_id, carl_id]})
    assert names(bert) == ["Bert", "Carl"]
    assert names(anna) == ["Anna"]
