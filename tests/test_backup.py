import sqlite3

from tests.conftest import Api


def test_backup_list_and_restore(app, admin_api, make_user, tmp_path):
    api, uid = make_user("mia")
    r = admin_api.post("/api/admin/backups/now")
    assert r.status_code == 200, r.text
    name = r.json()["name"]
    assert (tmp_path / "sicherungen" / name).is_file()

    # Nach der Sicherung: neue Person und neues Gerät (Tray) – Gerät soll angemeldet bleiben
    make_user("tom")
    dev = Api(app).c
    token = dev.post("/api/auth/login", json={"username": "mia", "password": "Mein-Passwort-1",
                                              "device": True, "label": "PC"}).json()["token"]
    dev.cookies.clear()

    b = admin_api.get("/api/admin/backups").json()
    assert [e["name"] for e in b["entries"]] == [name]

    assert admin_api.post("/api/admin/backups/restore",
                          {"name": name, "confirm": "nein"}).status_code == 400
    assert admin_api.post("/api/admin/backups/restore",
                          {"name": "../zeiterfassung.sqlite3", "confirm": "WIEDERHERSTELLEN"}).status_code == 400
    r = admin_api.post("/api/admin/backups/restore", {"name": name, "confirm": "WIEDERHERSTELLEN"})
    assert r.status_code == 200, r.text
    assert "vor-wiederherstellung" in r.json()["before"]

    names = [u["username"] for u in admin_api.get("/api/admin/users").json()]
    assert "mia" in names and "tom" not in names
    # Verwaltung, Mitarbeiterin und Tray-Gerät bleiben angemeldet
    assert api.get("/api/clock/status").status_code == 200
    assert dev.get("/api/clock/status", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    # Datenbank bleibt im WAL-Modus und unbeschädigt
    c = sqlite3.connect(tmp_path / "zeiterfassung.sqlite3")
    assert c.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert c.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    c.close()
    # Rückgängig machen: Vorab-Sicherung einspielen
    r = admin_api.post("/api/admin/backups/restore",
                       {"name": r.json()["before"], "confirm": "wiederherstellen"})
    assert r.status_code == 200, r.text
    assert "tom" in [u["username"] for u in admin_api.get("/api/admin/users").json()]


def test_backup_settings_folder_and_rights(app, admin_api, make_user, tmp_path):
    api, _ = make_user("mia")
    assert api.get("/api/admin/backups").status_code == 403
    assert api.post("/api/admin/backups/now").status_code == 403
    assert admin_api.put("/api/admin/backups/settings",
                         {"folder": "relativ", "keep_days": 5}).status_code == 400
    target = tmp_path / "nas" / "zeit"
    r = admin_api.put("/api/admin/backups/settings", {"folder": str(target), "keep_days": 2})
    assert r.status_code == 200, r.text
    assert r.json()["effective_folder"] == str(target)
    for _ in range(3):
        admin_api.post("/api/admin/backups/now")
    assert len(list(target.glob("zeiterfassung-*.sqlite3"))) >= 1
    # Ordner, in den nicht geschrieben werden kann (Datei statt Ordner)
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    assert admin_api.put("/api/admin/backups/settings",
                         {"folder": str(blocker / "unter"), "keep_days": 2}).status_code == 400


def test_daily_retention(app, tmp_path):
    m = app.state.backups
    folder = tmp_path / "sicherungen"
    folder.mkdir()
    for d in range(1, 8):
        (folder / f"zeiterfassung-2026-01-0{d}.sqlite3").write_bytes(b"x")
    import os, time
    for i, p in enumerate(sorted(folder.iterdir())):
        os.utime(p, (time.time() - 86400 * (10 - i),) * 2)
    m.backup_now()          # tägliche Sicherung heute
    left = sorted(p.name for p in folder.glob("zeiterfassung-*.sqlite3"))
    assert len(left) == 3   # backup_days=3 in den Tests
    assert "zeiterfassung-2026-01-07.sqlite3" in left


def test_restore_rejects_foreign_file(app, admin_api, tmp_path):
    folder = tmp_path / "sicherungen"
    folder.mkdir(exist_ok=True)
    (folder / "zeiterfassung-2026-01-01.sqlite3").write_bytes(b"keine datenbank" * 100)
    r = admin_api.post("/api/admin/backups/restore",
                       {"name": "zeiterfassung-2026-01-01.sqlite3", "confirm": "WIEDERHERSTELLEN"})
    assert r.status_code == 400
    assert admin_api.get("/api/admin/users").status_code == 200


def test_cli_restore(app, admin_api, tmp_path, monkeypatch, capsys):
    import sys
    from zeiterfassung.__main__ import main
    monkeypatch.setenv("KZ_DATEN", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["zeiterfassung", "sichern"])
    main()
    name = capsys.readouterr().out.strip().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    monkeypatch.setattr(sys, "argv", ["zeiterfassung", "wiederherstellen", name])
    main()
    assert "Wiederhergestellt" in capsys.readouterr().out
    assert admin_api.get("/api/admin/users").status_code == 200   # bleibt angemeldet
