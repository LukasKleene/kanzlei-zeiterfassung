"""Eigene Sollzeit ansehen (Wunsch Alexander 30.12.2026)."""

from datetime import timedelta

from zeiterfassung.timeutil import local_today

from conftest import Api
from test_ausbildung import azubis  # noqa: F401  (Fixture)

URL = "/api/sollzeit"


def test_current_past_and_future_without_note(admin_api, make_user):
    mia, uid = make_user("mia")
    today = local_today()
    fut = (today + timedelta(days=40)).isoformat()
    url = f"/api/admin/users/{uid}/schedules"
    fixed = {"thu": {"von": "08:00", "bis": "16:00", "pause": 30}}
    assert admin_api.post(url, {"valid_from": "2025-01-01", "mon": 450, "tue": 450, "wed": 450, "fixed_times": fixed,
                                "vacation_days_per_year": 24, "note": "intern"}).status_code == 200
    assert admin_api.post(url, {"valid_from": fut, "weekly_minutes": 1080,
                                "workdays": ["mon", "tue", "thu"]}).status_code == 200
    r = mia.get(URL)
    assert r.status_code == 200 and "intern" not in r.text and "note" not in r.text
    d = r.json()
    assert d["current"]["weekly_minutes"] == 1800 and d["current"]["fixed_times"] == fixed
    assert d["current"]["days"]["thu"] == 450 and d["current"]["per_day"]
    assert d["vacation_days_per_year"] == 24 and d["plan"] is None
    assert [(m["valid_from"], m["weekly_minutes"], m["per_day"]) for m in d["past"]] == [("2020-01-01", 2400, False)]
    assert [(m["valid_from"], m["workdays"], m["per_day"]) for m in d["future"]] == [(fut, ["mon", "tue", "thu"], False)]


def test_only_own_and_read_only(app, make_user):
    mia, _ = make_user("mia")
    _, other = make_user("ben", schedule={"valid_from": "2020-01-01", "weekly_minutes": 600})
    assert mia.get(f"{URL}?user_id={other}").json()["current"]["weekly_minutes"] == 2400
    assert mia.put(URL, {"weekly_minutes": 60}).status_code == 405
    assert Api(app).get(URL).status_code == 401


def test_without_model(make_user):
    otto, _ = make_user("otto", schedule=None)
    d = otto.get(URL).json()
    assert d["current"] is None and d["plan"] is None and d["past"] == d["future"] == []


def test_trainee_sees_plan_instead_of_model(azubis):  # noqa: F811
    d = azubis["anna"].get(URL).json()
    assert d["current"] is None and d["plan"]["weekly_minutes"] == 2400
    assert d["plan"]["valid_from"] == "2026-01-05" and d["plan"]["days"]["tue"]["kind"] == "schule"
    assert d["vacation_days_per_year"] == 30
    assert [m["valid_from"] for m in d["past"]] == ["2020-01-01"]      # galt vor dem Plan
