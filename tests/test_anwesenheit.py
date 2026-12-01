"""Dashboard „Anwesenheit je Gruppe“: nur Partner, Status je Person, Ampel."""

from datetime import date

from zeiterfassung.presence import ampel, presence_by_group

from test_vacation import req


def counts(**kw):
    base = {k: 0 for k in ("da", "urlaub", "krank", "abwesend", "frei", "fehlt")}
    return {**base, **kw}


def test_ampel_rules():
    assert ampel(None, counts(da=0)) is None
    assert ampel(2, counts(da=2)) == "gruen"
    assert ampel(2, counts(da=1, fehlt=1)) == "gelb"      # noch erreichbar
    assert ampel(2, counts(da=1, urlaub=1, krank=1)) == "rot"
    assert ampel(0, counts()) == "gruen"


def test_only_partners_see_dashboard(make_user, admin_api):
    mia, _ = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    assert mia.get("/api/partner/anwesenheit").status_code == 403
    # Verwaltung ohne Partnerrolle auch nicht (zeigt Krankheit)
    assert admin_api.get("/api/partner/anwesenheit").status_code == 403
    assert paula.get("/api/partner/anwesenheit").status_code == 200


def test_running_counts_as_present(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    otto, otto_id = make_user("otto")
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1,
                                   "member_ids": [anna_id, bert_id]})
    anna.post("/api/clock/start")
    data = paula.get("/api/partner/anwesenheit").json()
    empfang = next(g for g in data["groups"] if g["name"] == "Empfang")
    assert empfang["counts"]["da"] == 1 and empfang["total"] == 2
    assert empfang["ampel"] == "gruen"
    st = {m["id"]: m for m in empfang["members"]}
    assert st[anna_id]["status"] == "da" and st[anna_id]["since"]
    assert st[bert_id]["status"] != "da"
    # Otto und Paula ohne Gruppe erscheinen unter „Ohne Gruppe“
    rest = next(g for g in data["groups"] if g["id"] is None)
    assert otto_id in [m["id"] for m in rest["members"]] and rest["ampel"] is None

    anna.post("/api/clock/stop")
    data = paula.get("/api/partner/anwesenheit").json()
    empfang = next(g for g in data["groups"] if g["name"] == "Empfang")
    assert empfang["counts"]["da"] == 0


def test_reasons_and_red_light(app, make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    carl, carl_id = make_user("carl", schedule={
        "valid_from": "2020-01-01", "mon": 480, "tue": 480, "vacation_days_per_year": 30})
    dora, dora_id = make_user("dora")
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Sekretariat", "min_present": 2,
                                   "member_ids": [anna_id, bert_id, carl_id, dora_id]})
    day = date(2027, 3, 3)                       # Mittwoch
    u = req(anna, "2027-03-01", "2027-03-05").json()
    paula.post(f"/api/absences/{u['id']}/decision", {"approve": True})
    assert req(bert, "2027-03-03", "2027-03-03", type_code="krank").status_code == 200

    db = app.state.db
    with db.conn() as c:
        data = presence_by_group(c, day=day)
    g = next(g for g in data["groups"] if g["name"] == "Sekretariat")
    st = {m["id"]: m["status"] for m in g["members"]}
    assert st == {anna_id: "urlaub", bert_id: "krank", carl_id: "frei", dora_id: "fehlt"}
    # 0 da, nur Dora könnte noch kommen -> Mindestbesetzung 2 nicht erreichbar
    assert g["ampel"] == "rot"
    assert g["counts"] == counts(urlaub=1, krank=1, frei=1, fehlt=1)

    # Dora stempelt ein, Mindestbesetzung bleibt unterschritten
    dora.post("/api/clock/start")
    with db.conn() as c:
        g = next(g for g in presence_by_group(c, day=day)["groups"] if g["name"] == "Sekretariat")
    assert g["counts"]["da"] == 1 and g["ampel"] == "rot"


def test_support_group_counts_for_group(make_user):
    anna, anna_id = make_user("anna")
    azubi, azubi_id = make_user("azubi")
    paula, _ = make_user("paula", role="partner")
    gid = paula.post("/api/org-groups", {"name": "Auszubildende", "member_ids": [azubi_id]}).json()["id"]
    r = paula.post("/api/org-groups", {"name": "Empfang", "min_present": 1, "member_ids": [anna_id],
                                       "support_group_ids": [gid]})
    assert r.status_code == 200, r.text
    azubi.post("/api/clock/start")
    data = paula.get("/api/partner/anwesenheit").json()
    empfang = next(g for g in data["groups"] if g["name"] == "Empfang")
    assert empfang["counts"]["da"] == 1 and empfang["ampel"] == "gruen"
    helper = next(m for m in empfang["members"] if m["id"] == azubi_id)
    assert helper["support"] is True and helper["status"] == "da"
    # Azubi ist Mitglied der eigenen Gruppe, nicht „Ohne Gruppe“
    rest = [m["id"] for g in data["groups"] if g["id"] is None for m in g["members"]]
    assert azubi_id not in rest
