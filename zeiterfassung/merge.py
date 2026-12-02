"""Aneinandergrenzende Zeitabschnitte zusammenführen.

Endet ein Abschnitt in derselben Minute, in der ein anderer Abschnitt derselben Person
beginnt (z. B. 08:00–12:00 und 12:00–17:00), werden beide zu einem Abschnitt
(08:00–17:00) zusammengefasst. Verglichen wird minutengenau, so wie die Zeiten angezeigt
werden; Sekunden aus der Stempeluhr spielen keine Rolle.

Nicht zusammengeführt wird,
- wenn einer der Abschnitte in einem abgeschlossenen Monat liegt,
- über Mitternacht hinweg (jeder Tag behält seine eigenen Abschnitte),
- wenn der neue Abschnitt länger als 24 Stunden würde,
- bei Abschnitten, deren Ende fehlt (Ausstempeln vergessen, Ende = Beginn).

Die Pausendauer ohne Uhrzeit (day_breaks) hängt am Tag, nicht am Abschnitt, und bleibt
unverändert. Jede Zusammenführung steht im Änderungsprotokoll.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from . import audit
from .config import TZ
from .timeutil import from_db, now_utc, to_db, to_local_str

MAX_HOURS = 24


def _minute(dt: datetime) -> datetime:
    return dt.replace(second=0, microsecond=0)


def _view(row) -> dict:
    return {"beginn": to_local_str(from_db(row["start_utc"])),
            "ende": to_local_str(from_db(row["end_utc"])),
            "notiz": row["note"]}


def _span(row) -> str:
    s = to_local_str(from_db(row["start_utc"]))[11:]
    e = to_local_str(from_db(row["end_utc"]))
    text = f"{s} bis {e[11:] if e else 'läuft noch'}"
    return f"{text} ({row['note']})" if row["note"] else text


def _locked(c: sqlite3.Connection, *dts: datetime | None) -> bool:
    for dt in dts:
        if dt is not None and c.execute("SELECT 1 FROM period_locks WHERE month = ?",
                                        (dt.astimezone(TZ).strftime("%Y-%m"),)).fetchone():
            return True
    return False


def _can_merge(c: sqlite3.Connection, first, second) -> bool:
    """first endet in der Minute, in der second beginnt."""
    start = from_db(first["start_utc"])
    end = from_db(second["end_utc"])
    if start.astimezone(TZ).date() != from_db(second["start_utc"]).astimezone(TZ).date():
        return False
    if end is not None and end.astimezone(TZ).date() != start.astimezone(TZ).date():
        return False
    if (end or now_utc()) - start > timedelta(hours=MAX_HOURS):
        return False
    return not _locked(c, start, from_db(first["end_utc"]), from_db(second["start_utc"]), end)


def _neighbour(c: sqlite3.Connection, row, before: bool):
    """Abschnitt derselben Person, der minutengleich vor (before) bzw. nach row anschließt."""
    if before:
        t = _minute(from_db(row["start_utc"]))
        cands = c.execute(
            """SELECT * FROM time_entries WHERE user_id = ? AND deleted_at IS NULL AND id != ?
               AND end_utc IS NOT NULL AND end_utc != start_utc
               AND end_utc >= ? AND end_utc < ? ORDER BY start_utc""",
            (row["user_id"], row["id"], to_db(t), to_db(t + timedelta(minutes=1)))).fetchall()
    else:
        if row["end_utc"] is None:
            return None
        t = _minute(from_db(row["end_utc"]))
        cands = c.execute(
            """SELECT * FROM time_entries WHERE user_id = ? AND deleted_at IS NULL AND id != ?
               AND (end_utc IS NULL OR end_utc != start_utc)
               AND start_utc >= ? AND start_utc < ? ORDER BY start_utc""",
            (row["user_id"], row["id"], to_db(t), to_db(t + timedelta(minutes=1)))).fetchall()
    return cands[0] if cands else None


def _join(c: sqlite3.Connection, first, second, *, actor_id: int | None,
          reason: str) -> sqlite3.Row:
    """second in first aufgehen lassen; first bleibt (mit seiner Nummer) bestehen."""
    now = to_db(now_utc())
    notes = [n for n in (first["note"], second["note"]) if n and n.strip()]
    note = "; ".join(dict.fromkeys(notes)) or None
    # Erst den späteren Abschnitt entfernen: Läuft er noch, darf es kurzzeitig nicht zwei
    # laufende Abschnitte geben.
    c.execute("UPDATE time_entries SET deleted_at = ?, updated_at = ? WHERE id = ?",
              (now, now, second["id"]))
    c.execute("UPDATE time_entries SET end_utc = ?, note = ?, updated_at = ? WHERE id = ?",
              (second["end_utc"], note, now, first["id"]))
    merged = c.execute("SELECT * FROM time_entries WHERE id = ?", (first["id"],)).fetchone()
    old = _view(first)
    old["angrenzend"] = _span(second)
    audit.log(c, actor_id=actor_id, target_user_id=first["user_id"], entity="zeiteintrag",
              entity_id=first["id"], action="zusammengefuehrt", old=old, new=_view(merged),
              reason=reason)
    return merged


def merge_adjacent(c: sqlite3.Connection, entry_id: int, *, actor_id: int | None,
                   reason: str = "Aneinandergrenzende Abschnitte automatisch zusammengeführt"
                   ) -> sqlite3.Row:
    """Führt den Abschnitt mit allen minutengleich anschließenden Abschnitten zusammen und
    gibt den verbleibenden Abschnitt zurück."""
    row = c.execute("SELECT * FROM time_entries WHERE id = ?", (entry_id,)).fetchone()
    if row["end_utc"] is not None and row["end_utc"] == row["start_utc"]:
        return row                      # Ende fehlt noch
    while True:
        prev = _neighbour(c, row, before=True)
        if prev is not None and _can_merge(c, prev, row):
            row = _join(c, prev, row, actor_id=actor_id, reason=reason)
            continue
        nxt = _neighbour(c, row, before=False)
        if nxt is not None and _can_merge(c, row, nxt):
            row = _join(c, row, nxt, actor_id=actor_id, reason=reason)
            continue
        return row


def merge_all(c: sqlite3.Connection) -> int:
    """Einmalige Bereinigung bestehender Daten (läuft bei jedem Serverstart, ändert aber nur
    etwas, wenn es aneinandergrenzende Abschnitte gibt). Gibt die Zahl der Zusammenführungen
    zurück."""
    count = 0
    ids = [r["id"] for r in c.execute(
        "SELECT id FROM time_entries WHERE deleted_at IS NULL ORDER BY user_id, start_utc")]
    for eid in ids:
        if c.execute("SELECT deleted_at FROM time_entries WHERE id = ?",
                     (eid,)).fetchone()["deleted_at"]:
            continue
        before = c.execute("SELECT COUNT(*) FROM time_entries WHERE deleted_at IS NULL").fetchone()[0]
        merge_adjacent(c, eid, actor_id=None,
                       reason="Bereinigung beim Update: aneinandergrenzende Abschnitte "
                              "zusammengeführt")
        count += before - c.execute(
            "SELECT COUNT(*) FROM time_entries WHERE deleted_at IS NULL").fetchone()[0]
    return count
