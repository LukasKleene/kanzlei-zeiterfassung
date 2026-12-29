from datetime import date

from zeiterfassung.db import connect
from zeiterfassung.vacation import Person, fmt_ranges

PART_TIME = {"valid_from": "2020-01-01", "mon": 360, "tue": 360, "wed": 360,
             "vacation_days_per_year": 18}


def person(app, uid):
    return Person(connect(app.state.db.path), uid)


def req(api, start, end, type_code="urlaub", **kw):
    body = {"type_code": type_code, "start_date": start, "end_date": end, **kw}
    return api.post("/api/absences", body)


def codes(problems, level="problem"):
    return [p["code"] for p in problems if p["level"] == level]


# --------------------------------------------------------------- Tage zählen
def test_workdays_skip_weekend_and_nrw_holidays(app, make_user):
    _, uid = make_user()
    p = person(app, uid)
    row = {"start_date": "2026-12-21", "end_date": "2026-12-27", "start_half": 0, "end_half": 0}
    days = p.days_of(row)
    # 25.12. (Fr) ist Feiertag, 26./27. Wochenende
    assert sorted(days) == [date(2026, 12, d) for d in (21, 22, 23, 24)]
    # Fronleichnam 2026 (04.06.) ist in NRW Feiertag
    row = {"start_date": "2026-06-01", "end_date": "2026-06-05", "start_half": 0, "end_half": 0}
    assert sum(p.days_of(row).values()) == 4


def test_part_time_counts_own_workdays_and_half_days(app, make_user, admin_api):
    _, uid = make_user("tina", schedule=PART_TIME)
    paula, _ = make_user("paula", role="partner")
    r = paula.post("/api/vacation/special-days", {"date": "2026-12-24", "name": "Heiligabend",
                                                   "target_factor": 0.5})
    assert r.status_code == 200, r.text
    p = person(app, uid)
    week = {"start_date": "2026-11-16", "end_date": "2026-11-22", "start_half": 0, "end_half": 0}
    assert sum(p.days_of(week).values()) == 3
    half = {"start_date": "2026-11-16", "end_date": "2026-11-18", "start_half": 1, "end_half": 0}
    assert sum(p.days_of(half).values()) == 2.5
    xmas = {"start_date": "2026-12-21", "end_date": "2026-12-25", "start_half": 0, "end_half": 0}
    # Mo 21., Di 22., Mi 23. = 3 Arbeitstage; Do 24. ist kein Arbeitstag der Teilzeitkraft
    assert sum(p.days_of(xmas).values()) == 3
    _, uid2 = make_user("vera")
    # Vollzeit: Heiligabend als halber Sondertag zählt als halber Urlaubstag
    assert sum(person(app, uid2).days_of(xmas).values()) == 3.5


def test_entitlement_pro_rata_on_change_and_entry(app, make_user, admin_api):
    _, uid = make_user()
    admin_api.post(f"/api/admin/users/{uid}/schedules", {**PART_TIME, "valid_from": "2026-07-01"})
    p = person(app, uid)
    assert p.entitlement(2026)[0] == 15 + 9        # 6 Monate 30 Tage, 6 Monate 18 Tage
    _, uid2 = make_user("neu")
    with app.state.db.tx() as c:
        c.execute("UPDATE users SET entry_date = '2026-04-15' WHERE id = ?", (uid2,))
    # volle Monate Mai–Dez = 8/12 von 30 = 20
    assert person(app, uid2).entitlement(2026)[0] == 20


def test_fmt_ranges():
    ds = [date(2026, 8, d) for d in (3, 4, 5, 10)]
    assert fmt_ranges(ds) == "03.08.–05.08.2026, 10.08.2026"


