"""Vergessenes Ausstempeln.

Bei der Kanzlei arbeitet niemand über Mitternacht. Läuft die Zeiterfassung noch von einem
früheren Tag, wurde also das Ausstempeln vergessen. Dann gilt:

* Der Abschnitt zählt nicht weiter (weder am Vortag über das Tagesende hinaus noch heute).
* Der neue Tag beginnt ganz normal mit dem Einstempeln (Stempeluhr oder Tray-Programm).
  Dabei wird der alte Abschnitt mit „Ende fehlt“ abgeschlossen (Ende = Beginn, 0 Minuten).
* Die Person muss nur noch angeben, wann sie am Vortag aufgehört hat. Die Stempeluhr fragt
  danach, solange das Ende fehlt.

Vorschlag für das Ende: Beginn des Abschnitts + noch fehlende Sollzeit des Tages (was an dem
Tag schon erfasst ist, wird angerechnet) + noch fehlende Mindestpause, höchstens 10 Stunden
Arbeit am Tag, spätestens 23:59 Uhr. Ohne Sollzeit an dem Tag (z. B. Samstag) werden
30 Minuten vorgeschlagen. Hat die Person an dem Wochentag feste Arbeitszeiten, wird deren Ende
(und die geplante Pause) vorgeschlagen.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from . import audit
from .calc import MAX_DAILY, Calculator, required_break
from .config import TZ
from .korrektur import earliest_date, workdays_setting
from .timeutil import (day_bounds_utc, from_db, minutes_between, now_utc, parse_local, to_db,
                       to_local_str)
from .vacation import Person

FALLBACK_MINUTES = 30         # Vorschlag ohne Sollzeit


def forgotten_entry(c: sqlite3.Connection, user_id: int, now: datetime | None = None):
    """Ältester Abschnitt, dessen Ende fehlt, sonst None.

    Das ist entweder ein noch laufender Abschnitt, der an einem früheren Tag begann, oder ein
    beim Einstempeln am Folgetag ohne Ende abgeschlossener Abschnitt (Ende = Beginn)."""
    now = now or now_utc()
    lo_today, _ = day_bounds_utc(now.astimezone(TZ).date())
    return c.execute(
        """SELECT * FROM time_entries WHERE user_id = ? AND deleted_at IS NULL
             AND ((end_utc IS NULL AND start_utc < ?) OR end_utc = start_utc)
           ORDER BY start_utc LIMIT 1""", (user_id, to_db(lo_today))).fetchone()


def close_open_from_earlier_day(c: sqlite3.Connection, user_id: int, actor_id: int,
                                now: datetime | None = None) -> None:
    """Beim Einstempeln: Läuft noch ein Abschnitt vom Vortag, wird er mit „Ende fehlt“
    abgeschlossen, damit der neue Tag frisch beginnen kann."""
    now = now or now_utc()
    lo_today, _ = day_bounds_utc(now.astimezone(TZ).date())
    row = c.execute("SELECT * FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
                    "AND deleted_at IS NULL AND start_utc < ?",
                    (user_id, to_db(lo_today))).fetchone()
    if row is None:
        return
    c.execute("UPDATE time_entries SET end_utc = start_utc, updated_at = ? WHERE id = ?",
              (to_db(now), row["id"]))
    start = to_local_str(from_db(row["start_utc"]))
    audit.log(c, actor_id=actor_id, target_user_id=user_id, entity="zeiteintrag",
              entity_id=row["id"], action="geaendert",
              old={"beginn": start, "ende": None}, new={"beginn": start, "ende": "fehlt"},
              reason="Ausstempeln vergessen – neuer Tag eingestempelt, Ende fehlt noch")


def suggestion(c: sqlite3.Connection, user_id: int, row, now: datetime | None = None) -> dict:
    """Vorschlag für Ende und Pause des Abschnitts ohne Ende."""
    now = now or now_utc()
    start = from_db(row["start_utc"])
    day = start.astimezone(TZ).date()
    _, hi = day_bounds_utc(day)
    # Tag so berechnen, als wäre der Abschnitt gerade erst begonnen worden:
    # dann zählt nur, was vorher an dem Tag schon erfasst war.
    d = Calculator(c, user_id, now=start).days(day, day)[0]
    remaining = max(0, d.target - d.net) if d.target else FALLBACK_MINUTES
    remaining = max(1, min(remaining, MAX_DAILY - d.worked))
    total = d.worked + remaining
    pause = max(0, required_break(total) - d.qualifying_breaks)
    end = start + timedelta(minutes=remaining + pause)
    # Feste Arbeitszeit an dem Tag: deren Ende vorschlagen
    fixed = Person(c, user_id).fixed_time(day)
    if fixed:
        fixed_end = parse_local(f"{day.isoformat()}T{fixed['bis']}")
        if fixed_end > start:
            end = fixed_end
            pause = min(max(0, (fixed.get("pause") or 0) - d.qualifying_breaks),
                        max(0, minutes_between(start, end) - 1))
    latest = min(hi - timedelta(minutes=1), now)
    if end > latest:
        end = max(latest, start + timedelta(minutes=1))
        pause = min(pause, max(0, minutes_between(start, end) - 1))
    first = earliest_date(workdays_setting(c))
    return {
        "entry_id": row["id"],
        "datum": day.isoformat(),
        "beginn": to_local_str(start),
        "ende_vorschlag": to_local_str(end.replace(second=0)),
        "pause_vorschlag": pause,
        # Schon erfasste Pause des Tages (Unterbrechungen ab 15 Min. + Dauer). 0 = Pause
        # nachfragen; leer lassen bedeutet keine Pause.
        "pause_bisher": d.qualifying_breaks,
        "soll": d.target,
        "bereits_erfasst": d.net,
        "ausserhalb_frist": first is not None and day < first,
        # True: heute läuft noch nichts – beim Speichern kann gleich eingestempelt werden
        "noch_offen": row["end_utc"] is None,
    }


def status_extras(c: sqlite3.Connection, user_id: int, status: dict) -> dict:
    """Ergänzt den Stempeluhr-Status um "vergessen"."""
    row = forgotten_entry(c, user_id)
    status["vergessen"] = suggestion(c, user_id, row) if row is not None else None
    return status
