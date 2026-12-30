"""Datensicherung: tägliche Sicherung, Liste der Sicherungen, Wiederherstellung.

Zielordner und Aufbewahrung stehen in <Daten>/sicherung.json (nicht in der Datenbank,
damit eine Wiederherstellung die Sicherungseinstellungen nicht zurückdreht). Ohne Datei
gilt <Daten>/sicherungen und KZ_BACKUP_TAGE (Standard 30).

Dateinamen:
  zeiterfassung-JJJJ-MM-TT.sqlite3                          tägliche Sicherung
  zeiterfassung-JJJJ-MM-TT_HHMMSS-manuell.sqlite3            „Jetzt sichern“
  zeiterfassung-JJJJ-MM-TT_HHMMSS-vor-wiederherstellung.sqlite3
"""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .config import TZ

log = logging.getLogger("zeiterfassung.sicherung")

NAME_RE = re.compile(
    r"^zeiterfassung-(\d{4}-\d{2}-\d{2})(?:_(\d{6})-(manuell|vor-wiederherstellung|vor-neustart))?\.sqlite3$")
KIND_LABEL = {None: "täglich", "manuell": "von Hand", "vor-wiederherstellung": "vor Wiederherstellung",
              "vor-neustart": "vor „Testdaten löschen“"}

# Eine Wiederherstellung oder Sicherung zur gleichen Zeit
_lock = threading.Lock()


def _now() -> datetime:
    return datetime.now(TZ)


@dataclass
class BackupSettings:
    folder: str = ""          # leer = <Daten>/sicherungen
    keep_days: int = 30


@dataclass
class BackupStatus:
    last_ok: str | None = None        # Zeitpunkt (ISO) der letzten erfolgreichen Sicherung
    last_file: str | None = None
    last_error: str | None = None     # Fehlermeldung des letzten Versuchs, None = alles gut
    last_error_at: str | None = None