# ------------------------------------------------------ Antrag und Entscheidung
def test_request_approval_flow_with_notifications(make_user):
    mia, mia_id = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    peter, _ = make_user("peter", role="partner")

    r = mia.post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-08-02",
                                         "end_date": "2027-08-13"})
    assert r.status_code == 200 and r.json()["days"] == 10 and not r.json()["errors"]

    r = req(mia, "2027-08-02", "2027-08-13", comment="Sommerurlaub")
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["status"] == "beantragt" and a["days"] == 10

    # Beide Partner werden benachrichtigt
    for p in (paula, peter):
        n = p.get("/api/notifications").json()
        new = [x for x in n["items"] if x["kind"] == "antrag_neu"]
        assert len(new) == 1 and "Mia" in new[0]["title"]

    pend = paula.get("/api/absences/pending").json()
    assert [x["id"] for x in pend] == [a["id"]] and pend[0]["can_decide"]
    assert mia.get("/api/absences/pending").status_code == 403

    # Ablehnung braucht Begründung; Genehmigung nicht
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": False}).status_code == 400
    r = paula.post(f"/api/absences/{a['id']}/decision", {"approve": True, "note": "Viel Erholung"})
    assert r.status_code == 200 and r.json()["status"] == "genehmigt"
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 409

    n = mia.get("/api/notifications").json()
    assert "genehmigt" in n["items"][0]["title"] and n["items"][0]["body"] == "Viel Erholung"
    assert mia.post("/api/notifications/read-all").status_code == 200
    assert mia.get("/api/notifications").json()["unread"] == 0

    acc = mia.get("/api/vacation/account?jahr=2027").json()
    assert acc["planned"] == 10 and acc["entitlement"] == 30

    log = paula.get(f"/api/audit?user_id={mia_id}").json()
    assert [e["action"] for e in log[:2]] == ["genehmigt", "beantragt"]


def test_partner_cannot_decide_own_and_employee_cannot_decide(make_user):
    mia, _ = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    own = req(paula, "2027-03-01", "2027-03-03").json()
    assert paula.post(f"/api/absences/{own['id']}/decision", {"approve": True}).status_code == 403
    assert mia.post(f"/api/absences/{own['id']}/decision", {"approve": True}).status_code == 403


def test_entitlement_problem_and_overlap_error(make_user):
    mia, mia_id = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    r = paula.post("/api/vacation/adjustments", {"user_id": mia_id, "year": 2027,
                                                 "kind": "bereits_genommen", "days": 57,
                                                 "reason": "Test"})
    assert r.status_code == 200
    # 2027: 30 Anspruch + 30 Übertrag (nur bis 31.03.) – 57 bereits genommen = 3 übrig
    r = req(mia, "2027-06-07", "2027-06-11")          # 5 Tage, nach dem Verfall
    assert r.status_code == 200
    assert "anspruch" in codes(r.json()["problems"])
    # Überschneidung mit eigenem Antrag ist ein harter Fehler
    r = req(mia, "2027-06-10", "2027-06-14")
    assert r.status_code == 400 and "schon" in r.json()["detail"]
    # Krankheit darf Urlaub überlagern
    r = req(mia, "2027-06-10", "2027-06-10", type_code="krank")
    assert r.status_code == 200 and r.json()["status"] == "genehmigt"


def test_group_overlap_problem_and_limit(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    paula, _ = make_user("paula", role="partner")
    g = paula.post("/api/org-groups", {"name": "Sekretariat", "kind": "vertretung",
                                       "max_absent": 1, "member_ids": [anna_id, bert_id]})
    assert g.status_code == 200, g.text
    a = req(anna, "2027-08-02", "2027-08-13").json()
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})

    r = bert.post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-08-09",
                                          "end_date": "2027-08-20"}).json()
    probs = [p for p in r["problems"] if p["code"] == "vertretung"]
    assert probs and probs[0]["level"] == "problem"
    assert "Anna" in probs[0]["text"] and "5 Arbeitstag" in probs[0]["text"]
    assert "09.08.–13.08.2027" in probs[0]["text"]

    # Krankheit anderer bleibt vertraulich
    req(anna, "2027-09-06", "2027-09-07", type_code="krank")
    r = bert.post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-09-06",
                                          "end_date": "2027-09-06"}).json()
    txt = [p for p in r["problems"] if p["code"] == "vertretung"][0]["text"]
    assert "abwesend" in txt and "Krank" not in txt

    # Rahmen erweitert: zwei gleichzeitig erlaubt -> nur noch Hinweis
    gid = g.json()["id"]
    paula.put(f"/api/org-groups/{gid}", {"name": "Sekretariat", "kind": "vertretung",
                                         "max_absent": 2, "member_ids": [anna_id, bert_id]})
    r = bert.post("/api/absences/check", {"type_code": "urlaub", "start_date": "2027-08-09",
                                          "end_date": "2027-08-20"}).json()
    assert [p["level"] for p in r["problems"] if p["code"] == "vertretung"] == ["info"]


