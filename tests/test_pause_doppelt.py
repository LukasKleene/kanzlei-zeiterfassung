"""Schon erfasste Pausen eines Tages (Grundlage der Rückfrage bei doppelten Pausen)."""

from datetime import datetime, timedelta

import pytest

from zeiterfassung.timeutil import local_today, parse_local, to_db


@pytest.fixture
def day():
    return (local_today() - timedelta(days=1)).isoformat()


def _entry(app, uid, day, start, end):
    now = to_db(datetime.now().astimezone())
    with app.state.db.tx() as c:
        return c.execute(
            "INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, updated_at) "
            "VALUES (?, ?, ?, 'web', ?, ?)",
            (uid, to_db(parse_local(f"{day}T{start}")), to_db(parse_local(f"{day}T{end}")),
             now, now)).lastrowid


def test_stamped_pause_is_reported(app, make_user, day):
    mia, mia_id = make_user()
    _entry(app, mia_id, day, "08:00", "12:30")
    _entry(app, mia_id, day, "13:00", "17:00")
    r = mia.get(f"/api/days/{day}/pausen").json()
    assert r["pauses"] == [{"von": "12:30", "bis": "13:00", "minuten": 30}]
    assert r["break_duration"] == 0


def test_no_pause_yet(app, make_user, day):
    mia, mia_id = make_user()
    _entry(app, mia_id, day, "08:00", "12:30")
    assert mia.get(f"/api/days/{day}/pausen").json()["pauses"] == []


def test_gap_created_by_new_entry_counts(app, make_user, day):
    mia, mia_id = make_user()
    _entry(app, mia_id, day, "08:00", "12:00")
    url = f"/api/days/{day}/pausen"
    assert mia.get(f"{url}?von=12:45&bis=17:00").json()["pauses"] == [
        {"von": "12:00", "bis": "12:45", "minuten": 45}]
    assert mia.get(f"{url}?von=12:00&bis=17:00").json()["pauses"] == []


def test_edited_entry_replaces_old_times(app, make_user, day):
    mia, mia_id = make_user()
    _entry(app, mia_id, day, "08:00", "12:00")
    second = _entry(app, mia_id, day, "12:30", "17:00")
    r = mia.get(f"/api/days/{day}/pausen?von=12:00&bis=17:00&ohne={second}").json()
    assert r["pauses"] == []


def test_manual_duration_is_reported(app, make_user, admin_api, day):
    mia, mia_id = make_user()
    _entry(app, mia_id, day, "08:00", "17:00")
    assert admin_api.put(f"/api/days/{day}/pause",
                         {"minutes": 30, "user_id": mia_id}).status_code == 200
    assert mia.get(f"/api/days/{day}/pausen").json()["break_duration"] == 30


def test_other_persons_are_private(make_user, day):
    mia, _ = make_user()
    _, tom_id = make_user("tom")
    assert mia.get(f"/api/days/{day}/pausen?user_id={tom_id}").status_code == 403
