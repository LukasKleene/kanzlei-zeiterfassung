"""Benachrichtigungen der Partner per E-Mail.

Je Partner und Ereignis (notify.MAIL_CATEGORIES) ist eingestellt: aus, sofort oder täglich
gesammelt zu einer Uhrzeit. notify() merkt passende Nachrichten vor (mail_pending), der
PartnerMailThread verschickt sie über den Postausgang der Lohnbuchhaltung (lohnmail.SmtpSettings).

Die Mail verlässt das Kanzleinetz. Sie nennt deshalb nur, worum es geht; Namen und Zeitraum nur,
wenn es für den Partner eingeschaltet ist, und bei Krankheit nie (Gesundheitsdaten).
Schon gelesene oder erledigte Nachrichten werden nicht mehr verschickt.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from collections import Counter
from datetime import datetime, timedelta

from .config import TZ
from .db import Database, get_setting
from .lohnmail import SendError, SmtpSettings, send
from .notify import MAIL_CATEGORIES, mail_category
from .timeutil import now_utc, to_db

log = logging.getLogger("zeiterfassung")

MAX_AGE_DAYS = 7        # danach wird eine nicht zustellbare Nachricht nicht mehr verschickt
TICK_SECONDS = 30
RETRY_SECONDS = (300, 900, 3600)    # nach Fehlern seltener versuchen (sonst sperrt der Anbieter)


def prefs_of(row) -> dict:
    """Einstellungen eines Partners aus einer mail_prefs-Zeile (None = noch nichts eingestellt)."""
    modes = json.loads(row["modes"]) if row else {}
    return {"modes": {k: modes.get(k, "aus") for k in MAIL_CATEGORIES},
            "daily_time": row["daily_time"] if row else "08:00",
            "with_names": bool(row["with_names"]) if row else False}


def _is_sick(n) -> bool:
    return mail_category(n["kind"]) in ("krank", "krank_pruefen") or "krank" in n["title"].lower()


def compose(kanzlei: str, items: list, with_names: bool) -> tuple[str, str]:
    """Betreff und Text. Im Betreff stehen nie Namen (Vorschau auf dem gesperrten Handy)."""
    general: Counter[str] = Counter()
    lines = []
    for n in items:
        if with_names and not _is_sick(n):
            lines.append(f"- {n['title']}")
        else:
            general[MAIL_CATEGORIES[mail_category(n["kind"])][1]] += 1
    lines += [f"- {text}" + (f" ({k}×)" if k > 1 else "") for text, k in general.items()]
    if len(items) == 1:
        subject = f"Zeiterfassung: {MAIL_CATEGORIES[mail_category(items[0]['kind'])][1]}"
    else:
        subject = f"Zeiterfassung: {len(items)} neue Nachrichten"
    return subject, "\n".join([
        "Guten Tag,", "", "in der Zeiterfassung gibt es Neues für Sie:", "", *lines, "",
        "Einzelheiten stehen im Programm unter der Glocke oben rechts (nur im Kanzleinetz).", "",
        f"{kanzlei} – automatische Nachricht der Zeiterfassung"])


def _drop(conn: sqlite3.Connection, ids: list[int], sent_at: str | None = None) -> None:
    conn.executemany("UPDATE notifications SET mail_pending = 0, emailed_at = ? WHERE id = ?",
                     [(sent_at, i) for i in ids])


def _collect(conn: sqlite3.Connection, now: datetime) -> list[dict]:
    """Fällige Mails zusammenstellen; Überholtes aus der Warteschlange nehmen."""
    conn.execute("""UPDATE notifications SET mail_pending = 0 WHERE mail_pending = 1 AND (
                        read_at IS NOT NULL OR created_at < ? OR user_id NOT IN (
                            SELECT u.id FROM users u JOIN mail_prefs p ON p.user_id = u.id
                            WHERE u.role = 'partner' AND u.active = 1))""",
                 (to_db(now - timedelta(days=MAX_AGE_DAYS)),))
    local = now.astimezone(TZ)
    today, clock = local.date().isoformat(), local.strftime("%H:%M")
    jobs = []
    for p in conn.execute("SELECT p.*, u.email, u.display_name FROM mail_prefs p "
                          "JOIN users u ON u.id = p.user_id "
                          "WHERE u.role = 'partner' AND u.active = 1").fetchall():
        prefs = prefs_of(p)
        by_mode: dict[str, list] = {"aus": [], "sofort": [], "taeglich": []}
        for n in conn.execute("SELECT * FROM notifications WHERE user_id = ? AND mail_pending = 1 "
                              "ORDER BY id", (p["user_id"],)):
            by_mode[prefs["modes"][mail_category(n["kind"])]].append(n)
        _drop(conn, [n["id"] for n in by_mode["aus"]])
        digest = clock >= p["daily_time"] and p["last_digest"] != today
        if digest and not by_mode["taeglich"]:
            # nichts Neues: Was heute noch kommt, steht in der Mail von morgen
            conn.execute("UPDATE mail_prefs SET last_digest = ? WHERE user_id = ?",
                         (today, p["user_id"]))
        if not p["email"]:
            continue
        for items, day in ((by_mode["sofort"], None), (by_mode["taeglich"] if digest else [], today)):
            if items:
                jobs.append({"user_id": p["user_id"], "name": p["display_name"],
                             "email": p["email"], "with_names": prefs["with_names"],
                             "items": items, "digest": day})
    return jobs


def send_due(db: Database, now: datetime | None = None) -> str | None:
    """Alles Fällige verschicken. Ergebnis: Fehlertext oder None."""
    now = now or now_utc()
    with db.conn() as c:
        if not c.execute("SELECT 1 FROM mail_prefs LIMIT 1").fetchone():
            return None
        smtp = SmtpSettings.load(c)
        kanzlei = get_setting(c, "kanzlei_name") or "Kanzlei"
        had_error = bool(get_setting(c, "partnermail_fehler"))
    with db.tx() as c:
        jobs = _collect(c, now)
    if not smtp.complete or not jobs:
        return None
    errors = []
    for job in jobs:
        subject, body = compose(kanzlei, job["items"], job["with_names"])
        try:
            send(smtp, [job["email"]], [], subject, body)
        except SendError as ex:         # die anderen Partner sollen ihre Mail trotzdem bekommen
            errors.append(f"{job['name']}: {ex}")
            continue
        with db.tx() as c:
            _drop(c, [n["id"] for n in job["items"]], to_db(now))
            if job["digest"]:
                c.execute("UPDATE mail_prefs SET last_digest = ? WHERE user_id = ?",
                          (job["digest"], job["user_id"]))
    error = " ".join(errors)[:500]
    if error or had_error:
        set_error(db, error)
    return error or None


def set_error(db: Database, text: str) -> None:
    with db.tx() as c:
        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('partnermail_fehler', ?)",
                  (f"{to_db(now_utc())} {text}" if text else "",))


class PartnerMailThread(threading.Thread):
    """Verschickt vorgemerkte Nachrichten im Hintergrund."""

    def __init__(self, db: Database):
        super().__init__(daemon=True, name="partnermail")
        self.db = db
        self.stop_event = threading.Event()

    def _access(self):
        """Zugang und Adressen: Ändern sie sich, wird nach einem Fehler sofort neu versucht."""
        with self.db.conn() as c:
            return SmtpSettings.load(c), [tuple(r) for r in c.execute(
                "SELECT id, email FROM users WHERE role = 'partner' ORDER BY id")]

    def run(self) -> None:
        fails, retry_at, failed_with = 0, 0.0, None
        while not self.stop_event.wait(TICK_SECONDS):
            try:
                access = self._access()
                if fails and time.monotonic() < retry_at and access == failed_with:
                    continue
                error = send_due(self.db)
            except Exception as ex:  # noqa: BLE001 – der Versand darf den Server nie stoppen
                log.warning("E-Mail an Partner fehlgeschlagen", exc_info=True)
                error, access = str(ex), None
            if error:
                retry_at = time.monotonic() + RETRY_SECONDS[min(fails, len(RETRY_SECONDS) - 1)]
                fails, failed_with = fails + 1, access
                log.warning("E-Mail an Partner fehlgeschlagen: %s", error)
            else:
                fails = 0