def test_blackout_rule_for_one_person(make_user):
    mia, mia_id = make_user("mia")
    otto, _ = make_user("otto")
    paula, _ = make_user("paula", role="partner")
    r = paula.post("/api/check-rules", {"rule_type": "sperrzeit", "user_id": mia_id,
                                        "params": {"von": "2027-12-01", "bis": "2027-12-15",
                                                   "text": "Jahresabschluss"}})
    assert r.status_code == 200, r.text
    body = {"type_code": "urlaub", "start_date": "2027-12-13", "end_date": "2027-12-17"}
    probs = mia.post("/api/absences/check", body).json()["problems"]
    assert "sperrzeit" in codes(probs) and "Jahresabschluss" in probs[0]["text"]
    assert "sperrzeit" not in codes(otto.post("/api/absences/check", body).json()["problems"])


def test_cancel_rules(make_user):
    mia, _ = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    a = req(mia, "2027-05-03", "2027-05-04").json()
    assert mia.post(f"/api/absences/{a['id']}/cancel", {"reason": "doch nicht"}).status_code == 200
    assert mia.post(f"/api/absences/{a['id']}/cancel", {"reason": "nochmal"}).status_code == 409
    # Begonnener genehmigter Urlaub: nur Partner
    past = req(mia, "2026-01-05", "2026-01-06").json()
    paula.post(f"/api/absences/{past['id']}/decision", {"approve": True})
    assert mia.post(f"/api/absences/{past['id']}/cancel", {"reason": "falsch"}).status_code == 403
    assert paula.post(f"/api/absences/{past['id']}/cancel", {"reason": "falsch"}).status_code == 200


def test_employee_cancels_own_approved_vacation(make_user):
    """Genehmigten Urlaub vor Beginn selbst stornieren: ohne neue Genehmigung, Tage zurück,
    Partner informiert, aus dem Kalender verschwunden (Wunsch 23.12.2026)."""
    mia, mia_id = make_user("mia")
    otto, _ = make_user("otto")
    paula, _ = make_user("paula", role="partner")
    before = mia.get("/api/vacation/account?jahr=2027").json()["available"]
    a = req(mia, "2027-05-03", "2027-05-04").json()
    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    assert mia.get("/api/vacation/account?jahr=2027").json()["available"] == before - 2

    def cells(api):
        cal = api.get("/api/vacation/calendar?monat=2027-05").json()
        return next(u for u in cal["users"] if u["id"] == mia_id)["cells"]
    # Die Kennung zum Anklicken bekommt nur die Person selbst
    assert cells(mia)["2027-05-03"]["id"] == a["id"]
    assert "id" not in cells(otto)["2027-05-03"] and "id" not in cells(paula)["2027-05-03"]

    assert otto.post(f"/api/absences/{a['id']}/cancel", {"reason": "fremd"}).status_code == 403
    assert mia.post(f"/api/absences/{a['id']}/cancel", {"reason": "Reise fällt aus"}).status_code == 200
    assert mia.get("/api/vacation/account?jahr=2027").json()["available"] == before
    assert cells(mia) == {} and cells(otto) == {}
    assert any("storniert" in n["title"] and n["body"] == "Reise fällt aus"
               for n in paula.get("/api/notifications").json()["items"])


