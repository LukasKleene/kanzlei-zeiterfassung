"""Genehmigter Urlaub erscheint im Kalender – für die Person, die Partner und Gruppenkollegen."""

from test_vacation import req


def _cells(api, monat, uid):
    cal = api.get(f"/api/vacation/calendar?monat={monat}").json()
    return next((u["cells"] for u in cal["users"] if u["id"] == uid), None)


def test_approved_vacation_shows_in_calendar(make_user):
    # wie in der Oberfläche angelegt: nur Wochenstunden, Konto ab heute
    anna, anna_id = make_user("anna", tracking_start="2026-12-01",
                              schedule={"valid_from": "2026-12-01", "weekly_minutes": 2400,
                                        "vacation_days_per_year": 30})
    bert, bert_id = make_user("bert")
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Sekretariat", "min_present": 1,
                                   "member_ids": [anna_id, bert_id]})

    # Urlaub über den Jahreswechsel
    a = req(anna, "2026-12-28", "2027-01-08").json()
    assert not _cells(bert, "2027-01", anna_id)          # Antrag: für Kollegen unsichtbar
    r = paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    assert r.status_code == 200, r.text

    for monat, tage in (("2026-12", ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]),
                        ("2027-01", ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07",
                                     "2027-01-08"])):
        for viewer in (anna, paula, bert):
            cells = _cells(viewer, monat, anna_id)
            assert sorted(cells) == tage, (monat, cells)
            assert all(c["s"] == "genehmigt" and c["t"] == "urlaub" for c in cells.values())

    # Die Benachrichtigung führt direkt in den richtigen Kalendermonat
    n = anna.get("/api/notifications").json()["items"][0]
    assert "genehmigt" in n["title"] and n["link"] == "#/urlaub/kalender?monat=2026-12"


def test_rejected_notification_links_to_year(make_user):
    anna, _ = make_user("anna")
    paula, _ = make_user("paula", role="partner")
    a = req(anna, "2027-03-01", "2027-03-05").json()
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": False, "note": "Fristsache"})
    n = anna.get("/api/notifications").json()["items"][0]
    assert n["link"] == "#/urlaub?jahr=2027"
    assert _cells(paula, "2027-03", a["user_id"]) == {}


def _groups(api, monat="2027-03"):
    cal = api.get(f"/api/vacation/calendar?monat={monat}").json()
    names = {u["id"]: u["display_name"] for u in cal["users"]}
    return [(g["name"], g["own"], [names[i] for i in g["user_ids"]]) for g in cal["groups"]]


def test_calendar_split_by_group_own_first(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    carl, carl_id = make_user("carl")
    otto, _ = make_user("otto")
    paula, paula_id = make_user("paula", role="partner")
    for name, ids in (("Empfang", [anna_id, bert_id]), ("Sekretariat", [bert_id, carl_id, paula_id]),
                      ("Leer", [])):
        assert paula.post("/api/org-groups", {"name": name, "member_ids": ids}).status_code == 200

    empfang, sekretariat = ["Anna", "Bert"], ["Bert", "Carl", "Paula"]
    # eigene Gruppe zuerst; wer in mehreren Gruppen ist, steht in jeder; leere Gruppen fehlen
    assert _groups(carl) == [("Sekretariat", True, sekretariat), ("Partner", False, ["Paula"]),
                             ("Empfang", False, empfang), ("Ohne Gruppe", False, ["Otto"])]
    assert _groups(bert)[:2] == [("Empfang", True, empfang), ("Sekretariat", True, sekretariat)]
    assert [g[0] for g in _groups(otto)] == ["Partner", "Empfang", "Sekretariat", "Ohne Gruppe"]
    assert [g[:2] for g in _groups(paula)][:3] == [("Partner", True), ("Sekretariat", True),
                                                   ("Empfang", False)]

    pdf = carl.get("/api/vacation/calendar.pdf?monat=2027-03").content
    assert pdf.index(b"(Sekretariat)") < pdf.index(b"(Empfang)") < pdf.index(b"(Ohne Gruppe)")