class BackupManager:
    def __init__(self, db_path: Path, data_dir: Path, default_keep: int = 30):
        self.db_path = Path(db_path)
        self.data_dir = Path(data_dir)
        self.default_keep = default_keep
        self.status = BackupStatus()

    # ------------------------------------------------------------ Einstellungen
    @property
    def settings_file(self) -> Path:
        return self.data_dir / "sicherung.json"

    def settings(self) -> BackupSettings:
        s = BackupSettings(keep_days=self.default_keep)
        try:
            raw = json.loads(self.settings_file.read_text(encoding="utf-8"))
            s.folder = str(raw.get("ordner") or "").strip()
            s.keep_days = int(raw.get("tage") or self.default_keep)
        except FileNotFoundError:
            pass
        except Exception:  # noqa: BLE001 – kaputte Datei: Standardwerte
            log.exception("sicherung.json ist nicht lesbar – Standardwerte werden verwendet")
        return s

    def save_settings(self, s: BackupSettings) -> None:
        self.settings_file.write_text(
            json.dumps({"ordner": s.folder, "tage": s.keep_days}, ensure_ascii=False, indent=2),
            encoding="utf-8")

    def folder(self, s: BackupSettings | None = None) -> Path:
        s = s or self.settings()
        return Path(s.folder) if s.folder else self.data_dir / "sicherungen"

    @staticmethod
    def check_folder(path: Path) -> None:
        """Legt den Ordner an und prüft, ob dort geschrieben werden kann (wirft OSError)."""
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".schreibtest"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()

    # ------------------------------------------------------------ Sichern
    def backup_now(self, kind: str | None = None) -> Path:
        """kind: None (täglich), 'manuell' oder 'vor-wiederherstellung'."""
        with _lock:
            return self._backup(kind)

    def _backup(self, kind: str | None) -> Path:
        s = self.settings()
        folder = self.folder(s)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            now = _now()
            name = (f"zeiterfassung-{now:%Y-%m-%d}.sqlite3" if kind is None
                    else f"zeiterfassung-{now:%Y-%m-%d_%H%M%S}-{kind}.sqlite3")
            target = folder / name
            # Erst lokal in eine Hilfsdatei sichern und dann kopieren: SQLite auf
            # Netzlaufwerken ist unzuverlässig, eine fertige Datei kopieren dagegen nicht.
            tmp = self.data_dir / f".sicherung-{os.getpid()}.tmp"
            _snapshot(self.db_path, tmp, _strip_secrets)
            part = target.with_name(target.name + ".teil")
            with open(tmp, "rb") as fi, open(part, "wb") as fo:
                while chunk := fi.read(1024 * 1024):
                    fo.write(chunk)
                fo.flush()
                os.fsync(fo.fileno())
            os.replace(part, target)
            tmp.unlink(missing_ok=True)
            self._cleanup(folder, s.keep_days)
        except Exception as ex:
            self.status.last_error = f"{type(ex).__name__}: {ex}"
            self.status.last_error_at = _now().isoformat(timespec="seconds")
            raise
        self.status.last_ok = _now().isoformat(timespec="seconds")
        self.status.last_file = str(target)
        self.status.last_error = self.status.last_error_at = None
        return target

    def _cleanup(self, folder: Path, keep_days: int) -> None:
        """Tägliche Sicherungen: die neuesten `keep_days` bleiben. Übrige (von Hand,
        vor Wiederherstellung): bleiben `keep_days` Tage. Die neueste Datei bleibt immer."""
        if keep_days <= 0:
            return
        entries = self.list(folder)
        daily = [e for e in entries if e["kind"] is None]
        for e in daily[keep_days:]:
            (folder / e["name"]).unlink(missing_ok=True)
        limit = (_now().date() - timedelta(days=keep_days)).isoformat()
        for e in entries[1:]:
            if e["kind"] is not None and e["date"] < limit:
                (folder / e["name"]).unlink(missing_ok=True)

    def has_today(self) -> bool:
        return (self.folder() / f"zeiterfassung-{_now():%Y-%m-%d}.sqlite3").exists()

    # ------------------------------------------------------------ Liste
    def list(self, folder: Path | None = None) -> list[dict]:
        """Neueste zuerst."""
        folder = folder or self.folder()
        out = []
        try:
            files = list(folder.iterdir())
        except OSError:
            return []
        for p in files:
            m = NAME_RE.match(p.name)
            if not m or not p.is_file():
                continue
            st = p.stat()
            created = datetime.fromtimestamp(st.st_mtime, TZ)
            out.append({"name": p.name, "date": m.group(1), "kind": m.group(3),
                        "kind_label": KIND_LABEL[m.group(3)], "size": st.st_size,
                        "created": created.isoformat(timespec="seconds")})
        out.sort(key=lambda e: e["created"], reverse=True)
        return out

    # ------------------------------------------------------------ Wiederherstellen
    def restore(self, name: str, after_restore=None) -> Path:
        """Spielt die Sicherung `name` zurück. Vorher wird der aktuelle Stand gesichert.

        Die Datenbank wird im laufenden Betrieb ersetzt (SQLite-Backup-Schnittstelle);
        ein Neustart ist nicht nötig. Anmeldungen (Browser, Tray-Programme) bleiben erhalten.
        `after_restore()` läuft danach (z. B. Protokolleintrag). Gibt die Vorab-Sicherung zurück.
        """
        if not NAME_RE.match(name or ""):
            raise ValueError("Unbekannte Sicherung.")
        src_path = self.folder() / name
        if not src_path.is_file():
            raise ValueError("Diese Sicherung gibt es nicht (mehr).")
        with _lock:
            sessions = _read_sessions(self.db_path)
            secrets = _read_secrets(self.db_path)
            tmp = self.data_dir / f".wiederherstellung-{os.getpid()}.tmp"
            tmp.unlink(missing_ok=True)
            with open(src_path, "rb") as fi, open(tmp, "wb") as fo:
                while chunk := fi.read(1024 * 1024):
                    fo.write(chunk)
            try:
                validate_backup(tmp)
                before = self._backup("vor-wiederherstellung")
                _copy_db(tmp, self.db_path)
            finally:
                _remove_db(tmp)
        # Ältere Sicherung: Datenbank auf den aktuellen Programmstand bringen
        from .db import migrate
        migrate(self.db_path)
        _write_sessions(self.db_path, sessions)
        _write_secrets(self.db_path, secrets)
        if after_restore:
            after_restore()
        return before

    # ------------------------------------------------------------ Umzug auf einen anderen Rechner
    def export_all(self, password: str) -> bytes:
        """Gesamter Datenbestand samt Zugangsdaten als verschlüsselte Umzugsdatei."""
        from .umzug import encrypt
        with _lock:
            tmp = self.data_dir / f".umzug-{os.getpid()}.tmp"
            try:
                _snapshot(self.db_path, tmp, _strip_web_sessions)
                data = tmp.read_bytes()
            finally:
                _remove_db(tmp)
        return encrypt(data, password)

    def import_all(self, blob: bytes, password: str, after_import=None) -> Path:
        """Ersetzt den gesamten Datenbestand durch die Umzugsdatei. Vorher wird der aktuelle
        Stand gesichert; gibt diese Sicherung zurück. Es gelten danach nur noch die Konten,
        Passwörter und Uhr-Symbole aus der Datei."""
        from .db import migrate
        from .umzug import decrypt
        data = decrypt(blob, password)
        with _lock:
            tmp = self.data_dir / f".umzug-{os.getpid()}.tmp"
            _remove_db(tmp)
            try:
                tmp.write_bytes(data)
                validate_backup(tmp)
                migrate(tmp)      # vorher anpassen: Scheitert das, bleibt der jetzige Stand unberührt
                before = self._backup("vor-wiederherstellung")
                _copy_db(tmp, self.db_path)
            finally:
                _remove_db(tmp)
        migrate(self.db_path)     # stellt u. a. den WAL-Modus sicher
        if after_import:
            after_import()
        return before