def test_cancel_reason_only_required_for_others(make_user):
    mia, _ = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    a = req(mia, "2027-05-03", "2027-05-04").json()
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    assert mia.post(f"/api/absences/{a['id']}/cancel", {"reason": None}).status_code == 200
    n = next(n for n in paula.get("/api/notifications").json()["items"] if "storniert" in n["title"])
    assert not n["body"]
    assert any(e["action"] == "storniert" for e in paula.get("/api/audit").json())
    b = req(mia, "2027-06-07", "2027-06-08").json()
    assert mia.post(f"/api/absences/{b['id']}/cancel", {}).status_code == 200      # offener Antrag
    d = req(mia, "2027-06-14", "2027-06-15").json()
    assert paula.post(f"/api/absences/{d['id']}/cancel", {"reason": " "}).status_code == 422
    assert paula.post(f"/api/absences/{d['id']}/cancel", {"reason": "Irrtum"}).status_code == 200


def test_partner_enters_for_employee_directly_approved(make_user):
    mia, mia_id = make_user("mia")
    otto, _ = make_user("otto")
    paula, _ = make_user("paula", role="partner")
    r = paula.post("/api/absences", {"type_code": "sonderurlaub", "start_date": "2027-02-01",
                                     "end_date": "2027-02-01", "user_id": mia_id,
                                     "comment": "Umzug"})
    assert r.status_code == 200 and r.json()["status"] == "genehmigt"
    assert "für Sie eingetragen" in mia.get("/api/notifications").json()["items"][0]["title"]
    assert otto.post("/api/absences", {"type_code": "urlaub", "start_date": "2027-02-01",
                                       "end_date": "2027-02-01", "user_id": mia_id}).status_code == 403
    assert otto.get(f"/api/absences?user_id={mia_id}").status_code == 403


# ------------------------------------------------- Konto, Übertrag, Verfall
def test_carryover_and_expiry(app, make_user):
    mia, mia_id = make_user("mia", tracking_start="2025-01-01")
    paula, _ = make_user("paula", role="partner")
    # 2025: 25 von 30 Tagen genommen
    paula.post("/api/vacation/adjustments", {"user_id": mia_id, "year": 2025,
                                             "kind": "bereits_genommen", "days": 25,
                                             "reason": "vor Einführung"})
    # Februar 2026: 2 Tage aus dem Übertrag
    a = paula.post("/api/absences", {"type_code": "urlaub", "start_date": "2026-02-02",
                                     "end_date": "2026-02-03", "user_id": mia_id}).json()
    assert a["status"] == "genehmigt"
    p = person(app, mia_id)
    # Ohne Hinweis eines Partners verfällt nichts
    assert p.account(2026, today=date(2026, 4, 1))["available"] == 33
    assert p.account(2026, today=date(2026, 3, 1))["carryover_will_expire"] == 0
    # Hinweis (vor dem Stichtag) -> Übertrag verfällt am 31.03.
    from zeiterfassung.expiry import decide
    with app.state.db.tx() as c:
        decide(c, actor_id=mia_id, year=2026, user_id=mia_id, decision="hinweisen",
               today=date(2026, 1, 2))
    p = person(app, mia_id)
    before = p.account(2026, today=date(2026, 3, 1))
    assert before["carried_over"] == 5 and before["carryover_used"] == 2
    assert before["carryover_will_expire"] == 3 and before["available"] == 33
    after = p.account(2026, today=date(2026, 4, 1))
    assert after["carryover_expired"] == 3 and after["available"] == 30

    # Ohne Stichtag verfällt nichts
    with app.state.db.tx() as c:
        c.execute("UPDATE settings SET value = '' WHERE key = 'urlaub_verfall_stichtag'")
    assert person(app, mia_id).account(2026, today=date(2026, 4, 1))["available"] == 33


