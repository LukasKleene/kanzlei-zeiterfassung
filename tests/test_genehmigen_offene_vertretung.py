"""Partner genehmigen einen Antrag, obwohl die Vertretung noch nicht geantwortet hat: Die
angefragte Vertretung gilt dann verbindlich, als hätte sie selbst zugesagt (28.12.2026)."""

import pytest

MON, TUE = "2027-03-01", "2027-03-02"


def kinds(api):
    return [n["kind"] for n in api.get("/api/notifications").json()["items"]]


@pytest.fixture
def p(make_user):
    out, ids = {}, {}
    for n in ("anna", "bert", "carl"):
        out[n], ids[n] = make_user(n)
    out["paula"], ids["paula"] = make_user("paula", role="partner")
    out["paula"].post("/api/org-groups", {"name": "Empfang", "substitute_mode": "immer",
                                          "member_ids": [ids["anna"], ids["bert"], ids["carl"]]})
    return out | {"ids": ids}


def antrag(p, **kw):
    r = p["anna"].post("/api/absences", {"type_code": "urlaub", "start_date": MON,
                                         "end_date": TUE} | kw)
    assert r.status_code == 200 and r.json()["waiting_substitute"], r.text
    return r.json()["id"]


def pending(p, aid):
    return {x["id"]: x for x in p["paula"].get("/api/absences/pending").json()}[aid]


def decide(p, aid, **kw):
    return p["paula"].post(f"/api/absences/{aid}/decision", {"approve": True} | kw)


def test_approval_binds_the_asked_person(p):
    aid = antrag(p, substitute_id=p["ids"]["bert"])
    x = pending(p, aid)
    assert x["can_decide"] and x["can_approve"]
    assert [[q["name"] for q in o["people"]] for o in x["open_substitutes"]] == [["Bert"], ["Bert"]]
    codes = {q["code"] for q in x["problems"]}
    assert "vertretung_offen" in codes and "vertretung_fehlt" not in codes

    r = decide(p, aid)
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "genehmigt" and a["substitute"]["status"] == "bestaetigt"
    assert {(s["name"], s["set_by_name"]) for s in a["substitute"]["slots"]} == {("Bert", "Paula")}
    assert any("festgelegt von Paula" in q["text"] for q in a["problems"])

    # Bert: Anfrage weg, Vertretung steht fest und ist nicht mehr ablehnbar
    s = p["bert"].get("/api/substitutions").json()
    assert s["open"] == [] and s["confirmed"][0]["status"] == "genehmigt"
    assert "vertretung_anfrage" not in kinds(p["bert"])
    n = [n for n in p["bert"].get("/api/notifications").json()["items"]
         if n["kind"] == "vertretung_steht"]
    assert len(n) == 1 and "Paula" in n[0]["body"]
    assert p["bert"].post(f"/api/absences/{aid}/substitution", {"accept": False}).status_code == 409
    # wirkt wie eine eigene Zusage: Hinweis beim eigenen Urlaub
    probs = p["bert"].post("/api/absences/check", {"type_code": "urlaub", "start_date": MON,
                                                   "end_date": MON}).json()["problems"]
    assert any(q["code"] == "vertretung_zugesagt" for q in probs)
    log = p["paula"].get("/api/audit").json()
    assert "vertretung_festgelegt" in str(log)
    assert p["anna"].get(f"/api/absences/{aid}/antrag.pdf").status_code == 200


def test_several_asked_partner_chooses(p):
    aid = antrag(p, substitute_team=True)
    assert decide(p, aid).status_code == 400                      # wer denn?
    slots = [o["slot_id"] for o in pending(p, aid)["open_substitutes"]]
    who = [p["ids"]["bert"], p["ids"]["carl"]]
    # unvollständig, leer oder nicht angefragt: nichts wird genehmigt
    for bad in ([], [{"slot_id": slots[0], "user_id": who[0]}],
                [{"slot_id": s, "user_id": p["ids"]["paula"]} for s in slots]):
        assert decide(p, aid, substitutes=bad).status_code == 409
    assert pending(p, aid)["substitute"]["status"] == "offen"
    r = decide(p, aid, substitutes=[{"slot_id": s, "user_id": u} for s, u in zip(slots, who)])
    assert r.status_code == 200, r.text
    assert [s["name"] for s in r.json()["substitute"]["slots"]] == ["Bert", "Carl"]
    for n in ("bert", "carl"):
        assert {"vertretung_steht", "vertretung_vergeben"} <= set(kinds(p[n]))


def test_own_confirmation_is_kept(p):
    aid = antrag(p, substitute_team=True)
    first = p["bert"].get("/api/substitutions").json()["open"][0]["slots"][0]["id"]
    p["bert"].post(f"/api/absences/{aid}/substitution", {"accept": True, "slot_ids": [first]})
    o = pending(p, aid)["open_substitutes"]
    assert len(o) == 1
    r = decide(p, aid, substitutes=[{"slot_id": o[0]["slot_id"], "user_id": p["ids"]["carl"]}])
    assert [(s["name"], s["set_by_name"]) for s in r.json()["substitute"]["slots"]] == [
        ("Bert", None), ("Carl", "Paula")]


def test_not_after_decline_or_when_absent(p):
    aid = antrag(p, substitute_id=p["ids"]["bert"])
    p["bert"].post(f"/api/absences/{aid}/substitution", {"accept": False})
    x = pending(p, aid)
    assert x["can_decide"] and not x["can_approve"]
    assert decide(p, aid).status_code == 409
    # Partnerin fragt Carl an und kann sofort genehmigen – außer Carl ist selbst nicht da
    assert p["paula"].post(f"/api/absences/{aid}/substitute",
                           {"substitute_id": p["ids"]["carl"]}).status_code == 200
    k = p["carl"].post("/api/absences", {"type_code": "krank", "start_date": TUE, "end_date": TUE})
    r = decide(p, aid)
    assert r.status_code == 409 and "Carl" in r.json()["detail"]
    assert pending(p, aid)["substitute"]["status"] == "offen"
    p["carl"].post(f"/api/absences/{k.json()['id']}/cancel", {})
    assert decide(p, aid).status_code == 200


def test_reject_while_waiting_and_only_partners(p, make_user):
    aid = antrag(p, substitute_id=p["ids"]["bert"])
    assert p["bert"].post(f"/api/absences/{aid}/decision", {"approve": True}).status_code == 403
    assert decide(p, aid, approve=False, note="Frist läuft").status_code == 200
    assert p["bert"].get("/api/substitutions").json() == {"open": [], "confirmed": []}
    assert "vertretung_entfaellt" in kinds(p["bert"]) and "vertretung_steht" not in kinds(p["bert"])
