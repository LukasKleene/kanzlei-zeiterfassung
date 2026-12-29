import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from zeiterfassung.app import create_app
from zeiterfassung.config import Config


def make_config(tmp_path: Path) -> Config:
    return Config(data_dir=tmp_path, host="127.0.0.1", port=0, ssl_cert=None, ssl_key=None,
                  backup_days=3)


class Api:
    """Kleiner Helfer: Browser-Client mit Sicherheits-Header."""

    def __init__(self, app):
        self.c = TestClient(app)

    def login(self, username, password):
        r = self.c.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        return r.json()

    def get(self, url, **kw):
        return self.c.get(url, **kw)

    def _send(self, method, url, json=None):
        return self.c.request(method, url, json=json, headers={"X-KZ": "1"})

    def post(self, url, json=None):
        return self._send("POST", url, json)

    def put(self, url, json=None):
        return self._send("PUT", url, json)

    def delete(self, url, json=None):
        return self._send("DELETE", url, json)


@pytest.fixture
def app(tmp_path):
    return create_app(make_config(tmp_path), start_backups=False)


@pytest.fixture
def admin_api(app, tmp_path):
    pw = re.search(r"Passwort:\s+(\S+)", (tmp_path / "ERSTES-ADMIN-PASSWORT.txt").read_text()).group(1)
    api = Api(app)
    api.login("admin", pw)
    r = api.post("/api/me/password", {"old_password": pw, "new_password": "Neues-Passwort-1"})
    assert r.status_code == 200, r.text
    return api


FULLTIME = {"valid_from": "2020-01-01", "mon": 480, "tue": 480, "wed": 480, "thu": 480, "fri": 480,
            "vacation_days_per_year": 30}


@pytest.fixture
def make_user(app, admin_api):
    def _make(username="mia", role="employee", schedule=FULLTIME, tracking_start="2026-01-01",
              group_ids=()):
        r = admin_api.post("/api/admin/users", {
            "username": username, "display_name": username.title(), "role": role,
            "tracking_start": tracking_start, "schedule": schedule, "group_ids": list(group_ids)})
        assert r.status_code == 200, r.text
        data = r.json()
        api = Api(app)
        api.login(username, data["initial_password"])
        r = api.post("/api/me/password", {"old_password": data["initial_password"],
                                          "new_password": "Mein-Passwort-1"})
        assert r.status_code == 200, r.text
        return api, data["user"]["id"]
    return _make