def test_expiry_notice_overview_and_decisions(app, make_user):
    from zeiterfassung.expiry import expiry_reminder
    mia, mia_id = make_user("mia", tracking_start="2025-01-01")
    otto, otto_id = make_user("otto", tracking_start="2025-01-01")
    paula, _ = make_user("paula", role="partner")
    for uid in (mia_id, otto_id):           # je 30 Tage für 2025, davon 26 genommen -> 4 Rest
        paula.post("/api/vacation/adjustments", {"user_id": uid, "year": 2026,
                                                 "kind": "startbestand", "days": 4,
                                                 "reason": "Rest 2025"})
    assert mia.get("/api/vacation/expiry?jahr=2026").status_code == 403
    # Partner-Meldung einmal im Jahr
    with app.state.db.tx() as c:
        assert expiry_reminder(c, today=date(2026, 1, 1)) is True
        assert expiry_reminder(c, today=date(2026, 1, 5)) is False
    assert any("Resturlaub" in n["title"] for n in paula.get("/api/notifications").json()["items"])

    # Stichtag 2026 ist (heute) vorbei: keine Hinweise mehr möglich
    from zeiterfassung.timeutil import local_today
    y = local_today().year + 1                 # Übertrag ins nächste Jahr anlegen
    for uid in (mia_id, otto_id):
        paula.post("/api/vacation/adjustments", {"user_id": uid, "year": y,
                                                 "kind": "startbestand", "days": 3,
                                                 "reason": "Rest"})
    r = paula.get(f"/api/vacation/expiry?jahr={y}").json()
    assert r["expiry"] == f"{y}-03-31" and not r["deadline_passed"]
    rows = {x["user_id"]: x for x in r["items"]}
    assert rows[mia_id]["open"] >= 3 and rows[mia_id]["decision"] is None
    r = paula.post("/api/vacation/expiry", {"year": y, "items": [
        {"user_id": mia_id, "decision": "hinweisen"}, {"user_id": otto_id, "decision": "nicht_melden"}]})
    assert r.status_code == 200, r.text
    rows = {x["user_id"]: x for x in paula.get(f"/api/vacation/expiry?jahr={y}").json()["items"]}
    assert rows[mia_id]["decision"] == "hinweisen" and rows[mia_id]["notified_at"]
    assert rows[otto_id]["decision"] == "nicht_melden" and rows[otto_id]["notified_at"] is None
    note = mia.get("/api/notifications").json()["items"][0]
    assert "verfällt" in note["title"] and f"31.03.{y}" in note["title"]
    assert not any("verfällt" in n["title"] for n in otto.get("/api/notifications").json()["items"])
    # Hinweis lässt sich nicht zurücknehmen, „nicht melden“ aber in Hinweis ändern
    assert paula.post("/api/vacation/expiry", {"year": y, "items": [
        {"user_id": mia_id, "decision": "nicht_melden"}]}).status_code == 400
    assert paula.post("/api/vacation/expiry", {"year": y, "items": [
        {"user_id": otto_id, "decision": "hinweisen"}]}).status_code == 200
    # nur bei Hinweis verfällt der Übertrag
    acc = person(app, mia_id).account(y, today=date(y, 4, 1))
    assert acc["carryover_expired"] == acc["carried_over"] > 0
    assert any(e["action"] == "verfall_hinweis" for e in paula.get("/api/audit").json())
    # Stichtag vorbei -> 400
    assert paula.post("/api/vacation/expiry", {"year": 2026, "items": [
        {"user_id": mia_id, "decision": "hinweisen"}]}).status_code == 400


def test_sick_during_vacation_not_counted(app, make_user):
    mia, mia_id = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    a = req(mia, "2026-03-02", "2026-03-06").json()
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    req(mia, "2026-03-04", "2026-03-05", type_code="krank")
    acc = person(app, mia_id).account(2026, today=date(2026, 12, 31))
    assert acc["taken"] == 3
    ov = paula.get("/api/vacation/overview?jahr=2026").json()
    row = next(x for x in ov if x["id"] == mia_id)
    assert row["taken"] == 3 and row["other_days"]["krank"] == 2


