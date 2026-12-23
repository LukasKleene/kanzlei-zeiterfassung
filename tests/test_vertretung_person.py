"""Urlaubsvertretung direkt bei der Person, ohne eigens angelegte Gruppe."""

BODY = {"type_code": "urlaub", "start_date": "2027-03-03", "end_date": "2027-03-04"}


def setup(make_user):
    p, ids = {}, {}
    for n in ("anna", "bert", "carl", "dora"):
        p[n], ids[n] = make_user(n)
    p["paula"], ids["paula"] = make_user("paula", role="partner")
    p["paula"].post("/api/org-groups", {"name": "Sekretariat", "member_ids": [ids["anna"], ids["bert"]]})
    return p, ids


def names(api, body=BODY):
    need = api.post("/api/absences/check", body).json()["substitution"]
    return need and [c["name"] for c in need["candidates"]]


def save(api, uid, *subs, required=True):
    return api.put(f"/api/person-substitutions/{uid}", {"required": required, "substitute_ids": list(subs)})


def test_flow_only_for_this_person(make_user):
    p, ids = setup(make_user)
    anna, carl, paula = p["anna"], p["carl"], p["paula"]
    assert names(anna) is None
    r = save(paula, ids["anna"], ids["carl"], ids["dora"])
    assert r.status_code == 200 and [s["display_name"] for s in r.json()["substitutes"]] == ["Carl", "Dora"]
    assert [s["display_name"] for s in paula.get("/api/person-substitutions").json()] == ["Anna"]

    # Bert aus derselben Gruppe braucht keine Vertretung und kommt auch nicht infrage
    assert names(anna) == ["Carl", "Dora"] and names(p["bert"]) is None
    assert names(anna, BODY | {"type_code": "krank"}) is None
    assert anna.post("/api/absences", BODY).status_code == 400
    assert anna.post("/api/absences", BODY | {"substitute_id": ids["bert"]}).status_code == 400

    a = anna.post("/api/absences", BODY | {"substitute_id": ids["carl"]}).json()
    assert a["waiting_substitute"]
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 409
    assert carl.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200

    assert save(paula, ids["anna"], required=False).json()["required"] is False
    assert names(anna, BODY | {"start_date": "2027-04-07", "end_date": "2027-04-07"}) is None


def test_combined_with_group(make_user):
    p, ids = setup(make_user)
    g = p["paula"].get("/api/org-groups").json()[0]
    p["paula"].put(f"/api/org-groups/{g['id']}", {"name": "Sekretariat", "substitute_mode": "immer",
                                                  "member_ids": [ids["anna"], ids["bert"]]})
    save(p["paula"], ids["anna"], ids["carl"])
    need = p["anna"].post("/api/absences/check", BODY).json()["substitution"]
    assert need["group"] == "Anna, Sekretariat" and len(need["slots"]) == 2
    assert [c["name"] for c in need["candidates"]] == ["Bert", "Carl"]


def test_validation_and_rights(make_user):
    p, ids = setup(make_user)
    assert save(p["paula"], ids["anna"]).status_code == 400
    assert save(p["paula"], ids["anna"], ids["anna"]).status_code == 400
    assert save(p["paula"], ids["anna"], 9999).status_code == 400
    assert save(p["paula"], 9999, ids["carl"]).status_code == 404
    assert save(p["anna"], ids["anna"], ids["carl"]).status_code == 403
    assert p["anna"].get("/api/person-substitutions").status_code == 403


def test_deleted_substitute(make_user, admin_api):
    p, ids = setup(make_user)
    save(p["paula"], ids["anna"], ids["carl"])
    r = admin_api.post(f"/api/admin/users/{ids['carl']}/delete", {"confirm": "LÖSCHEN"})
    assert r.status_code == 200, r.text
    assert p["paula"].get("/api/person-substitutions").json()[0]["substitutes"] == []
    # Niemand übrig: Antrag geht mit Hinweis direkt an die Partner
    a = p["anna"].post("/api/absences", BODY)
    assert a.status_code == 200 and not a.json()["waiting_substitute"]
