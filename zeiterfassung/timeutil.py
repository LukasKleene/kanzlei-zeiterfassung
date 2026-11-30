"""Umrechnung zwischen gespeicherter UTC-Zeit und deutscher Ortszeit."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from .config import TZ


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_db(dt: datetime) -> str:
    """Aware datetime -> ISO-String in UTC für die Datenbank."""
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def from_db(s: str | None) -> datetime | None:
    if s is None:
        return None
    return datetime.fromisoformat(s)


def parse_local(s: str) -> datetime:
    """'2026-11-30T09:15' (Ortszeit, ohne Zone) -> aware datetime.

    Annahme: In der doppelten Stunde bei Umstellung auf Winterzeit gilt die
    erste (Sommerzeit-)Stunde.
    """
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.replace(microsecond=0)


def to_local_str(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(TZ).replace(tzinfo=None).isoformat(timespec="minutes")


def local_today() -> date:
    return datetime.now(TZ).date()


def day_bounds_utc(d: date) -> tuple[datetime, datetime]:
    """Beginn und Ende eines Ortstages als aware datetimes (berücksichtigt Zeitumstellung)."""
    start = datetime.combine(d, time(0), tzinfo=TZ)
    end = datetime.combine(d + timedelta(days=1), time(0), tzinfo=TZ)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def minutes_between(a: datetime, b: datetime) -> int:
    return int((b - a).total_seconds() // 60)