# ---------------------------------------------------- Wirkung aufs Zeitkonto
def test_absences_fulfil_target_in_time_account(app, make_user):
    from zeiterfassung.calc import Calculator
    mia, mia_id = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    a = req(mia, "2026-03-02", "2026-03-02", end_half=True).json()   # halber Tag Urlaub
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    b = req(mia, "2026-03-03", "2026-03-03", type_code="ueberstundenabbau").json()
    paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    req(mia, "2026-03-04", "2026-03-04", type_code="krank")
    c = Calculator(connect(app.state.db.path), mia_id)
    mon, tue, wed = c.days(date(2026, 3, 2), date(2026, 3, 4))
    assert mon.credited == 240 and mon.diff == -240     # halber Tag Urlaub, nicht gearbeitet
    assert tue.credited == 0 and tue.diff == -480       # Gleittag geht vom Konto ab
    assert wed.credited == 480 and wed.diff == 0        # Krankheit erfüllt das Soll


def test_calendar_visibility(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    otto, _ = make_user("otto")
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Team A", "min_present": 1,
                                   "member_ids": [anna_id, bert_id]})
    req(anna, "2027-03-01", "2027-03-02", type_code="krank")
    req(anna, "2027-03-08", "2027-03-09")                              # beantragt
    cal = bert.get("/api/vacation/calendar?monat=2027-03").json()
    names = [u["display_name"] for u in cal["users"]]
    assert {"Anna", "Bert", "Otto", "Paula"} <= set(names)
    anna_cells = next(u for u in cal["users"] if u["id"] == anna_id)["cells"]
    assert anna_cells["2027-03-01"]["l"] == "abwesend"
    assert "2027-03-08" not in anna_cells                              # offene Anträge nicht
    full = paula.get("/api/vacation/calendar?monat=2027-03").json()
    a = next(u for u in full["users"] if u["id"] == anna_id)
    assert a["cells"]["2027-03-01"]["t"] == "krank" and a["cells"]["2027-03-08"]["s"] == "beantragt"
    # alle sehen alle – auch ohne gemeinsame Gruppe, aber nur „abwesend“ (04.12.2026)
    cal = otto.get("/api/vacation/calendar?monat=2027-03").json()
    anna_cells = next(u for u in cal["users"] if u["id"] == anna_id)["cells"]
    assert anna_cells["2027-03-01"]["t"] == "abwesend" and "2027-03-08" not in anna_cells
    assert cal["full"] is False


def test_overview_shows_pending(make_user):
    mia, mia_id = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    req(mia, "2027-04-05", "2027-04-07")
    row = next(x for x in paula.get("/api/vacation/overview?jahr=2027").json() if x["id"] == mia_id)
    assert row["pending"] == 3 and row["open_requests"] == 1
    assert row["available_after_pending"] == row["available"] - 3


def test_vacation_pdfs_follow_screen_permissions(make_user):
    anna, anna_id = make_user("anna")
    bert, bert_id = make_user("bert")
    otto, _ = make_user("otto")
    paula, _ = make_user("paula", role="partner")
    paula.post("/api/org-groups", {"name": "Team A", "max_absent": 1,
                                   "member_ids": [anna_id, bert_id]})
    req(anna, "2027-03-01", "2027-03-02", type_code="krank")
    req(anna, "2027-03-08", "2027-03-09")                              # beantragt

    # Kalender: Partner sieht Art und Anträge, alle anderen nur „abwesend“
    full = paula.get("/api/vacation/calendar.pdf?monat=2027-03")
    assert full.status_code == 200 and full.content.startswith(b"%PDF-1.4")
    assert full.headers["content-disposition"].endswith('filename="Abwesenheitskalender_2027-03.pdf"')
    assert b"(K) Tj" in full.content and b"(Anna) Tj" in full.content
    assert b"(U) Tj" in full.content and b"(Krankheit) Tj" in full.content
    col = bert.get("/api/vacation/calendar.pdf?monat=2027-03").content
    assert b"(A) Tj" in col and b"(K) Tj" not in col and b"(Krankheit) Tj" not in col
    assert b"(Bert) Tj" in col and b"(Paula) Tj" in col
    own = otto.get("/api/vacation/calendar.pdf?monat=2027-03").content
    assert b"(Anna) Tj" in own and b"(A) Tj" in own and b"(K) Tj" not in own

    # Jahresübersicht: nur Partner/Verwaltung
    r = paula.get("/api/vacation/overview.pdf?jahr=2027")
    assert r.status_code == 200 and r.content.startswith(b"%PDF-1.4")
    assert b"(Urlaubs\xfcbersicht 2027) Tj" in r.content and b"(Anna) Tj" in r.content
    assert anna.get("/api/vacation/overview.pdf?jahr=2027").status_code == 403


