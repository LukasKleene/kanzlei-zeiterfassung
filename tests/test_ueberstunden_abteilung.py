"""Übersicht › Überstunden je Abteilung: Summe je Gruppe und gesamt."""
from zeiterfassung.timeutil import local_today


def saldo(admin_api, uid, minutes):
    today = local_today().isoformat()
    r = admin_api.put(f"/api/admin/users/{uid}/startsaldo", {"stichtag": today, "minutes": minutes})
    assert r.status_code == 200, r.text


def test_sums_per_group_and_total(admin_api, make_user):
    mia, mia_id = make_user("mia")
    _, tom_id = make_user("tom")
    _, ida_id = make_user("ida")
    paula, paula_id = make_user("paula", role="partner")
    _, ohne_id = make_user("olaf", schedule=None)
    for uid, m in ((mia_id, 600), (tom_id, -120), (ida_id, 60), (paula_id, 30), (ohne_id, 999)):
        saldo(admin_api, uid, m)
    # Mia ist in zwei Gruppen
    for name, ids in (("Empfang", [mia_id, tom_id]), ("Sekretariat", [mia_id])):
        assert paula.post("/api/org-groups", {"name": name, "member_ids": ids}).status_code == 200

    assert mia.get("/api/partner/ueberstunden").status_code == 403
    assert admin_api.get("/api/partner/ueberstunden").status_code == 200      # Verwaltung
    d = paula.get("/api/partner/ueberstunden").json()
    assert [(g["name"], g["persons"], g["balance"]) for g in d["groups"]] == [
        ("Sekretariat", 1, 600), ("Empfang", 2, 480), ("Ohne Gruppe", 1, 60), ("Partner", 1, 30)]
    empfang = d["groups"][1]
    assert (empfang["plus"], empfang["minus"], empfang["average"]) == (600, -120, 240)
    assert [m["display_name"] for m in empfang["members"]] == ["Mia", "Tom"]
    # Mia zählt gesamt nur einmal, Olaf ohne Sollzeit gar nicht
    assert d["total"]["persons"] == 4 and d["total"]["balance"] == 570
    assert (d["total"]["plus"], d["total"]["minus"]) == (690, -120)
    assert "Olaf" in d["without_schedule"]
    # gleiche Werte wie im Reiter „Personen“
    ov = {u["id"]: u["balance"] for u in paula.get("/api/partner/overview").json()}
    assert all(ov[m["id"]] == m["balance"] for g in d["groups"] for m in g["members"])
