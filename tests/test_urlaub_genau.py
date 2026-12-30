"""Urlaubsanspruch ohne Rundung (0.2.79)."""

import pytest
from conftest import FULLTIME

from zeiterfassung.db import connect, migrate
from zeiterfassung.vacation import Person, fmt_days


def _acc(api, uid, year=2026):
    return api.get(f"/api/vacation/account?jahr={year}&user_id={uid}").json()


def _start(api, **row):
    r = api.put("/api/vacation/start", {"year": 2026, "rows": [row], "book_deviation": True})
    assert r.status_code == 200, r.text


def test_decimal_days_per_year(admin_api, make_user):
    _, uid = make_user("mia", schedule=dict(FULLTIME, vacation_days_per_year=20.8))
    acc = _acc(admin_api, uid)
    assert acc["entitlement"] == acc["available"] == 20.8          # früher 21


def test_pro_rata_and_carry_over(app, admin_api, make_user):
    _, uid = make_user("mia", schedule=dict(FULLTIME, vacation_days_per_year=28))
    with app.state.db.tx() as c:
        c.execute("UPDATE users SET entry_date = '2026-06-01' WHERE id = ?", (uid,))
    acc = _acc(admin_api, uid)
    assert acc["entitlement"] == pytest.approx(28 * 7 / 12, abs=1e-5)
    assert fmt_days(acc["entitlement"]) == "16,33"                 # früher 16,5
    assert fmt_days(_acc(admin_api, uid, 2027)["carried_over"]) == "16,33"


def test_fmt_days_no_negative_zero():
    assert fmt_days(-1e-9) == "0" and fmt_days(-0.5) == "-0,5" and fmt_days(20.8) == "20,8"


def test_adjustment_two_decimals(admin_api, make_user):
    _, uid = make_user("mia")
    body = {"user_id": uid, "year": 2026, "kind": "korrektur", "reason": "Test"}
    assert admin_api.post("/api/vacation/adjustments", {**body, "days": 2.33}).status_code == 200
    assert _acc(admin_api, uid)["entitlement"] == 32.33
    assert admin_api.post("/api/vacation/adjustments", {**body, "days": 2.333}).status_code == 400


def test_start_model_later_is_exact(admin_api, make_user):
    _, uid = make_user("mia", schedule=dict(FULLTIME, valid_from="2026-12-01"),
                       tracking_start="2026-12-01")
    _start(admin_api, user_id=uid, days_per_year=28, taken=20.25, open_days=7.75)
    acc = _acc(admin_api, uid)
    assert acc["entitlement"] == 28 and acc["available"] == 7.75
    assert len([a for a in acc["adjustment_list"] if a["kind"] == "korrektur"]) == 1


def test_start_week_does_not_add_a_month(app, make_user):
    """Modell ab Di 01.12.: Mo 30.11. liegt in der Startwoche, der November zählt trotzdem nicht."""
    _, uid = make_user("mia", schedule=dict(FULLTIME, valid_from="2026-12-01"))
    with app.state.db.conn() as c:
        assert Person(c, uid).entitlement(2026)[0] == 2.5


# 25,5: vor dem 11.12.2026 gebucht (nur Dezember, 2,5); 23: danach (mit November, 5)
@pytest.mark.parametrize("anspruch", [25.5, 23.0])
@pytest.mark.parametrize("abgleich, total", [(None, 28), (-2.0, 26)])
def test_update_converts_old_corrections(app, admin_api, make_user, anspruch, abgleich, total):
    """Alte Buchungen gegen den aufgerundeten Anspruch (2,5 statt 2,33) → Jahressumme stimmt."""
    _, uid = make_user("mia", tracking_start="2026-12-01",
                       schedule=dict(FULLTIME, valid_from="2026-12-01", vacation_days_per_year=28))
    path = app.state.db.path
    c = connect(path)
    ins = ("INSERT INTO vacation_adjustments (user_id, year, kind, days, reason, created_at, "
           "created_by, origin) VALUES (?, 2026, 'korrektur', ?, 'alt', '2026-12-03', 1, ?)")
    c.execute(ins, (uid, anspruch, "uebernahme_anspruch"))
    if abgleich:
        c.execute(ins, (uid, abgleich, "uebernahme_abgleich"))
    c.execute("DELETE FROM settings WHERE key = 'urlaub_ohne_rundung'")
    migrate(path)
    migrate(path)                                                  # nur einmal
    assert Person(c, uid).account(2026)["entitlement"] == pytest.approx(total, abs=1e-5)
    n = c.execute("SELECT COUNT(*) FROM audit_log WHERE reason LIKE 'Programm-Update: Urlaub%'")
    assert n.fetchone()[0] == 1
    c.close()


def test_update_keeps_reconciled_balance(app, make_user):
    """Nur Abgleich mit der bisherigen Liste, anteiliger Anspruch: Stand bleibt wie abgeglichen."""
    _, uid = make_user("mia", schedule=dict(FULLTIME, vacation_days_per_year=28))
    path = app.state.db.path
    c = connect(path)
    c.execute("UPDATE users SET entry_date = '2026-06-01' WHERE id = ?", (uid,))
    c.execute("INSERT INTO vacation_adjustments (user_id, year, kind, days, reason, created_at, "
              "created_by, origin) VALUES (?, 2026, 'korrektur', -1.5, 'alt', '2026-12-03', 1, "
              "'uebernahme_abgleich')", (uid,))                    # 16,5 − 1,5 = 15
    c.execute("DELETE FROM settings WHERE key = 'urlaub_ohne_rundung'")
    migrate(path)
    assert Person(c, uid).account(2026)["entitlement"] == pytest.approx(15, abs=1e-5)
    c.close()