def test_vacation_pdfs_break_onto_more_pages(app, make_user):
    from zeiterfassung.pdf_vacation import vacation_calendar_pdf, vacation_overview_pdf
    paula, _ = make_user("paula", role="partner")
    cal = paula.get("/api/vacation/calendar?monat=2027-01").json()
    rows = paula.get("/api/vacation/overview?jahr=2027").json()
    for g in cal["groups"]:
        g["user_ids"] = g["user_ids"] * 40
    rows = rows * 60
    assert vacation_calendar_pdf(cal, "K", {}).count(b"/Type /Page ") >= 2
    assert vacation_overview_pdf(rows, 2027, "K", {}).count(b"/Type /Page ") >= 2


def test_vacation_before_first_schedule_counts_with_first_schedule(app, make_user):
    # Modell erst ab Do 03.12., Urlaub Di 01.12.–Fr 04.12. -> 4 Tage, nicht 2
    _, uid = make_user("spaet", schedule={"valid_from": "2026-12-03", "weekly_minutes": 2400},
                       tracking_start="2026-12-03")
    row = {"start_date": "2026-12-01", "end_date": "2026-12-04", "start_half": 0, "end_half": 0}
    assert sum(person(app, uid).days_of(row).values()) == 4


def test_request_print_and_pdf(make_user):
    """Antrag zum Ausdrucken: Druckansicht (JSON) und PDF mit Urlaubskonto und Entscheidung."""
    anna, anna_id = make_user("anna")
    paula, _ = make_user("paula", role="partner")
    a = req(anna, "2027-05-03", "2027-05-05", comment="Familienfeier").json()
    d = anna.get(f"/api/absences/{a['id']}/antrag").json()
    assert d["status"] == "beantragt" and d["days"] == 3
    acc = d["accounts"][0]
    assert acc["year"] == 2027 and acc["days"] == 3 and acc["before"] - acc["after"] == 3
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True, "note": "Viel Spaß"})
    d2 = anna.get(f"/api/absences/{a['id']}/antrag").json()
    assert d2["accounts"][0]["after"] == acc["after"] and d2["decided_by_name"] == "Paula"
    r = anna.get(f"/api/absences/{a['id']}/antrag.pdf")
    assert r.status_code == 200 and r.content.startswith(b"%PDF-1.4")
    assert r.headers["content-disposition"].endswith('filename="Antrag_Anna_2027-05-03.pdf"')
    for s in (b"(Urlaubsantrag) Tj", b"(Familienfeier) Tj", b"(Viel Spa\xdf) Tj",
              b"(Datum, Unterschrift Partner/in) Tj"):
        assert s in r.content, s
    assert paula.get("/api/absences/99999/antrag").status_code == 404


