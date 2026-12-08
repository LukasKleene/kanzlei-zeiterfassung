"""Konfiguration über Umgebungsvariablen (alle optional).

KZ_DATEN       Ordner für Datenbank, Sicherungen, Erst-Passwort  (Standard: ./daten)
KZ_HOST        Adresse, auf der der Server lauscht                (Standard: 0.0.0.0)
KZ_PORT        Port                                               (Standard: 8080)
KZ_SSL_CERT    Pfad zum TLS-Zertifikat (PEM) – aktiviert HTTPS
KZ_SSL_KEY     Pfad zum privaten Schlüssel (PEM)
KZ_BACKUP_TAGE Wie viele tägliche Sicherungen aufbewahrt werden   (Standard: 30)
KZ_ADRESSE     Serveradresse für das Tray-Paket, z. B. http://zeiterfassung
               (Standard: Abrufadresse; "localhost" wird durch den Rechnernamen ersetzt)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

# Annahme: Die Kanzlei arbeitet ausschließlich in deutscher Zeit.
TZ = ZoneInfo("Europe/Berlin")


@dataclass
class Config:
    data_dir: Path
    host: str
    port: int
    ssl_cert: str | None
    ssl_key: str | None
    backup_days: int

    @property
    def db_path(self) -> Path:
        return self.data_dir / "zeiterfassung.sqlite3"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "sicherungen"


def load_config() -> Config:
    data_dir = Path(os.environ.get("KZ_DATEN", "daten")).resolve()
    return Config(
        data_dir=data_dir,
        host=os.environ.get("KZ_HOST", "0.0.0.0"),
        port=int(os.environ.get("KZ_PORT", "8080")),
        ssl_cert=os.environ.get("KZ_SSL_CERT") or None,
        ssl_key=os.environ.get("KZ_SSL_KEY") or None,
        backup_days=int(os.environ.get("KZ_BACKUP_TAGE", "30")),
    )
