"""Tägliche Sicherung der Datenbank in den Ordner <Daten>/sicherungen."""

from __future__ import annotations

import logging
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

log = logging.getLogger("zeiterfassung.sicherung")


def backup_now(db_path: Path, backup_dir: Path, keep: int) -> Path:
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"zeiterfassung-{datetime.now():%Y-%m-%d}.sqlite3"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(target))
    try:
        src.backup(dst)   # konsistente Kopie, auch während der Server läuft
    finally:
        dst.close()
        src.close()
    files = sorted(backup_dir.glob("zeiterfassung-*.sqlite3"))
    for old in files[:-keep] if keep > 0 else []:
        old.unlink(missing_ok=True)
    return target


class BackupThread(threading.Thread):
    """Prüft stündlich, ob es für heute schon eine Sicherung gibt."""

    def __init__(self, db_path: Path, backup_dir: Path, keep: int):
        super().__init__(daemon=True, name="sicherung")
        self.db_path, self.backup_dir, self.keep = db_path, backup_dir, keep
        self.stop_event = threading.Event()

    def run(self) -> None:
        while not self.stop_event.is_set():
            today = self.backup_dir / f"zeiterfassung-{datetime.now():%Y-%m-%d}.sqlite3"
            if not today.exists():
                try:
                    p = backup_now(self.db_path, self.backup_dir, self.keep)
                    log.info("Sicherung erstellt: %s", p)
                except Exception:  # noqa: BLE001 – Sicherung darf den Server nie stoppen
                    log.exception("Sicherung fehlgeschlagen")
            self.stop_event.wait(3600)
