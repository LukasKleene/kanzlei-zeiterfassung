"""Berechnung von Tageswerten, ArbZG-Hinweisen und Überstundenkonto.

Begriffe:
  Soll       – Sollzeit des Tages laut gültigem Sollzeit-Modell (0 an Feiertagen)
  Ist        – Summe der Arbeitsabschnitte des Tages
  Pause      – Lücken zwischen den Abschnitten eines Tages plus eine ohne Uhrzeit
               eingetragene Pausendauer (wird von der Arbeitszeit abgezogen)
  Gutschrift – Sollzeit, die bei Abwesenheit (Urlaub, Krankheit …) als gearbeitet gilt
  Differenz  – Ist (abzüglich Pausendauer, ggf. fehlender Pause) + Gutschrift − Soll
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .db import get_setting
from .holidays import holiday_name
from .timeutil import day_bounds_utc, from_db, local_today, minutes_between, now_utc, to_local_str

WEEKDAY_COLS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_NAMES = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

# Arbeitszeitgesetz (ArbZG)
MIN_BREAK_SEGMENT = 15        # § 4: Pausenabschnitte zählen erst ab 15 Minuten
MAX_DAILY = 10 * 60           # § 3: höchstens 10 Stunden
MAX_BLOCK = 6 * 60            # § 4: nicht länger als 6 Stunden ohne Pause
MIN_REST = 11 * 60            # § 5: 11 Stunden Ruhezeit
LONG_RUNNING = 12 * 60        # Hinweis "Ausstempeln vergessen?"


def required_break(worked: int) -> int:
    """§ 4 ArbZG: mehr als 6 h -> 30 min, mehr als 9 h -> 45 min."""
    if worked > 9 * 60:
        return 45
    if worked > 6 * 60:
        return 30
    return 0


def _gap(end: datetime, start: datetime) -> int:
    """Länge einer Unterbrechung in Minuten, so wie sie angezeigt wird (ohne Sekunden):
    Pause von 12:00:40 bis 12:15:10 wird als 12:00–12:15 angezeigt und zählt 15 Minuten."""
    return minutes_between(end.replace(second=0, microsecond=0),
                           start.replace(second=0, microsecond=0))


def _fmt(m: int) -> str:
    sign = "-" if m < 0 else ""
    m = abs(m)
    return f"{sign}{m // 60}:{m % 60:02d}"


@dataclass
class Interval:
    start: datetime
    end: datetime
    entry_id: int
    running: bool


@dataclass
class DayResult:
    date: date
    target: int = 0
    holiday: str | None = None
    special: str | None = None
    absence: dict | None = None
    credited: int = 0
    worked: int = 0
    breaks: int = 0              # Lücken + Pausendauer
    break_duration: int = 0      # ohne Uhrzeit eingetragene Pause (Minuten)
    qualifying_breaks: int = 0
    required_break: int = 0
    missing_break: int = 0
    deducted: int = 0
    net: int = 0
    diff: int = 0
    counts: bool = True          # zählt fürs Überstundenkonto
    running: bool = False
    first_start: datetime | None = None
    last_end: datetime | None = None
    hints: list[str] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "date": self.date.isoformat(),
            "weekday": WEEKDAY_NAMES[self.date.weekday()],
            "target": self.target,
            "holiday": self.holiday,
            "special": self.special,
            "absence": self.absence,
            "credited": self.credited,
            "worked": self.worked,
            "breaks": self.breaks,
            "break_duration": self.break_duration,
            "required_break": self.required_break,
            "missing_break": self.missing_break,
            "deducted": self.deducted,
            "net": self.net,
            "diff": self.diff if self.counts else 0,
            "counts": self.counts,
            "running": self.running,
            "hints": self.hints,
            "entries": self.entries,
        }


class Calculator:
    """Lädt die Daten einer Person einmal und berechnet beliebige Tage."""

    def __init__(self, conn: sqlite3.Connection, user_id: int, now: datetime | None = None):
        self.conn = conn
        self.now = now or now_utc()
        self.user = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if self.user is None:
            raise ValueError("Unbekannte Person")
        self.user_id = user_id
        self.schedules = conn.execute(
            "SELECT * FROM work_schedules WHERE user_id = ? ORDER BY valid_from", (user_id,)
        ).fetchall()
        self.specials = {
            r["date"]: r for r in conn.execute("SELECT * FROM special_days").fetchall()
        }
        self.auto_deduct = get_setting(conn, "pausen_automatisch_abziehen") == "1"
        self._absence_types = {
            r["code"]: r for r in conn.execute("SELECT * FROM absence_types").fetchall()
        }

    # ------------------------------------------------------------- Bausteine
    def schedule_for(self, d: date):
        iso = d.isoformat()
        current = None
        for s in self.schedules:
            if s["valid_from"] <= iso:
                current = s
            else:
                break
        return current

    def _employed(self, d: date) -> bool:
        iso = d.isoformat()
        if self.user["entry_date"] and iso < self.user["entry_date"]:
            return False
        if self.user["exit_date"] and iso > self.user["exit_date"]:
            return False
        return True

    def _load_intervals(self, start: date, end: date) -> list[Interval]:
        """Alle Abschnitte, die den Zeitraum [start, end] berühren."""
        lo, _ = day_bounds_utc(start)
        _, hi = day_bounds_utc(end)
        rows = self.conn.execute(
            """SELECT id, start_utc, end_utc FROM time_entries
               WHERE user_id = ? AND deleted_at IS NULL
                 AND start_utc < ? AND (end_utc IS NULL OR end_utc > ?)
               ORDER BY start_utc""",
            (self.user_id, hi.isoformat(), (lo - timedelta(days=1)).isoformat()),
        ).fetchall()
        out = []
        for r in rows:
            s = from_db(r["start_utc"])
            e = from_db(r["end_utc"])
            running = e is None
            if running:
                e = max(self.now, s)
            out.append(Interval(s, e, r["id"], running))
        return out

    def _absences(self, start: date, end: date) -> list[sqlite3.Row]:
        return self.conn.execute(
            """SELECT * FROM absences WHERE user_id = ? AND status = 'genehmigt'
               AND start_date <= ? AND end_date >= ?""",
            (self.user_id, end.isoformat(), start.isoformat()),
        ).fetchall()

    # ------------------------------------------------------------ Berechnung
    def _day_breaks(self, start: date, end: date) -> dict[str, int]:
        rows = self.conn.execute(
            "SELECT date, minutes FROM day_breaks WHERE user_id = ? AND date BETWEEN ? AND ?",
            (self.user_id, start.isoformat(), end.isoformat()),
        ).fetchall()
        return {r["date"]: r["minutes"] for r in rows}

    def days(self, start: date, end: date) -> list[DayResult]:
        intervals = self._load_intervals(start - timedelta(days=1), end)
        absences = self._absences(start, end)
        day_breaks = self._day_breaks(start, end)
        results = []
        d = start
        while d <= end:
            results.append(self._day(d, intervals, absences, day_breaks.get(d.isoformat(), 0)))
            d += timedelta(days=1)
        return results

    @staticmethod
    def _rest_before(lo: datetime, hi: datetime, intervals: list[Interval]):
        """Ende der letzten Arbeit, die vor diesem Tag begann, und erster Beginn an diesem Tag
        (ungekürzt, damit Arbeit über Mitternacht richtig zählt)."""
        prev_ends = [iv.end for iv in intervals if iv.start < lo]
        starts = [iv.start for iv in intervals if lo <= iv.start < hi]
        if not prev_ends or not starts:
            return None
        return minutes_between(max(prev_ends), min(starts))

    def _day(self, d: date, intervals, absences, break_duration: int = 0) -> DayResult:
        r = DayResult(date=d)
        lo, hi = day_bounds_utc(d)
        tracking_start = date.fromisoformat(self.user["tracking_start"])
        r.counts = self._employed(d) and d >= tracking_start

        # Soll
        sched = self.schedule_for(d)
        base = sched[WEEKDAY_COLS[d.weekday()]] if (sched and self._employed(d)) else 0
        r.holiday = holiday_name(d)
        factor = 1.0
        if r.holiday:
            factor = 0.0
        sp = self.specials.get(d.isoformat())
        if sp is not None:
            r.special = sp["name"]
            factor = min(factor, sp["target_factor"])
        r.target = round(base * factor)

        # Genehmigte Abwesenheiten. Krankheit geht vor (Krankheit im Urlaub, § 9 BUrlG);
        # zwei halbe Tage (z. B. vormittags Urlaub, nachmittags krank) ergänzen sich.
        iso = d.isoformat()
        todays = sorted((a for a in absences if a["start_date"] <= iso <= a["end_date"]),
                        key=lambda a: (a["type_code"] != "krank", a["id"]))
        covered = 0.0
        for a in todays:
            frac = 0.5 if ((a["start_half"] and iso == a["start_date"]) or
                           (a["end_half"] and iso == a["end_date"])) else 1.0
            frac = min(frac, 1.0 - covered)
            if frac <= 0:
                break
            covered += frac
            t = self._absence_types.get(a["type_code"])
            if r.absence is None:
                r.absence = {"type": a["type_code"], "label": t["label"] if t else a["type_code"],
                             "fraction": frac}
            else:
                r.absence["label"] += " / " + (t["label"] if t else a["type_code"])
                r.absence["fraction"] = covered
            if t is not None and t["credits_target"]:
                r.credited += round(r.target * frac)
        r.credited = min(r.credited, r.target)

        # Ist und Pausen
        parts = []
        for iv in intervals:
            s, e = max(iv.start, lo), min(iv.end, hi)
            # laufender Abschnitt, der gerade erst begonnen hat, soll trotzdem sichtbar sein
            if e > s or (iv.running and lo <= iv.start < hi):
                parts.append((s, e, iv))
        parts.sort(key=lambda p: p[0])
        for s, e, iv in parts:
            r.entries.append({
                "id": iv.entry_id,
                "start": to_local_str(iv.start),
                "end": None if iv.running else to_local_str(iv.end),
                "running": iv.running,
            })
            if iv.running:
                r.running = True
        # Überlappungen sicherheitshalber zusammenführen
        merged: list[list[datetime]] = []
        for s, e, _ in parts:
            if merged and s <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        # worked = Summe der Abschnitte; die Pausendauer ohne Uhrzeit liegt innerhalb davon
        # und wird abgezogen (höchstens so viel, wie an dem Tag erfasst ist).
        gross = sum(minutes_between(s, e) for s, e in merged)
        r.break_duration = min(break_duration, gross)
        r.worked = gross - r.break_duration
        gaps = [_gap(merged[i][1], merged[i + 1][0]) for i in range(len(merged) - 1)]
        r.breaks = sum(gaps) + r.break_duration
        # § 4 ArbZG: Lücken ab 15 Min. plus die eingetragene Pausendauer (Annahme: sie wurde
        # in Abschnitten von mindestens 15 Minuten genommen)
        r.qualifying_breaks = sum(g for g in gaps if g >= MIN_BREAK_SEGMENT) + r.break_duration
        if merged:
            r.first_start, r.last_end = merged[0][0], merged[-1][1]

        # ArbZG
        r.required_break = required_break(r.worked)
        r.missing_break = max(0, r.required_break - r.qualifying_breaks)
        if r.missing_break and self.auto_deduct:
            threshold = 9 * 60 if r.required_break == 45 else 6 * 60
            r.deducted = max(0, min(r.missing_break, r.worked - threshold))
        r.net = r.worked - r.deducted
        r.diff = r.net + r.credited - r.target
        self._hints(r, merged, self._rest_before(lo, hi, intervals))
        if break_duration > r.break_duration and not r.running:
            r.hints.append(f"Eingetragene Pause ({_fmt(break_duration)} h) ist länger als die "
                           f"erfasste Zeit des Tages.")
        return r

    def _hints(self, r: DayResult, merged, rest: int | None) -> None:
        if r.missing_break:
            txt = (f"Gesetzliche Pause (§ 4 ArbZG): {r.required_break} Min. nötig, "
                   f"erfasst {r.qualifying_breaks} Min.")
            if r.deducted:
                txt += f" – {r.deducted} Min. automatisch abgezogen."
            r.hints.append(txt)
        if r.worked > MAX_DAILY:
            r.hints.append(f"Mehr als 10 Stunden gearbeitet ({_fmt(r.worked)} h, § 3 ArbZG).")
        # Blöcke ohne ausreichende Pause (Lücken < 15 Min. zählen nicht als Pause).
        # Bei einer Pause ohne Uhrzeit ist unbekannt, wann sie lag – dann kein Hinweis.
        block_start = None
        for i, (s, e) in enumerate([] if r.break_duration >= MIN_BREAK_SEGMENT else merged):
            if block_start is None:
                block_start = s
            nxt = merged[i + 1][0] if i + 1 < len(merged) else None
            if nxt is None or _gap(e, nxt) >= MIN_BREAK_SEGMENT:
                if minutes_between(block_start, e) > MAX_BLOCK:
                    r.hints.append("Mehr als 6 Stunden am Stück ohne Pause (§ 4 ArbZG).")
                    break
                block_start = None
        if rest is not None:
            if 0 < rest < MIN_REST:
                r.hints.append(f"Ruhezeit seit letztem Arbeitsende nur {_fmt(rest)} h "
                               f"(11 h nach § 5 ArbZG).")
        if r.worked and (r.holiday or r.date.weekday() == 6):
            r.hints.append("Arbeit an Sonn- oder Feiertag.")
        for e in r.entries:
            if e["running"]:
                start = merged[0][0] if merged else None
                if start and minutes_between(start, self.now) > LONG_RUNNING:
                    r.hints.append("Die Zeiterfassung läuft seit über 12 Stunden – "
                                   "Ausstempeln vergessen?")

    # ------------------------------------------------------- Überstundenkonto
    def balance(self, until: date, bookings_until: date | None = None) -> dict:
        """Saldo aller Tage von Erfassungsbeginn bis einschließlich `until`
        plus Buchungen (Startsaldo, Auszahlung …) bis `bookings_until` (Standard: `until`)."""
        start = date.fromisoformat(self.user["tracking_start"])
        days_total = 0
        if until >= start:
            days_total = sum(r.diff for r in self.days(start, until) if r.counts)
        bookings = self.conn.execute(
            "SELECT COALESCE(SUM(minutes), 0) FROM overtime_bookings WHERE user_id = ? AND date <= ?",
            (self.user_id, (bookings_until or until).isoformat()),
        ).fetchone()[0]
        return {"until": until.isoformat(), "days": days_total, "bookings": bookings,
                "total": days_total + bookings}

    def weeks(self, first: date, last: date, today: date | None = None) -> list[dict]:
        """Wochenabrechnung (Mo–So) für alle Wochen, die [first, last] berühren.

        Es zählt nur die Summe der Woche: Ist (Arbeit + Gutschriften) gegen Wochensoll.
        """
        today = today or local_today()
        start = first - timedelta(days=first.weekday())
        end = last + timedelta(days=6 - last.weekday())
        days = self.days(start, end)
        out = []
        for i in range(0, len(days), 7):
            wk = days[i:i + 7]
            counted = [d for d in wk if d.counts]
            target = sum(d.target for d in counted)
            worked = sum(d.net + d.credited for d in counted if d.date <= today)
            complete = wk[-1].date < today
            started = wk[0].date <= today
            out.append({
                "week": wk[0].date.isocalendar()[1],
                "start": wk[0].date.isoformat(), "end": wk[-1].date.isoformat(),
                "target": target, "worked": worked if started else 0,
                "credited": sum(d.credited for d in counted if d.date <= today),
                "complete": complete, "started": started,
                "diff": worked - target if complete else None,
                "open": max(0, target - worked) if started and not complete else None,
            })
        return out

    def status(self) -> dict:
        """Kompakte Übersicht für Stempeluhr und Tray-Client."""
        today = local_today()
        running = self.conn.execute(
            "SELECT id, start_utc FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
            "AND deleted_at IS NULL", (self.user_id,)
        ).fetchone()
        day = self.days(today, today)[0]
        # Tageswerte bis gestern, Buchungen (z. B. heute eingetragener Startsaldo) bis heute
        bal = self.balance(today - timedelta(days=1), bookings_until=today)
        week = self.weeks(today, today, today)[0]
        last_sunday = today - timedelta(days=today.weekday() + 1)
        bal_week = self.balance(last_sunday, bookings_until=today)
        return {
            "week": week,
            "balance_until_last_week": bal_week["total"],
            "running": running is not None,
            "running_since": to_local_str(from_db(running["start_utc"])) if running else None,
            "today": day.to_dict(),
            "balance_until_yesterday": bal["total"],
            "balance_including_today": bal["total"] + (day.diff if day.counts else 0),
        }


def month_range(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    first = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return first, nxt - timedelta(days=1)
