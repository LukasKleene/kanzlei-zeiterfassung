"""Wer darf was sehen: Partner alles, Mitarbeitende nur Eigenes (plus im Kalender, wer wann
genehmigt abwesend ist – ohne Grund, nie Anträge oder Urlaubskonten anderer)."""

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

    # Kalender: alle Personen, aber Annas offener Antrag erscheint nicht
    cal = bert.get("/api/vacation/calendar?monat=2027-05").json()
    assert anna_id in [u["id"] for u in cal["users"]] and cal["full"] is False
    assert next(u for u in cal["users"] if u["id"] == anna_id)["cells"] == {}
    assert "Hochzeit" not in str(cal)

    # Druckfassung eines Antrags: nur eigene bzw. Partner/Verwaltung
    assert bert.get(f"/api/absences/{a['id']}/antrag").status_code == 404
    assert bert.get(f"/api/absences/{a['id']}/antrag.pdf").status_code == 404
    assert anna.get(f"/api/absences/{a['id']}/antrag").status_code == 200
    assert paula.get(f"/api/absences/{a['id']}/antrag.pdf").status_code == 200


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


def test_calendar_for_all_check_only_with_staffing_limit(make_user):
    """Kalender: alle sehen, wer wann genehmigt abwesend ist (04.12.2026). Die Antragsprüfung
    nennt anderen Überschneidungen weiterhin nur in Gruppen mit Untergrenze (03.12.2026)."""
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    carl, carl_id = make_user("carl")
    paula, _ = make_user("paula", role="partner")
    g = paula.post("/api/org-groups", {"name": "Team A",
                                       "member_ids": [anna_id, bert_id]}).json()
    a = req(anna, "2027-03-08", "2027-03-09").json()
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    req(anna, "2027-03-01", "2027-03-02", type_code="sonderurlaub", comment="Umzug")

    # Carl (keine gemeinsame Gruppe) sieht Annas Urlaub und „abwesend“ – ohne Grund
    cal = carl.get("/api/vacation/calendar?monat=2027-03").json()
    cells = next(u for u in cal["users"] if u["id"] == anna_id)["cells"]
    assert cells["2027-03-08"]["t"] == "urlaub"
    assert {c["t"] for c in cells.values()} <= {"urlaub", "abwesend"}
    assert "Umzug" not in str(cal) and "Sonderurlaub" not in str(cal)
    pdf = carl.get("/api/vacation/calendar.pdf?monat=2027-03").content
    assert b"(Anna) Tj" in pdf and b"(Carl) Tj" in pdf
    # kein Urlaubskonto anderer
    assert carl.get(f"/api/vacation/account?jahr=2027&user_id={anna_id}").status_code == 403

    # Prüfung ohne Untergrenze: Bert erfährt nichts über Anna
    body = {"type_code": "urlaub", "start_date": "2027-03-08", "end_date": "2027-03-09"}
    assert "Anna" not in str(bert.post("/api/absences/check", body).json())
    mine = bert.post("/api/absences", body).json()
    pend = {x["id"]: x for x in paula.get("/api/absences/pending").json()}
    assert "Anna" in vertretung(pend[mine["id"]]["problems"])[0]["text"]
    assert "Anna" not in str(bert.get("/api/absences").json())
    assert "Anna" not in str(bert.get(f"/api/absences/{mine['id']}/antrag").json())
    bert.post(f"/api/absences/{mine['id']}/cancel", {"reason": "neu planen"})

    # mit Untergrenze nennt die Prüfung die Überschneidung
    paula.put(f"/api/org-groups/{g['id']}", {"name": "Team A", "min_present": 1,
                                             "member_ids": [anna_id, bert_id]})
    assert "Anna" in str(bert.post("/api/absences/check", body).json())