def _copy_db(source: Path, target: Path) -> None:
    src = sqlite3.connect(str(source), timeout=30)
    dst = sqlite3.connect(str(target), timeout=30)
    try:
        src.backup(dst)   # konsistente Kopie, auch während der Server läuft
    finally:
        dst.close()
        src.close()


def _remove_db(path: Path) -> None:
    for suffix in ("", "-journal", "-wal", "-shm"):
        Path(str(path) + suffix).unlink(missing_ok=True)


def _snapshot(db_path: Path, target: Path, clean) -> None:
    """Kopiert die Datenbank in eine einzige, eigenständige Datei und bereinigt sie mit `clean`."""
    _remove_db(target)
    _copy_db(db_path, target)
    dst = sqlite3.connect(str(target))
    try:
        dst.execute("PRAGMA journal_mode = DELETE")
        clean(dst)
    finally:
        dst.close()


# Passwörter der Postfächer. Sie gehören nicht in die Sicherungen, die oft auf einem NAS liegen.
SECRET_KEYS = ("krankmail_passwort", "smtp_passwort")


def _strip_secrets(c: sqlite3.Connection) -> None:
    """Entfernt Postfach-Passwörter und Anmeldungen aus der Kopie."""
    c.execute("DELETE FROM sessions")
    c.execute(f"DELETE FROM settings WHERE key IN ({', '.join('?' * len(SECRET_KEYS))})", SECRET_KEYS)
    _vacuum(c)


def _strip_web_sessions(c: sqlite3.Connection) -> None:
    """Browser melden sich unter der neuen Adresse ohnehin neu an; Uhr-Symbole bleiben angemeldet."""
    c.execute("DELETE FROM sessions WHERE kind = 'web'")
    _vacuum(c)


def _vacuum(c: sqlite3.Connection) -> None:
    """VACUUM schreibt die Datei neu, damit früher gelöschte Werte nicht als Reste darin bleiben."""
    from .db import username_key
    c.create_function("username_key", 1, username_key, deterministic=True)
    c.commit()
    c.execute("VACUUM")