def test_overtime_reduction_costs_hours_not_vacation(app, make_user):
    """Überstundenabbau zieht keinen Urlaubstag ab, sondern die Sollzeit vom Überstundenkonto.
    Ohne feste Tage kostet jeder Werktag 1/5 des Wochensolls – eine ganze Woche also genau das
    Wochensoll, mit Feiertag entsprechend weniger (wie beim Wochensoll)."""
    from zeiterfassung.calc import Calculator
    eight = {"valid_from": "2020-01-01", "weekly_minutes": 480, "vacation_days_per_year": 30}
    mia, mia_id = make_user("mia", schedule=eight)
    paula, _ = make_user("paula", role="partner")
    body = {"type_code": "ueberstundenabbau", "start_date": "2026-03-02", "end_date": "2026-03-08"}
    r = mia.post("/api/absences/check", body).json()
    assert r["minutes"] == 480 and r["after"] == {}
    a = mia.post("/api/absences", body).json()
    assert a["overtime_minutes"] == 480
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    # Pfingstmontag 25.05.2026: nur 4 Tage à 1:36 Std.
    b = req(mia, "2026-05-25", "2026-05-29", type_code="ueberstundenabbau").json()
    assert b["overtime_minutes"] == 384
    paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    c = Calculator(connect(app.state.db.path), mia_id)
    assert sum(d.diff for d in c.days(date(2026, 3, 2), date(2026, 3, 8))) == -480
    assert sum(d.diff for d in c.days(date(2026, 5, 25), date(2026, 5, 31))) == -384
    acc = person(app, mia_id).account(2026, today=date(2026, 12, 31))
    assert acc["taken"] == 0 and acc["available"] == 30
    assert paula.get(f"/api/absences/{a['id']}/antrag.pdf").status_code == 200
    # Urlaub hat keine Überstunden-Angabe
    u = req(mia, "2026-06-01", "2026-06-01").json()
    assert u["overtime_minutes"] is None


def test_overtime_reduction_lowers_target_once(app, make_user, monkeypatch):
    """Überstundenabbau mindert das Soll wie Urlaub und geht genau einmal vom Konto ab."""
    from zeiterfassung.calc import Calculator
    mia, mia_id = make_user("mia", tracking_start="2026-03-02")
    paula, _ = make_user("paula", role="partner")
    c = connect(app.state.db.path)
    for d in (2, 3, 4, 5):
        c.execute("INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, "
                  "updated_at) VALUES (?, ?, ?, 'web', 'x', 'x')",
                  (mia_id, f"2026-03-0{d}T07:00:00+00:00", f"2026-03-0{d}T15:00:00+00:00"))
    c.commit()
    a = req(mia, "2026-03-06", "2026-03-06", type_code="ueberstundenabbau").json()
    k = lambda: Calculator(c, mia_id).weeks(date(2026, 3, 2), date(2026, 3, 2), with_balance=True)[0]
    before = k()                                    # nur beantragt: Soll unverändert
    assert (before["target"], before["diff"], before["reduced"]) == (2400, -480, 0)
    paula.post(f"/api/absences/{a['id']}/decision", {"approve": True})
    w = k()
    assert (w["target"], w["worked"], w["diff"]) == (1920, 1920, 0)
    assert w["reduced"] == w["account_reduced"] == 480
    assert w["account_diff"] == -480 and w["balance_after"] == -480
    # stundenweise: nur der Anteil
    b = mia.post("/api/absences", {"type_code": "ueberstundenabbau", "start_date": "2026-03-12",
                                   "end_date": "2026-03-12", "start_time": "10:00",
                                   "end_time": "12:00"}).json()
    paula.post(f"/api/absences/{b['id']}/decision", {"approve": True})
    w2 = Calculator(c, mia_id).weeks(date(2026, 3, 9), date(2026, 3, 9))[0]
    assert (w2["target"], w2["reduced"]) == (2280, 120)
    u = req(mia, "2026-03-13", "2026-03-13").json()
    paula.post(f"/api/absences/{u['id']}/decision", {"approve": True})
    rep = mia.get("/api/report/month?monat=2026-03").json()["totals"]
    assert (rep["reduced_full_month"], rep["credited_full_month"]) == (600, 480)
    assert rep["target_full_month"] == 22 * 480 - 600 - 480
    pdf = mia.get("/api/report/month.pdf?monat=2026-03")
    assert "Überstundenabbau: -8:00".encode("cp1252") in pdf.content
    # Partnerübersicht: kein Minus im Monat durch den Abbau, Konto sinkt
    import zeiterfassung.api.partner as pm
    import zeiterfassung.calc as cm
    for m in (pm, cm):
        monkeypatch.setattr(m, "local_today", lambda: date(2026, 3, 9))
    row = next(r for r in paula.get("/api/partner/overview").json() if r["id"] == mia_id)
    assert row["month_diff"] == 0 and row["balance"] == -480
