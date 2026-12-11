"""Pausen-Nachfrage beim Feierabend und beim vergessenen Ausstempeln."""

from datetime import datetime, timedelta

import pytest

from zeiterfassung.timeutil import local_today, parse_local, to_db


def _entry(app, uid, start: str, end: str | None):
    now = to_db(datetime.now().astimezone())
    with app.state.db.tx() as c:
        c.execute("INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, "
                  "updated_at) VALUES (?, ?, ?, 'web', ?, ?)",
                  (uid, to_db(parse_local(start)), to_db(parse_local(end)) if end else None,
                   now, now))


def _hm(dt: datetime) -> str:
    return dt.strftime("%H:%M")


@pytest.fixture
def morning():
    now = datetime.now().astimezone()
    if now.hour < 4:
        pytest.skip("braucht ein paar Stunden des heutigen Tages")
    return now


def test_feierabend_without_break_asks_and_stores_pause(app, make_user, morning):
    mia, mia_id = make_user()
    today = local_today().isoformat()
    _entry(app, mia_id, f"{today}T{_hm(morning - timedelta(hours=3))}", None)
    st = mia.get("/api/clock/status").json()
    assert st["running"] and st["pause_fehlt"] is True
    # Pause länger als die Arbeitszeit geht nicht – und nichts wird gebucht
    assert mia.post("/api/clock/stop", {"feierabend": True, "pause": 600}).status_code == 400
    assert mia.get("/api/clock/status").json()["running"] is True
    r = mia.post("/api/clock/stop", {"feierabend": True, "pause": 30})
    assert r.status_code == 200, r.text
    st = r.json()
    assert st["running"] is False and st["today"]["break_duration"] == 30
    assert st["pause_fehlt"] is False
    paula, _ = make_user("paula", role="partner")
    log = paula.get(f"/api/audit?user_id={mia_id}").json()
    assert any(e["reason"] == "Pause beim Feierabend angegeben" for e in log)


def test_feierabend_without_answer_means_no_break(app, make_user, morning):
    mia, mia_id = make_user()
    today = local_today().isoformat()
    _entry(app, mia_id, f"{today}T{_hm(morning - timedelta(hours=2))}", None)
    st = mia.post("/api/clock/stop", {"feierabend": True}).json()
    assert st["running"] is False and st["today"]["break_duration"] == 0


def test_no_question_when_break_already_stamped(app, make_user, morning):
    mia, mia_id = make_user()
    today = local_today().isoformat()
    _entry(app, mia_id, f"{today}T{_hm(morning - timedelta(hours=3))}",
           f"{today}T{_hm(morning - timedelta(hours=2))}")
    _entry(app, mia_id, f"{today}T{_hm(morning - timedelta(minutes=90))}", None)
    assert mia.get("/api/clock/status").json()["pause_fehlt"] is False


def test_stamped_pause_and_continue_counts_automatically(app, make_user, morning):
    mia, mia_id = make_user()
    today = local_today().isoformat()
    a, b = morning - timedelta(hours=3), morning - timedelta(hours=2)
    _entry(app, mia_id, f"{today}T{_hm(a)}", f"{today}T{_hm(b)}")
    # kurze Pause (5 Min.) zählt auch – keine Nachfrage beim Feierabend
    _entry(app, mia_id, f"{today}T{_hm(b + timedelta(minutes=5))}", None)
    st = mia.get("/api/clock/status").json()
    assert st["pause_fehlt"] is False
    assert st["today"]["pauses"] == [{"von": f"{today}T{_hm(b)}",
                                      "bis": f"{today}T{_hm(b + timedelta(minutes=5))}",
                                      "minuten": 5}]
    assert st["today"]["breaks"] == 5


def test_pause_then_continue_via_clock(app, make_user, morning):
    mia, mia_id = make_user()
    today = local_today().isoformat()
    _entry(app, mia_id, f"{today}T{_hm(morning - timedelta(hours=2))}",
           f"{today}T{_hm(morning - timedelta(minutes=30))}")
    st = mia.post("/api/clock/start", {"source": "web"}).json()
    p = st["today"]["pauses"]
    assert len(p) == 1 and p[0]["bis"] == st["running_since"] and p[0]["minuten"] >= 29


def test_pause_button_ignores_pause_value(app, make_user, morning):
    mia, mia_id = make_user()
    today = local_today().isoformat()
    _entry(app, mia_id, f"{today}T{_hm(morning - timedelta(hours=2))}", None)
    st = mia.post("/api/clock/stop", {"feierabend": False, "pause": 30}).json()
    assert st["today"]["break_duration"] == 0


def test_nothing_worked_no_question(app, make_user):
    mia, _ = make_user()
    assert mia.get("/api/clock/status").json()["pause_fehlt"] is False


def test_forgotten_reports_existing_break(app, make_user):
    mia, mia_id = make_user()
    day = local_today() - timedelta(days=1)
    _entry(app, mia_id, f"{day}T08:00", f"{day}T12:00")
    _entry(app, mia_id, f"{day}T12:30", None)
    v = mia.get("/api/clock/status").json()["vergessen"]
    assert v["pause_bisher"] == 30


def test_forgotten_without_break(app, make_user):
    mia, mia_id = make_user()
    day = local_today() - timedelta(days=1)
    _entry(app, mia_id, f"{day}T08:00", None)
    v = mia.get("/api/clock/status").json()["vergessen"]
    assert v["pause_bisher"] == 0
    # leer gelassen = keine Pause
    r = mia.post("/api/clock/vergessen", {"entry_id": v["entry_id"], "ende": "12:00"})
    assert r.status_code == 200, r.text