def _read_secrets(db_path: Path) -> list[tuple]:
    c = sqlite3.connect(str(db_path), timeout=30)
    try:
        return c.execute(f"SELECT key, value FROM settings WHERE value != '' AND key IN "
                         f"({', '.join('?' * len(SECRET_KEYS))})", SECRET_KEYS).fetchall()
    except sqlite3.DatabaseError:
        return []
    finally:
        c.close()


def _write_secrets(db_path: Path, secrets: list[tuple]) -> None:
    c = sqlite3.connect(str(db_path), timeout=30)
    try:
        with c:
            c.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", secrets)
    finally:
        c.close()


def _read_sessions(db_path: Path) -> list[tuple]:
    c = sqlite3.connect(str(db_path), timeout=30)
    try:
        return c.execute("SELECT s.token_hash, s.user_id, s.kind, s.label, s.created_at, "
                         "s.expires_at, s.last_seen_at, u.created_at FROM sessions s "
                         "JOIN users u ON u.id = s.user_id").fetchall()
    except sqlite3.DatabaseError:
        return []
    finally:
        c.close()


def _write_sessions(db_path: Path, sessions: list[tuple]) -> None:
    """Übernimmt die Anmeldungen von vor der Wiederherstellung – sonst müssten sich alle neu
    anmelden und jedes Tray-Programm neu eingerichtet werden. Nur für Personen, die es in der
    Sicherung gibt. Die Nummer allein genügt nicht: Sie kann nach „Testdaten löschen“ neu
    vergeben sein, dann landete die Anmeldung im Konto einer anderen Person."""
    c = sqlite3.connect(str(db_path), timeout=30, isolation_level=None)
    try:
        c.execute("BEGIN IMMEDIATE")
        users = {tuple(r) for r in c.execute("SELECT id, created_at FROM users")}
        c.execute("DELETE FROM sessions")
        c.executemany("INSERT OR REPLACE INTO sessions (token_hash, user_id, kind, label, created_at, "
                      "expires_at, last_seen_at) VALUES (?,?,?,?,?,?,?)",
                      [s[:7] for s in sessions if (s[1], s[7]) in users])
        c.execute("COMMIT")
    finally:
        c.close()


def validate_backup(path: Path) -> None:
    """Prüft, ob die Datei eine unbeschädigte Datenbank dieser Zeiterfassung ist."""
    from .db import MIGRATIONS
    try:
        c = sqlite3.connect(str(path))
        try:
            ok = c.execute("PRAGMA integrity_check").fetchone()[0]
            version = c.execute("PRAGMA user_version").fetchone()[0]
            has_users = c.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'users'").fetchone()
        finally:
            c.close()
    except sqlite3.DatabaseError as ex:
        raise ValueError(f"Die Sicherung ist keine lesbare Datenbank ({ex}).") from ex
    if ok != "ok":
        raise ValueError("Die Sicherung ist beschädigt und wird nicht eingespielt.")
    if not has_users or version < 1:
        raise ValueError("Die Datei ist keine Sicherung dieser Zeiterfassung.")
    if version > len(MIGRATIONS):
        raise ValueError("Die Sicherung stammt aus einer neueren Programmversion. "
                         "Bitte zuerst das Programm aktualisieren.")


class BackupThread(threading.Thread):
    """Prüft alle 15 Minuten, ob es für heute schon eine Sicherung gibt.

    Die erste Sicherung des Tages entsteht frühestens 2 Minuten nach dem Start
    (der Server soll erst in Ruhe hochfahren)."""

    def __init__(self, manager: BackupManager):
        super().__init__(daemon=True, name="sicherung")
        self.manager = manager
        self.stop_event = threading.Event()

    def run(self) -> None:
        self.stop_event.wait(120)
        while not self.stop_event.is_set():
            try:
                if not self.manager.has_today():
                    p = self.manager.backup_now()
                    log.info("Sicherung erstellt: %s", p)
            except Exception:  # noqa: BLE001 – Sicherung darf den Server nie stoppen
                log.exception("Sicherung fehlgeschlagen")
            self.stop_event.wait(900)

