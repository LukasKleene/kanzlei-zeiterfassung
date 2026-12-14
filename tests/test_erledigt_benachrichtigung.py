"""Erledigte Anträge verschwinden aus den Benachrichtigungen – bei allen Empfängern, egal wer
entschieden hat. Das Ergebnis an die antragstellende Person bleibt."""

from datetime import timedelta

from test_merge_korrektur import earliest_date
from test_vacation import req
from test_vertretung import kinds, setup


def test_decision_by_one_partner_clears_all_partners(make_user):
    mia, _ = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    peter, _ = make_user("peter", role="partner")
    a = req(mia, "2027-06-07", "2027-06-11").json()
    b = req(mia, "2027-07-05", "2027-07-05").json()
    assert kinds(paula).count("antrag_neu") == 2 and kinds(peter).count("antrag_neu") == 2

    assert paula.post(f"/api/absences/{a['id']}/decision", {"approve": True}).status_code == 200
    # nur der entschiedene Antrag verschwindet – bei Paula und Peter
    assert kinds(paula).count("antrag_neu") == 1 and kinds(peter).count("antrag_neu") == 1
    assert "antrag_genehmigt" in kinds(mia)

    # zurückgezogen zählt auch als erledigt
    assert mia.post(f"/api/absences/{b['id']}/cancel", {"reason": "doch nicht"}).status_code == 200
    assert "antrag_neu" not in kinds(paula) and "antrag_neu" not in kinds(peter)
    assert peter.get("/api/notifications").json()["unread"] == 1      # nur „storniert“


def test_open_substitute_request_disappears_for_everyone_asked(make_user):
    p = setup(make_user)
    anna, otto, dina = p["anna"], p["otto"], p["carl"]
    body = {"type_code": "urlaub", "start_date": "2027-03-08", "end_date": "2027-03-08"}
    a = anna.post("/api/absences", body | {"substitute_team": True}).json()
    assert a["waiting_substitute"]
    assert "vertretung_anfrage" in kinds(otto) and "vertretung_anfrage" in kinds(dina)

    assert dina.post(f"/api/absences/{a['id']}/substitution", {"accept": True}).status_code == 200
    # Carl hat übernommen: die Anfrage ist bei allen weg, Otto erfährt, wer es macht
    assert "vertretung_anfrage" not in kinds(otto) and "vertretung_anfrage" not in kinds(dina)
    assert "vertretung_vergeben" in kinds(otto)


def test_correction_request_cleared_for_all_partners(make_user):
    mia, _ = make_user("mia")
    paula, _ = make_user("paula", role="partner")
    peter, _ = make_user("peter", role="partner")
    old = (earliest_date(3) - timedelta(days=1)).isoformat()

    def antrag(h):
        r = mia.post("/api/korrekturantraege", {"kind": "nachtragen", "start": f"{old}T{h}:00",
                                                "end": f"{old}T{h}:30", "reason": "Termin"})
        assert r.status_code == 200, r.text
        return r.json()["id"]

    k1, k2 = antrag("08"), antrag("14")
    assert kinds(peter).count("korrektur_neu") == 2
    assert peter.post(f"/api/korrekturantraege/{k1}/entscheidung",
                      {"approve": False, "note": "bitte genauer"}).status_code == 200
    assert kinds(paula).count("korrektur_neu") == 1 and kinds(peter).count("korrektur_neu") == 1
    assert "korrektur_abgelehnt" in kinds(mia)
    assert mia.post(f"/api/korrekturantraege/{k2}/zurueckziehen").status_code == 200
    assert "korrektur_neu" not in kinds(paula) + kinds(peter)


def test_migration_removes_stale_requests(tmp_path):
    from zeiterfassung.db import MIGRATIONS, connect, migrate
    path = tmp_path / "alt.db"
    conn = connect(path)
    for i, sql in enumerate(MIGRATIONS[:12], start=1):   # vor Migration 13 (Aufräumen)
        conn.executescript(sql)
        conn.execute(f"PRAGMA user_version = {i}")
    conn.execute("INSERT INTO users (id, username, display_name, password_hash, role, created_at, "
                 "tracking_start) VALUES (1, 'p', 'P', 'x', 'partner', '2026-01-01', '2026-01-01')")
    conn.execute("INSERT INTO notifications (user_id, created_at, kind, title) "
                 "VALUES (1, '2026-12-01T00:00:00Z', 'antrag_neu', 'alt')")
    conn.execute("INSERT INTO notifications (user_id, created_at, kind, title) "
                 "VALUES (1, '2026-12-01T00:00:00Z', 'antrag_genehmigt', 'bleibt')")
    conn.close()
    migrate(path)
    conn = connect(path)
    assert [r[0] for r in conn.execute("SELECT kind FROM notifications")] == ["antrag_genehmigt"]


def test_migration_matches_old_requests_by_name(tmp_path):
    """Altbestand ohne ref: erledigt ist, wessen Name im Titel steht und nichts mehr offen hat –
    auch wenn andere Anträge noch offen sind."""
    from zeiterfassung.db import MIGRATIONS, connect, migrate
    path = tmp_path / "alt.db"
    conn = connect(path)
    for i, sql in enumerate(MIGRATIONS[:11], start=1):   # vor Migration 12 (ref)
        conn.executescript(sql)
        conn.execute(f"PRAGMA user_version = {i}")
    for uid, name, role in ((1, "Paula", "partner"), (2, "Mia", "employee"), (3, "Otto", "employee")):
        conn.execute("INSERT INTO users (id, username, display_name, password_hash, role, "
                     "created_at, tracking_start) VALUES (?, ?, ?, 'x', ?, '2026-01-01', "
                     "'2026-01-01')", (uid, name.lower(), name, role))
    conn.execute("INSERT INTO absences (user_id, type_code, start_date, end_date, status, "
                 "created_at, created_by) VALUES (3, 'urlaub', '2027-01-04', '2027-01-04', "
                 "'beantragt', '2026-12-01', 3)")
    for title in ("Neuer Antrag: Mia – Urlaub 01.12.", "Neuer Antrag: Otto – Urlaub 04.01.",
                  "Korrekturantrag: Mia – 01.12."):
        kind = "korrektur_neu" if title.startswith("Korr") else "antrag_neu"
        conn.execute("INSERT INTO notifications (user_id, created_at, kind, title) "
                     "VALUES (1, '2026-12-01T00:00:00Z', ?, ?)", (kind, title))
    conn.close()
    migrate(path)
    conn = connect(path)
    assert [r[0] for r in conn.execute("SELECT title FROM notifications")] == [
        "Neuer Antrag: Otto – Urlaub 04.01."]
