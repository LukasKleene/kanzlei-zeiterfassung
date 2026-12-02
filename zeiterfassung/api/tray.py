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
import zipfile
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from .. import __version__

router = APIRouter(prefix="/api/tray", tags=["Tray-Programm"])

TRAY_DIR = Path(__file__).resolve().parent.parent / "tray"
SCRIPT = "Zeiterfassung-Tray.ps1"
# Dateien, die ausgeliefert werden (feste Liste – kein Zugriff auf andere Dateien)
FILES = (SCRIPT, "Zeiterfassung.cmd", "installieren.cmd", "installieren-alle-benutzer.cmd",
         "deinstallieren.cmd", "Fehlersuche.cmd", "LIESMICH.txt")
ZIP_FOLDER = "Zeiterfassung-Tray"


def _read(name: str) -> bytes:
    data = (TRAY_DIR / name).read_bytes()
    if name.endswith((".cmd", ".txt")):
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
    media = "text/plain; charset=utf-8"
    return Response(_read(name), media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/paket.zip")
def tray_package(request: Request):
    server = str(request.base_url).rstrip("/")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name in FILES:
            z.writestr(f"{ZIP_FOLDER}/{name}", _read(name))
        z.writestr(f"{ZIP_FOLDER}/server.txt", (server + "\r\n").encode("ascii", "ignore"))
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{ZIP_FOLDER}.zip"'})
