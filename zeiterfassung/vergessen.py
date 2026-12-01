"""Vergessenes Ausstempeln und Hinweis auf die Höchstarbeitszeit.

Läuft die Zeiterfassung noch von einem früheren Tag (über 12 Stunden), hat die Person
vermutlich vergessen, Feierabend zu stempeln. Die Stempeluhr zeigt dann beim nächsten
Öffnen einen Hinweis mit einem Vorschlag für das Ende des Vortags und gleich dem Beginn
für heute; beides lässt sich ändern.

Vorschlag für das Ende: Beginn des laufenden Abschnitts + noch fehlende Sollzeit des Tages
(was an dem Tag schon erfasst ist, wird angerechnet) + noch fehlende gesetzliche Pause.
Höchstens 10 Stunden Arbeit am Tag (§ 3 ArbZG), spätestens 23:59 Uhr. Ohne Sollzeit an
dem Tag (z. B. Samstag) werden 30 Minuten vorgeschlagen.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from .calc import LONG_RUNNING, MAX_DAILY, Calculator, required_break
from .config import TZ
from .korrektur import earliest_date, workdays_setting
from .timeutil import day_bounds_utc, from_db, minutes_between, now_utc, to_local_str

WARN_BEFORE_MAX = 30          # Minuten vor der Höchstarbeitszeit vorwarnen
FALLBACK_MINUTES = 30         # Vorschlag ohne Sollzeit


def forgotten_entry(c: sqlite3.Connection, user_id: int, now: datetime | None = None):
    """Laufender Abschnitt, der an einem früheren Tag begann und über 12 h läuft, sonst None."""
    now = now or now_utc()
    row = c.execute("SELECT * FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
                    "AND deleted_at IS NULL", (user_id,)).fetchone()
    if row is None:
        return None
    start = from_db(row["start_utc"])
    if start.astimezone(TZ).date() >= now.astimezone(TZ).date():
        return None
    if minutes_between(start, now) <= LONG_RUNNING:
        return None   # z. B. Arbeit über Mitternacht, die gerade noch läuft
    return row


def suggestion(c: sqlite3.Connection, user_id: int, row, now: datetime | None = None) -> dict:
    """Vorschlag für Ende und Pause des vergessenen Abschnitts."""
    now = now or now_utc()
    start = from_db(row["start_utc"])
    day = start.astimezone(TZ).date()
    _, hi = day_bounds_utc(day)
    # Tag so berechnen, als wäre der laufende Abschnitt gerade erst begonnen worden:
    # dann zählt nur, was vorher an dem Tag schon erfasst war.
    d = Calculator(c, user_id, now=start).days(day, day)[0]
    remaining = max(0, d.target - d.net) if d.target else FALLBACK_MINUTES
    remaining = max(1, min(remaining, MAX_DAILY - d.worked))
    total = d.worked + remaining
    pause = max(0, required_break(total) - d.qualifying_breaks)
    end = start + timedelta(minutes=remaining + pause)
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
        "soll": d.target,
        "bereits_erfasst": d.net,
        "ausserhalb_frist": first is not None and day < first,
    }


def max_hours_info(today_net: int) -> dict:
    """Hinweis, wenn die Arbeitszeit heute an die 10 Stunden heranreicht."""
    warn_from = MAX_DAILY - WARN_BEFORE_MAX
    hint = None
    if today_net >= MAX_DAILY:
        hint = ("Sie haben heute 10 Stunden gearbeitet – das ist die gesetzliche "
                "Höchstarbeitszeit (§ 3 ArbZG). Bitte jetzt Feierabend machen.")
    elif today_net >= warn_from:
        hint = (f"Noch {MAX_DAILY - today_net} Minuten bis zur Höchstarbeitszeit von "
                "10 Stunden (§ 3 ArbZG).")
    return {"grenze": MAX_DAILY, "warnung_ab": warn_from, "heute": today_net, "hinweis": hint}


def status_extras(c: sqlite3.Connection, user_id: int, status: dict) -> dict:
    """Ergänzt den Stempeluhr-Status um "vergessen" und "hoechstarbeitszeit"."""
    now = now_utc()
    row = forgotten_entry(c, user_id, now)
    status["vergessen"] = suggestion(c, user_id, row, now) if row is not None else None
    # Ein vergessener Abschnitt würde heute bis jetzt zählen – dann keine Warnung
    net = 0 if row is not None else status["today"]["net"]
    status["hoechstarbeitszeit"] = max_hours_info(net)
    return status

