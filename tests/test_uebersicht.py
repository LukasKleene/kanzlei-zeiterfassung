"""Übersicht: Gruppen, Monatsstunden, Über-/Unterstunden und aktuelles Konto."""
from datetime import date

import pytest

from zeiterfassung import calc
from zeiterfassung.api import partner

TODAY = date(2026, 6, 17)       # Mittwoch; der 1. Juni ist ein Montag, Fronleichnam am 4. Juni


@pytest.fixture
def fixed_today(monkeypatch):
    monkeypatch.setattr(partner, "local_today", lambda: TODAY)
    monkeypatch.setattr(calc, "local_today", lambda: TODAY)


def add(c, uid, day, start="06:00", end="14:00"):
    c.execute("INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, updated_at) "
              "VALUES (?, ?, ?, 'web', ?, ?)", (uid, *[f"{day}T{t}:00+00:00" for t in (start, end)] * 2))


def test_overview_names_groups(admin_api, make_user):
    mia, mia_id = make_user("mia")
    _, ida_id = make_user("ida")
    for name in ("Sekretariat", "Empfang"):
        assert admin_api.post("/api/org-groups", {"name": name, "member_ids": [mia_id]}).status_code == 200
    assert mia.get("/api/partner/overview").status_code == 403
    ov = {u["id"]: u["groups"] for u in admin_api.get("/api/partner/overview").json()}
    assert ov[mia_id] == ["Empfang", "Sekretariat"]
    assert ov[ida_id] == []


def test_month_values_count_until_yesterday(app, admin_api, make_user, fixed_today):
    _, uid = make_user("mia", tracking_start="2026-05-25")
    with app.state.db.tx() as c:
        c.execute("UPDATE settings SET value = '0' WHERE key = 'pausen_automatisch_abziehen'")
        c.execute("UPDATE users SET tracking_auto = 0 WHERE id = ?", (uid,))
        for day in (26, 27, 28):                                   # Pfingstmontag frei
            add(c, uid, f"2026-05-{day}")                          # Freitag, 29. Mai, fehlt: −8 h
        for day in (1, 2, 3, 5, 8, 9, 10, 11, 12, 15):
            add(c, uid, f"2026-06-{day:02d}")
        add(c, uid, "2026-06-16", end="16:00")                     # gestern: +2 h
        add(c, uid, "2026-06-17", end="09:00")                     # heute bisher 3 h
    u = next(u for u in admin_api.get("/api/partner/overview").json() if u["id"] == uid)
    assert u["month_worked"] == 11 * 480 + 120 + 180               # heute zählt bei den Stunden mit
    assert u["month_diff"] == 120                                  # nur Juni, ohne den laufenden Tag
    assert u["balance"] == 120 - 480                               # Konto über alle Monate
