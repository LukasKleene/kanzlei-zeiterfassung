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
    for n in ("Zeiterfassung-Tray.ps1", "Zeiterfassung.cmd", "installieren.cmd",
              "installieren-alle-benutzer.cmd", "deinstallieren.cmd", "Fehlersuche.cmd", "LIESMICH.txt", "server.txt"):
        assert f"Zeiterfassung-Tray/{n}" in names
    assert z.read("Zeiterfassung-Tray/server.txt").decode().strip() == "http://zeiterfassung"
    cmd = z.read("Zeiterfassung-Tray/installieren.cmd")
    assert b"\r\n" in cmd and b"\n" not in cmd.replace(b"\r\n", b"")
