"""Verteilung und Selbstaktualisierung des Tray-Programms."""

import hashlib
import io
import zipfile

from fastapi.testclient import TestClient


def test_version_matches_served_script(app):
    c = TestClient(app)
    v = c.get("/api/tray/version").json()
    script = c.get("/api/tray/datei/Zeiterfassung-Tray.ps1")
    assert script.status_code == 200
    assert hashlib.sha256(script.content).hexdigest() == v["sha256"]
    # PowerShell 5.1 braucht UTF-8 mit BOM, damit Umlaute stimmen
    assert script.content.startswith(b"\xef\xbb\xbf<#")
    # genau eine BOM: eine doppelte macht den Kommentarblock oben für PowerShell unlesbar
    assert script.content.count(b"\xef\xbb\xbf") == 1
    # alle Klammern des Kommentarblocks vorhanden
    assert script.content.count(b"<#") == script.content.count(b"#>")


def test_only_listed_files(app):
    c = TestClient(app)
    assert c.get("/api/tray/datei/..%2F__init__.py").status_code == 404
    assert c.get("/api/tray/datei/app.py").status_code == 404


def test_package_contains_server_address(app):
    c = TestClient(app, base_url="http://zeiterfassung")
    r = c.get("/api/tray/paket.zip")
    assert r.status_code == 200
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    for n in ("Zeiterfassung-Tray.ps1", "Zeiterfassung.cmd", "Zeiterfassung.vbs", "Zeiterfassung.ico", "installieren.cmd",
              "installieren-alle-benutzer.cmd", "deinstallieren.cmd", "Fehlersuche.cmd", "installieren.ps1", "Pruefbericht.cmd", "LIESMICH.txt", "server.txt"):
        assert f"Zeiterfassung-Tray/{n}" in names
    assert z.read("Zeiterfassung-Tray/server.txt").decode().strip() == "http://zeiterfassung"
    cmd = z.read("Zeiterfassung-Tray/installieren.cmd")
    assert b"\r\n" in cmd and b"\n" not in cmd.replace(b"\r\n", b"")


def test_package_replaces_localhost_with_computer_name(app, monkeypatch):
    import socket
    monkeypatch.delenv("KZ_ADRESSE", raising=False)
    monkeypatch.setattr(socket, "gethostname", lambda: "PC-148")
    c = TestClient(app, base_url="http://localhost:8080")
    z = zipfile.ZipFile(io.BytesIO(c.get("/api/tray/paket.zip").content))
    assert z.read("Zeiterfassung-Tray/server.txt").decode().strip() == "http://PC-148:8080"


def test_package_address_can_be_fixed(app, monkeypatch):
    monkeypatch.setenv("KZ_ADRESSE", "http://zeiterfassung/")
    c = TestClient(app, base_url="http://127.0.0.1:8080")
    z = zipfile.ZipFile(io.BytesIO(c.get("/api/tray/paket.zip").content))
    assert z.read("Zeiterfassung-Tray/server.txt").decode().strip() == "http://zeiterfassung"


def test_icon_served_unchanged(app):
    from pathlib import Path
    c = TestClient(app)
    r = c.get("/api/tray/datei/Zeiterfassung.ico")
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/")
    src = Path(__file__).resolve().parent.parent / "zeiterfassung" / "tray" / "Zeiterfassung.ico"
    assert r.content == src.read_bytes() and r.content[:4] == b"\x00\x00\x01\x00"
