"""Berechnung von Tageswerten, Pausen und Überstundenkonto.

Begriffe:
  Soll       – Sollzeit des Tages laut gültigem Sollzeit-Modell (0 an Feiertagen)
  Ist        – Summe der Arbeitsabschnitte des Tages
  Pause      – Lücken zwischen den Abschnitten eines Tages plus eine ohne Uhrzeit
               eingetragene Pausendauer (wird von der Arbeitszeit abgezogen)
  Gutschrift – Sollzeit, die bei Abwesenheit (Urlaub, Krankheit …) als gearbeitet gilt
  Abbau      – Sollzeit, die durch Überstundenabbau entfällt: mindert das Soll von Tag, Woche
               und Monat wie Urlaub, geht aber (genau einmal) vom Überstundenkonto ab
  Schule     – Berufsschule laut Ausbildungsplan (ausbildung.py); zählt als Arbeitszeit
  Differenz  – Ist (abzüglich Pausendauer, ggf. fehlender Pause) + Schule + Gutschrift − Soll
               = Beitrag des Tages zum Überstundenkonto (Abbau steckt als Minus darin)
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .ausbildung import SCHULE, Plans
from .config import TZ
from .db import get_setting
from .holidays import holiday_name
from .zeitfenster import DAY, absence_span, fmt_span, hm, is_legacy_half
from .timeutil import day_bounds_utc, from_db, local_today, minutes_between, now_utc, to_local_str

WEEKDAY_COLS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
WEEKDAY_NAMES = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]

# Berechnungsgrundlagen (ArbZG). Hinweistexte dazu zeigt das Programm bewusst nicht mehr an
# (Wunsch der Kanzlei); gerechnet wird weiterhin damit.
MIN_BREAK_SEGMENT = 15        # Pausenabschnitte zählen erst ab 15 Minuten
MAX_DAILY = 10 * 60           # Obergrenze für den Vorschlag bei vergessenem Ausstempeln


def required_break(worked: int) -> int:
    """Mindestpause: mehr als 6 h -> 30 min, mehr als 9 h -> 45 min."""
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
    # Ende fehlt: Abschnitt lief noch von einem früheren Tag (Ausstempeln vergessen) oder
    # wurde beim Einstempeln am nächsten Tag ohne Ende abgeschlossen (Ende = Beginn).
    missing_end: bool = False


@dataclass
class DayResult:
    date: date
    target: int = 0
    holiday: str | None = None
    special: str | None = None
    absence: dict | None = None
    credited: int = 0
    reduced: int = 0             # Überstundenabbau: mindert das Soll, kostet Überstunden
    worked: int = 0
    breaks: int = 0              # Lücken + Pausendauer
    break_duration: int = 0      # ohne Uhrzeit eingetragene Pause (Minuten)
    qualifying_breaks: int = 0
    required_break: int = 0
    missing_break: int = 0
    deducted: int = 0
    school: int = 0              # Berufsschule (zählt als Arbeitszeit, in net enthalten)
    net: int = 0
    diff: int = 0
    counts: bool = True          # zählt fürs Überstundenkonto
    employed: bool = True        # zwischen Eintritt und Austritt (zählt für Soll/Ist-Summen)
    # Überstunden des Tages gegen das Tagessoll und Summe seit Montag, siehe mark_day_diffs
    # (None = nicht auswertbar: künftiger Tag, nicht beschäftigt, Ende fehlt)
    day_diff: int | None = None
    week_diff: int | None = None
    running: bool = False
    missing_end: bool = False
    first_start: datetime | None = None
    last_end: datetime | None = None
    hints: list[str] = field(default_factory=list)
    entries: list[dict] = field(default_factory=list)
    # Unterbrechungen zwischen den Abschnitten (Pause … Weiterarbeiten), automatisch berechnet
    pauses: list[dict] = field(default_factory=list)

    @property
    def due(self) -> int:
        """Zu arbeitendes Soll: gemindert um Urlaub, Krankheit u. Ä. und Überstundenabbau."""
        return self.target - self.credited - self.reduced

    def to_dict(self) -> dict:
        return {
            "date": self.date.isoformat(),
            "weekday": WEEKDAY_NAMES[self.date.weekday()],
            "target": self.target,
            "holiday": self.holiday,
            "special": self.special,
            "absence": self.absence,
            "credited": self.credited,
            "reduced": self.reduced,
            "worked": self.worked,
            "breaks": self.breaks,
            "break_duration": self.break_duration,
            "required_break": self.required_break,
            "missing_break": self.missing_break,
            "deducted": self.deducted,
            "school": self.school,
            "net": self.net,
            "diff": self.diff if self.counts else 0,
            "counts": self.counts,
            "due": self.due if self.employed else 0,
            "day_diff": self.day_diff,
            "week_diff": self.week_diff,
            "running": self.running,
            "missing_end": self.missing_end,
            "hints": self.hints,
            "entries": self.entries,
            "pauses": self.pauses,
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
        self.plans = Plans(conn, user_id)      # Auszubildende: Schule, Ferien, langer Tag
        # Überstundenkonto automatisch ab der ersten Zeiteintragung (None = noch keine Eintragung)
        self.auto_start = bool(self.user["tracking_auto"])
        self.first_entry = first_entry_date(conn, user_id) if self.auto_start else None
        self.specials = {
            r["date"]: r for r in conn.execute("SELECT * FROM special_days").fetchall()
        }
        self.auto_deduct = get_setting(conn, "pausen_automatisch_abziehen") == "1"
        self._absence_types = {
            r["code"]: r for r in conn.execute("SELECT * FROM absence_types").fetchall()
        }

    # ------------------------------------------------------------- Bausteine
    def plan_day(self, d: date, long: bool | None = None):
        """Tag laut Ausbildungsplan (ausbildung.PlanDay) oder None, wenn keiner gilt. Ein
        Sollzeit-Modell, das nach dem Personenplan beginnt, beendet ihn."""
        pr = self.plans.pair(d)
        if pr is None:
            return None
        iso = d.isoformat()
        if any(pr[1]["valid_from"] < s["valid_from"] <= iso for s in self.schedules):
            return None
        return self.plans.day(d, long=long)

    def at_school(self, d: date) -> bool:
        """Ganzer Berufsschultag: nicht in der Kanzlei (außer in den Schulferien)."""
        p = self.plan_day(d) if self.plans.persons else None
        return bool(p and p.kind == SCHULE)

    def school_minutes(self, d: date) -> int:
        """Berufsschule am Tag d, die als Arbeitszeit zählt (nicht an Feiertagen)."""
        p = self.plan_day(d) if self.plans.persons else None
        if not p or not p.school or holiday_name(d):
            return 0
        sp = self.specials.get(d.isoformat())
        return round(p.school * (sp["target_factor"] if sp is not None else 1))

    def absence_cost(self, d: date, fraction: float) -> int:
        """Stunden, die eine Abwesenheit ohne Gutschrift (Überstundenabbau) vom Konto kostet.
        Die Berufsschule des Tages findet trotzdem statt und zählt weiter."""
        base = self.day_base(d)
        return min(round(fraction * base), max(0, base - self.school_minutes(d)))

    def schedule_for(self, d: date):
        """Sollzeit am Tag d: Ausbildungsplan, sonst Sollzeit-Modell (siehe _model_for)."""
        base = self._model_for(d)
        if not self.plans.persons:
            return base
        if self.plan_day(d) is not None:
            return self.plans.schedule(d, base)
        first = self.plans.first()
        if base is None and first and week_start(first) <= d < first:
            return self.plans.schedule(d, None, first)
        return base

    def _model_for(self, d: date):
        """Gültiges Sollzeit-Modell am Tag d. Wechselt das Modell mitten in der Woche (andere
        Stunden), zählt die Woche anteilig: Tage davor nach dem alten Modell. Gab es vorher gar
        kein Modell, gilt das erste für die ganze Woche, in der es beginnt
        (Wunsch Alexander 11.12.2026)."""
        iso = d.isoformat()
        current = None
        for s in self.schedules:
            if s["valid_from"] <= iso:
                current = s
            else:
                break
        if current is None and self.schedules:
            first = self.schedules[0]
            if week_start(date.fromisoformat(first["valid_from"])) <= d:
                current = first
        return current

    @staticmethod
    def has_fixed_days(sched) -> bool:
        """Feste Arbeitstage: feste Uhrzeiten eingetragen oder eine eigene Verteilung auf die
        Tage (nicht die gleichmäßige 1/5-Verteilung des Wochensolls auf Mo–Fr)."""
        if sched is None:
            return False
        if "fixed_times" in sched.keys() and sched["fixed_times"] and sched["fixed_times"] != "{}":
            return True
        vals = [int(sched[c] or 0) for c in WEEKDAY_COLS]
        weekly = sum(vals)
        base, rest = divmod(weekly, 5)
        even = [base + (1 if i < rest else 0) for i in range(5)] + [0, 0]
        return vals != even

    def account_start(self) -> date:
        """Erster Tag, der ins Überstundenkonto zählt: Montag der Woche des Stichtags.
        Abgerechnet wird je ganze Woche; der Startsaldo ist der Stand vor diesem Montag.

        Beginnt das Konto automatisch mit der ersten Zeiteintragung, zählt es genau ab diesem
        Tag: Wer am Mittwoch anfängt einzutragen, hat Montag und Dienstag schon gearbeitet und
        bekommt dafür keine Minusstunden (Wunsch Alexander 23.12.2026). Ohne Eintragung hat das
        Konto noch nicht begonnen."""
        if self.auto_start:
            return self.first_entry or date.max
        return week_start(date.fromisoformat(self.user["tracking_start"]))

    def account_schedule(self, d: date):
        """Sollzeit-Modell für die Abrechnung. Wurden bei automatischem Beginn Zeiten vor dem
        ersten Modell nachgetragen, gilt das erste Modell ab der ersten Eintragung – sonst
        wären diese Tage mangels Soll komplett Überstunden."""
        sched = self.schedule_for(d)
        if sched is None and self.schedules and self.first_entry and d >= self.first_entry:
            return self.schedules[0]
        first = self.plans.first() if sched is None and self.first_entry else None
        if first and self.first_entry <= d < first:
            return self.plans.schedule(d, None, first)
        return sched

    def fixed_window(self, d: date) -> tuple[int, int] | None:
        """Feste Arbeitszeit am Tag d (von, bis) in Minuten seit Mitternacht oder None."""
        sched = self.schedule_for(d)
        if sched is None or "fixed_times" not in sched.keys() or not sched["fixed_times"]:
            return None
        try:
            ft = json.loads(sched["fixed_times"]).get(WEEKDAY_COLS[d.weekday()])
        except ValueError:
            return None
        if not ft:
            return None
        return hm(ft["von"]), hm(ft["bis"])

    def day_base(self, d: date) -> int:
        """Sollminuten des Wochentags laut Modell (ohne Feiertag/Sondertag)."""
        sched = self.schedule_for(d) or (self.schedules[0] if self.schedules else None)
        return int(sched[WEEKDAY_COLS[d.weekday()]] or 0) if sched else 0

    def work_window(self, d: date) -> tuple[int, int]:
        """Arbeitszeit des Tages: feste Zeiten oder – ohne feste Zeiten – angenommen ab dem
        üblichen Arbeitsbeginn (Einstellung „standard_arbeitsbeginn“) für die Sollzeit des
        Tages plus Mindestpause. Nur für stundenweise Abwesenheiten mit offenem Ende."""
        fixed = self.fixed_window(d)
        if fixed:
            return fixed
        start = hm(get_setting(self.conn, "standard_arbeitsbeginn") or "08:00") or 480
        base = self.day_base(d)
        return start, min(24 * 60, start + base + required_break(base))

    def absence_minutes(self, a, d: date) -> int | None:
        """Abwesende Minuten am Tag d bei stundenweiser Abwesenheit (höchstens die Sollzeit
        des Tages); None = ganzer Tag bzw. alter „halber Tag“ (siehe absence_fraction)."""
        span = absence_span(a, d)
        if span is None:
            return 0
        if span == DAY:
            return None
        base = self.day_base(d)
        s, e = span
        fixed = self.fixed_window(d)
        if fixed:
            s, e = max(s, fixed[0]), min(e, fixed[1])
        else:
            w = self.work_window(d)
            if s == 0:
                s = w[0]
            if e == DAY[1]:
                e = w[1]
        return max(0, min(e - s, base))

    def absence_fraction(self, a, d: date) -> float:
        """Anteil des Tages, an dem die Person abwesend ist (1 = ganzer Tag)."""
        if is_legacy_half(a, d):
            return 0.5
        m = self.absence_minutes(a, d)
        if m is None:
            return 1.0
        base = self.day_base(d)
        return round(m / base, 4) if base else 0.0

    def _employed(self, d: date) -> bool:
        iso = d.isoformat()
        # Eintritt mitten in der Woche: die ganze Woche zählt (Wochenabrechnung)
        if self.user["entry_date"] and d < week_start(date.fromisoformat(self.user["entry_date"])):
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
        today = self.now.astimezone(TZ).date()
        out = []
        for r in rows:
            s = from_db(r["start_utc"])
            e = from_db(r["end_utc"])
            running, missing = e is None, False
            if running and s.astimezone(TZ).date() < today:
                # Niemand arbeitet über Mitternacht: läuft ein Abschnitt noch vom Vortag,
                # wurde das Ausstempeln vergessen. Er zählt nicht weiter, das Ende fehlt.
                e, running, missing = s, False, True
            elif running:
                e = max(self.now, s)
            elif e <= s:
                missing = True
            out.append(Interval(s, e, r["id"], running, missing))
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

    def _day(self, d: date, intervals, absences, break_duration: int = 0) -> DayResult:
        r = DayResult(date=d)
        lo, hi = day_bounds_utc(d)
        r.employed = self._employed(d)
        r.counts = r.employed and d >= self.account_start()
        if self.first_entry and d < self.first_entry:
            r.employed = False       # vor der ersten Eintragung: weder Soll noch Minusstunden

        # Soll
        sched = self.account_schedule(d)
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
            frac = self.absence_fraction(a, d)
            frac = min(frac, 1.0 - covered)
            if frac <= 0:
                break
            covered += frac
            t = self._absence_types.get(a["type_code"])
            if r.absence is None:
                r.absence = {"type": a["type_code"], "label": t["label"] if t else a["type_code"],
                             "fraction": frac}
                span = absence_span(a, d)
                if span and span != DAY:
                    r.absence["zeit"] = fmt_span(span)
                    r.absence["span"] = span
            else:
                r.absence["label"] += " / " + (t["label"] if t else a["type_code"])
                r.absence["fraction"] = covered
            if t is not None and t["credits_target"]:
                r.credited += round(r.target * frac)
            elif t is not None:
                r.reduced += round(r.target * frac)
        r.credited = min(r.credited, r.target)

        # Ist und Pausen
        parts = []
        for iv in intervals:
            s, e = max(iv.start, lo), min(iv.end, hi)
            # laufender Abschnitt, der gerade erst begonnen hat, soll trotzdem sichtbar sein
            if e > s or ((iv.running or iv.missing_end) and lo <= iv.start < hi):
                parts.append((s, e, iv))
        parts.sort(key=lambda p: p[0])
        for s, e, iv in parts:
            r.entries.append({
                "id": iv.entry_id,
                "start": to_local_str(iv.start),
                "end": None if (iv.running or iv.missing_end) else to_local_str(iv.end),
                "running": iv.running,
                "missing_end": iv.missing_end,
            })
            if iv.running:
                r.running = True
            if iv.missing_end:
                r.missing_end = True
        parts = [p for p in parts if not p[2].missing_end]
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
        r.pauses = [{"von": to_local_str(merged[i][1]), "bis": to_local_str(merged[i + 1][0]),
                     "minuten": g} for i, g in enumerate(gaps) if g > 0]
        # Mindestpause: Lücken ab 15 Min. plus die eingetragene Pausendauer (Annahme: sie wurde
        # in Abschnitten von mindestens 15 Minuten genommen)
        r.qualifying_breaks = sum(g for g in gaps if g >= MIN_BREAK_SEGMENT) + r.break_duration
        if merged:
            r.first_start, r.last_end = merged[0][0], merged[-1][1]

        # Mindestpause (nur Berechnung, kein Hinweis)
        r.required_break = required_break(r.worked)
        r.missing_break = max(0, r.required_break - r.qualifying_breaks)
        if r.missing_break and self.auto_deduct:
            threshold = 9 * 60 if r.required_break == 45 else 6 * 60
            r.deducted = max(0, min(r.missing_break, r.worked - threshold))
        # Berufsschule zählt als Arbeitszeit. Ist die Person abwesend (z. B. krank), füllt die
        # Schule nur auf, was die Gutschrift übrig lässt – nie doppelt.
        if self.plans.persons and r.employed:
            r.school = self.school_minutes(d)
            if r.credited:
                r.school = min(r.school, max(0, r.target - r.credited))
        # Die Berufsschule findet trotz Überstundenabbau statt (siehe absence_cost)
        r.reduced = min(r.reduced, max(0, r.target - r.credited - r.school))
        r.net = r.worked - r.deducted + r.school
        r.diff = r.net + r.credited - r.target
        if r.missing_end:
            r.hints.append("Ende fehlt – Ausstempeln vergessen. Bitte das Ende nachtragen.")
        if r.deducted:
            r.hints.append(f"Pause automatisch abgezogen: {r.deducted} Min.")
        if break_duration > r.break_duration and not r.running:
            r.hints.append(f"Eingetragene Pause ({_fmt(break_duration)} h) ist länger als die "
                           f"erfasste Zeit des Tages.")
        return r

    def days_with_diffs(self, start: date, end: date, today: date) -> list[DayResult]:
        """Wie days(), zusätzlich je Tag bis heute die Überstunden gegen das Tagessoll
        (`day_diff`) und deren Summe seit Montag (`week_diff`).

        Tagessoll ist die Zeit des Tages laut Sollzeit-Modell, bei reinen Wochenstunden der
        Tagesdurchschnitt; Urlaub, Feiertag, Krankheit und Überstundenabbau mindern es. Nur
        Anzeige: Abgerechnet wird weiter je Woche, am Sonntag ist `week_diff` gleich dem `diff`
        der Woche (Wunsch Alexander 30.12.2026)."""
        days = self.days(week_start(start), end)
        total: int | None = 0
        for d in days:
            if d.date.weekday() == 0:
                total = 0
            if d.date > today or not d.employed:
                continue
            if d.missing_end:
                total = None        # Arbeitszeit unvollständig: kein irreführendes Minus zeigen
                continue
            d.day_diff = d.net - d.due
            if total is not None:
                total += d.day_diff
            d.week_diff = total
        return [d for d in days if d.date >= start]

    # ------------------------------------------------------- Überstundenkonto
    def balance(self, until: date, bookings_until: date | None = None) -> dict:
        """Saldo aller Tage von Erfassungsbeginn bis einschließlich `until`
        plus Buchungen (Startsaldo, Auszahlung …) bis `bookings_until` (Standard: `until`)."""
        start = self.account_start()
        days_total = 0
        if until >= start:
            days_total = sum(r.diff for r in self.days(start, until) if r.counts)
        # Bei automatischem Beginn ist der Startsaldo der Stand vor der ersten Eintragung, egal
        # welches Datum seine Buchung trägt (der Beginn kann sich durch Nachträge verschieben).
        bookings = self.conn.execute(
            "SELECT COALESCE(SUM(minutes), 0) FROM overtime_bookings WHERE user_id = ? "
            "AND (date <= ? OR (? AND kind = 'startsaldo'))",
            (self.user_id, (bookings_until or until).isoformat(), self.auto_start),
        ).fetchone()[0]
        return {"until": until.isoformat(), "days": days_total, "bookings": bookings,
                "total": days_total + bookings}

    def weeks(self, first: date, last: date, today: date | None = None,
              with_balance: bool = False) -> list[dict]:
        """Wochenabrechnung (Mo–So) für alle Wochen, die [first, last] berühren.

        Es zählt nur die Summe der Woche: Ist (Arbeit + Gutschriften) gegen Wochensoll.
        Soll und Ist umfassen alle Tage im Beschäftigungszeitraum – auch vor dem Start des
        Überstundenkontos (sonst stünde bei neu angelegten Personen oder später gesetztem
        Überstunden-Start überall 0). Ob die Woche ins Überstundenkonto einfließt, sagt
        `account` ("ja", "teilweise", "nein").
        Mit `with_balance` kommt je abgeschlossener Woche `balance_after` dazu: Stand des
        Überstundenkontos nach Ende der Woche (Sonntag), inkl. Buchungen wie Startsaldo.
        """
        today = today or local_today()
        start = first - timedelta(days=first.weekday())
        end = last + timedelta(days=6 - last.weekday())
        days = self.days(start, end)
        out = []
        running = bookings = None
        if with_balance:
            running = self.balance(start - timedelta(days=1))["total"]
            bookings = self.conn.execute(
                "SELECT date, minutes FROM overtime_bookings WHERE user_id = ? AND date >= ? "
                "AND date <= ? AND NOT (? AND kind = 'startsaldo')",   # steckt schon in running
                (self.user_id, start.isoformat(), end.isoformat(), self.auto_start)).fetchall()
        for i in range(0, len(days), 7):
            wk = days[i:i + 7]
            counted = [d for d in wk if d.employed]
            n_counts = sum(1 for d in counted if d.counts)
            account = "ja" if n_counts == len(counted) else ("nein" if n_counts == 0 else "teilweise")
            begin = None        # Konto beginnt mitten in dieser Woche mit der ersten Eintragung
            if self.first_entry:
                if wk[-1].date < self.first_entry:
                    account = "nein"
                elif wk[0].date < self.first_entry:
                    begin = self.first_entry.isoformat()
            # Urlaub, Krankheit u. Ä. mindern das Wochensoll (statt als Arbeitszeit zu zählen;
            # Wunsch Alexander 14.12.2026). Überstundenabbau mindert das Soll
            # ebenso (Wunsch Alexander 29.12.2026); abgezogen wird er nur vom Konto
            # (account_diff), nicht noch einmal als Minusstunden der Woche (diff).
            target = sum(d.due for d in counted)
            worked = sum(d.net for d in counted if d.date <= today)
            complete = wk[-1].date < today
            started = wk[0].date <= today
            # Wechsel des Sollzeit-Modells in der Woche: Soll vor und nach dem Wechsel getrennt
            # ausweisen (Wunsch Alexander 14.12.2026).
            parts: list[dict] = []
            for d in counted:
                sc = self.account_schedule(d.date)
                sid = sc["id"] if sc is not None else None
                if parts and parts[-1]["_sid"] == sid:
                    parts[-1]["to"] = d.date.isoformat()
                    parts[-1]["target"] += d.due
                else:
                    parts.append({"_sid": sid, "_fixed": self.has_fixed_days(sc),
                                  "from": d.date.isoformat(), "to": d.date.isoformat(),
                                  "target": d.due})
            split = None
            # Seit 14.12.2026 bei jedem Modellwechsel in der Woche (auch nur Wochenstunden),
            # Wunsch Alexander; das Gesamtsoll der Woche bleibt maßgeblich.
            if len(parts) > 1:
                split = [{k: p[k] for k in ("from", "to", "target")} for p in parts]
            out.append({
                "target_split": split,
                "week": wk[0].date.isocalendar()[1],
                "start": wk[0].date.isoformat(), "end": wk[-1].date.isoformat(),
                "target": target, "worked": worked if started else 0,
                # Minderung des Wochensolls durch Urlaub/Krankheit u. Ä. (ganze Woche)
                "credited": sum(d.credited for d in counted),
                # Minderung durch Überstundenabbau (ganze Woche) und der Teil davon, der vom
                # Überstundenkonto abgeht (nur Tage ab Kontostart)
                "reduced": sum(d.reduced for d in counted),
                "account_reduced": sum(d.reduced for d in counted if d.counts),
                "complete": complete, "started": started,
                "diff": worked - target if complete else None,
                "open": max(0, target - worked) if started and not complete else None,
                "account": account,
                "account_begin": begin,
                # Beitrag der Woche zum Überstundenkonto (nur Tage ab Kontostart)
                "account_diff": sum(d.diff for d in counted if d.counts) if complete else None,
            })
            if with_balance:
                w = out[-1]
                if complete and running is not None:
                    running += w["account_diff"] + sum(
                        b["minutes"] for b in bookings if w["start"] <= b["date"] <= w["end"])
                    w["balance_after"] = running if account != "nein" and counted else None
                else:
                    running = None      # ab hier nur noch laufende/künftige Wochen
                    w["balance_after"] = None
        return out

    def status(self) -> dict:
        """Kompakte Übersicht für Stempeluhr und Tray-Client."""
        today = local_today()
        running = self.conn.execute(
            "SELECT id, start_utc FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
            "AND deleted_at IS NULL", (self.user_id,)
        ).fetchone()
        if running and from_db(running["start_utc"]).astimezone(TZ).date() < today:
            running = None   # vom Vortag: Ausstempeln vergessen, läuft heute nicht
        day = self.days_with_diffs(today, today, today)[0]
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
            # Beim Feierabend nachfragen, wenn heute noch keine Pause erfasst ist (weder mit
            # „Pause“/„Weiterarbeiten“ gestempelt noch als Pausendauer ohne Uhrzeit)
            "pause_fehlt": day.worked > 0 and day.breaks == 0,
        }


def first_entry_date(conn: sqlite3.Connection, user_id: int) -> date | None:
    """Tag der frühesten (nicht gelöschten) Zeiteintragung."""
    first = conn.execute("SELECT MIN(start_utc) FROM time_entries WHERE user_id = ? "
                         "AND deleted_at IS NULL", (user_id,)).fetchone()[0]
    return from_db(first).astimezone(TZ).date() if first else None


def week_start(d: date) -> date:
    """Montag der Kalenderwoche von d."""
    return d - timedelta(days=d.weekday())


def month_week_diff(weeks: list[dict], first: date, last: date) -> int:
    """Überstunden-Beitrag eines Monats aus ganzen Wochen: jede abgeschlossene Woche zählt
    genau einmal, und zwar in dem Monat, in dem ihr Sonntag liegt (wie der Kontostand
    „Ende der Woche“). So wird eine Woche über den Monatswechsel nicht doppelt gezählt."""
    return sum(w["account_diff"] for w in weeks
               if w["complete"] and first.isoformat() <= w["end"] <= last.isoformat())


def month_range(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    first = date(y, m, 1)
    nxt = date(y + (m == 12), m % 12 + 1, 1)
    return first, nxt - timedelta(days=1)
