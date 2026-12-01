"""Zeitfenster für Korrekturen und Nachträge.

Mitarbeitende dürfen eigene Zeiten nur bis zu einer bestimmten Zahl von Werktagen
rückwirkend nachtragen, ändern oder löschen (Einstellung „korrektur_werktage“,
Standard 3, 0 = unbegrenzt). Werktage sind Montag bis Freitag ohne gesetzliche Feiertage
in NRW. Beispiel bei 3 Werktagen: Am Montag sind Korrekturen ab dem Mittwoch der
Vorwoche möglich (Mi, Do, Fr, Wochenende, Mo).

Annahme: Partner und Verwaltung sind davon ausgenommen und dürfen weiterhin unbegrenzt
korrigieren (die Verwaltung auch für andere Personen).
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta

from fastapi import HTTPException

from .config import TZ
from .db import get_setting
from .holidays import nrw_holidays
from .timeutil import local_today

DEFAULT_WORKDAYS = 3


def workdays_setting(c: sqlite3.Connection) -> int:
    try:
        return max(0, int(get_setting(c, "korrektur_werktage") or DEFAULT_WORKDAYS))
    except ValueError:
        return DEFAULT_WORKDAYS


def is_workday(d: date) -> bool:
    return d.weekday() < 5 and d not in nrw_holidays(d.year)


def earliest_date(workdays: int, today: date | None = None) -> date | None:
    """Frühester Tag, der noch korrigiert werden darf (None = unbegrenzt)."""
    if workdays <= 0:
        return None
    d = today or local_today()
    counted = 0
    while counted < workdays:
        d -= timedelta(days=1)
        if is_workday(d):
            counted += 1
    return d


def earliest_for(c: sqlite3.Connection, user) -> date | None:
    if user.is_partner or user.is_admin:
        return None
    return earliest_date(workdays_setting(c))


def check(c: sqlite3.Connection, user, *days: date | datetime | None) -> None:
    """Fehler 403, wenn einer der Tage vor dem erlaubten Zeitraum liegt."""
    first = earliest_for(c, user)
    if first is None:
        return
    for d in days:
        if d is None:
            continue
        if isinstance(d, datetime):
            d = d.astimezone(TZ).date()
        if d < first:
            raise HTTPException(
                403, f"Zeiten können nur bis zum {first.strftime('%d.%m.%Y')} rückwirkend "
                     f"korrigiert werden ({workdays_setting(c)} Werktage). Für ältere Tage "
                     "bitte einen Korrekturantrag an die Partner stellen.")
