"""Tray-Programm (Uhr-Symbol im Windows-Infobereich) verteilen und aktuell halten.

Die Dateien des Tray-Programms liegen in ``zeiterfassung/tray`` und werden vom Server
ausgeliefert. Damit gilt:

- **Verteilen**: ``/api/tray/paket.zip`` liefert ein fertiges Paket mit allen Dateien und einer
  ``server.txt``, in der schon die Adresse steht, unter der das Paket abgerufen wurde.
- **Aktuell halten**: Das Tray-Programm vergleicht beim Start (und alle paar Stunden) seine
  Prüfsumme mit ``/api/tray/version`` und lädt bei Abweichung die neue Fassung über
  ``/api/tray/datei/Zeiterfassung-Tray.ps1``. Ein Server-Update bringt so automatisch auch
  das Tray-Programm auf allen Arbeitsplätzen auf den neuen Stand.

Die Aufrufe brauchen keine Anmeldung: Sie liefern nur das Programm selbst, keine Daten.
"""

from __future__ import annotations

import hashlib
import io
import os
import socket
import zipfile
from urllib.parse import urlsplit, urlunsplit
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import __version__

router = APIRouter(prefix="/api/tray", tags=["Tray-Programm"])

TRAY_DIR = Path(__file__).resolve().parent.parent / "tray"
SCRIPT = "Zeiterfassung-Tray.ps1"
# Dateien, die ausgeliefert werden (feste Liste – kein Zugriff auf andere Dateien)
FILES = (SCRIPT, "Zeiterfassung.cmd", "Zeiterfassung.vbs", "Zeiterfassung.ico", "installieren.cmd", "installieren-alle-benutzer.cmd",
         "deinstallieren.cmd", "Fehlersuche.cmd", "installieren.ps1", "Pruefbericht.cmd", "LIESMICH.txt")
ZIP_FOLDER = "Zeiterfassung-Tray"


def _read(name: str) -> bytes:
    data = (TRAY_DIR / name).read_bytes()
    if name.endswith((".cmd", ".txt", ".vbs")):
        # Windows-Zeilenenden, auch falls die Dateien mit Linux-Zeilenenden ausgecheckt wurden
        data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    return data


def script_sha256() -> str:
    return hashlib.sha256(_read(SCRIPT)).hexdigest()


@router.get("/version")
def tray_version():
    return {"version": __version__, "sha256": script_sha256()}


@router.get("/datei/{name}")
def tray_file(name: str):
    if name not in FILES:
        raise HTTPException(404, "Datei nicht gefunden.")
    media = "image/x-icon" if name.endswith(".ico") else "text/plain; charset=utf-8"
    return Response(_read(name), media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def server_address(request: Request) -> str:
    """Adresse für die server.txt im Paket.

    Normalerweise die Adresse, unter der das Paket abgerufen wurde. Wurde es auf dem Server
    selbst über "localhost" geholt, taugt das für die Arbeitsplätze nicht: Dann wird der
    Rechnername des Servers eingesetzt (z. B. http://PC-148:8080). Mit der Umgebungsvariable
    KZ_ADRESSE lässt sich die Adresse auch fest vorgeben (z. B. http://zeiterfassung).
    """
    fixed = (os.environ.get("KZ_ADRESSE") or "").strip().rstrip("/")
    if fixed:
        return fixed
    url = urlsplit(str(request.base_url))
    host = (url.hostname or "").lower()
    if host in LOCAL_HOSTS or host.startswith("127."):
        name = socket.gethostname() or "localhost"
        netloc = f"{name}:{url.port}" if url.port else name
        return urlunsplit((url.scheme, netloc, "", "", "")).rstrip("/")
    return str(request.base_url).rstrip("/")


@router.get("/paket.zip")
def tray_package(request: Request):
    server = server_address(request)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            z.writestr(f"{ZIP_FOLDER}/{name}", _read(name))
        z.writestr(f"{ZIP_FOLDER}/server.txt", (server + "\r\n").encode("ascii", "ignore"))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{ZIP_FOLDER}.zip"'})
