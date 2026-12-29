"""Schulferien in Nordrhein-Westfalen, mitgeliefert (Wunsch Alexander 29.12.2026).

Der Server hat keinen Internetzugang, deshalb stehen die Termine hier. Quelle: Ordnung der Ferien
für die Schuljahre 2024/2025 bis 2029/2030, BASS 12-65 Nr. 1 (https://bass.schule.nrw/19662.htm und
https://bass.schule.nrw/191.htm), abgerufen am 29.12.2026. Jeweils erster und letzter Ferientag.
Bewegliche Ferientage legt jede Schule selbst fest; sie werden bei Bedarf von Hand eingetragen.

Weitere Schuljahre: unten anhängen. Beim nächsten Start trägt `add_missing` sie ein.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from . import audit
from .timeutil import local_today

NRW = [
    ("Weihnachtsferien 2026/27", "2026-12-23", "2027-01-06"),
    ("Osterferien 2027", "2027-03-22", "2027-04-03"),
    ("Pfingstferien 2027", "2027-05-18", "2027-05-18"),
    ("Sommerferien 2027", "2027-07-19", "2027-08-31"),
    ("Herbstferien 2027", "2027-10-23", "2027-11-06"),
    ("Weihnachtsferien 2027/28", "2027-12-24", "2028-01-08"),
    ("Osterferien 2028", "2028-04-10", "2028-04-22"),
    ("Sommerferien 2028", "2028-07-10", "2028-08-22"),
    ("Herbstferien 2028", "2028-10-23", "2028-11-04"),
    ("Weihnachtsferien 2028/29", "2028-12-21", "2029-01-05"),
    ("Osterferien 2029", "2029-03-26", "2029-04-07"),
    ("Pfingstferien 2029", "2029-05-22", "2029-05-22"),
    ("Sommerferien 2029", "2029-07-02", "2029-08-14"),
    ("Herbstferien 2029", "2029-10-15", "2029-10-27"),
    ("Weihnachtsferien 2029/30", "2029-12-20", "2030-01-04"),
    ("Osterferien 2030", "2030-04-15", "2030-04-27"),
]
LAST = NRW[-1][2]


def _uncovered(start: date, end: date, taken: list[tuple[date, date]]) -> list[tuple[date, date]]:
    """Teile von start–end, die noch in keinem eingetragenen Zeitraum liegen."""
    out, cur = [], start
    for s, e in sorted(taken):
        if e < cur or s > end:
            continue
        if s > cur:
            out.append((cur, s - timedelta(days=1)))
        cur = max(cur, e + timedelta(days=1))
    if cur <= end:
        out.append((cur, end))
    return out


def add_missing(conn: sqlite3.Connection, today: date | None = None) -> int:
    """Laufende und kommende NRW-Ferien eintragen, jede nur ein einziges Mal: Wer sie ändert oder
    entfernt, bekommt sie beim nächsten Start nicht wieder. Von Hand eingetragene Zeiträume gehen
    vor – decken sie wenigstens die Hälfte der Ferien ab, bleiben sie, wie sie sind, sonst kommen
    nur die fehlenden Tage dazu. Abgeschlossene Monate bleiben unberührt."""
    today = today or local_today()
    done = {r[0] for r in conn.execute("SELECT name FROM school_holidays_auto")}
    lock = conn.execute("SELECT MAX(month) FROM period_locks").fetchone()[0]
    count = 0
    for name, s, e in NRW:
        if name in done or e < today.isoformat():
            continue
        start, end = date.fromisoformat(s), date.fromisoformat(e)
        if lock and s[:7] <= lock:
            y, m = map(int, lock.split("-"))
            start = date(y + m // 12, m % 12 + 1, 1)
        taken = [(date.fromisoformat(r["start_date"]), date.fromisoformat(r["end_date"]))
                 for r in conn.execute("SELECT * FROM school_holidays WHERE start_date <= ? "
                                       "AND end_date >= ?", (e, s))]
        free = _uncovered(start, end, taken) if start <= end else []
        if taken and sum((b - a).days + 1 for a, b in free) * 2 <= (end - start).days + 1:
            free = []
        for a, b in free:
            fid = conn.execute(
                "INSERT INTO school_holidays (name, start_date, end_date, source) VALUES (?, ?, ?, 'nrw')",
                (name, a.isoformat(), b.isoformat())).lastrowid
            audit.log(conn, actor_id=None, target_user_id=None, entity="schulferien", entity_id=fid,
                      action="angelegt", new={"name": name, "von": a.isoformat(), "bis": b.isoformat()},
                      reason="automatisch aus der Ferienordnung NRW")
            count += 1
        conn.execute("INSERT INTO school_holidays_auto (name) VALUES (?)", (name,))
    return count
