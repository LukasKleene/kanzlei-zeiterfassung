"""Urlaub und Abwesenheiten: Arbeitstage zählen, Urlaubsanspruch, Urlaubskonto mit Übertrag.

Begriffe:
  Arbeitstag    – Tag, an dem die Person laut Sollzeit-Modell arbeiten müsste und der kein
                  Feiertag (NRW) und kein freier Sondertag ist. Ein halber Sondertag
                  (z. B. Heiligabend) zählt als halber Arbeitstag.
  Urlaubstag    – Arbeitstag innerhalb eines Urlaubs. Urlaubstage werden in Arbeitstagen der
                  jeweiligen Person gezählt (Teilzeit an 3 Tagen: Mo–Fr Urlaub = 3 Tage).
  Anspruch      – Urlaubstage pro Jahr laut Sollzeit-Modell, anteilig je voller
                  Beschäftigungsmonat (1/12), ohne Rundung (seit 0.2.79). Angezeigt
                  werden bis zu zwei Nachkommastellen, gerechnet wird mit dem genauen Wert.
  Übertrag      – Rest aus dem Vorjahr. Er wird zuerst verbraucht und verfällt am Stichtag
                  (Einstellung „urlaub_verfall_stichtag“, Standard 31.03.), soweit er bis dahin
                  nicht genommen ist – aber nur, wenn ein Partner die Person auf den Verfall
                  hingewiesen hat (Tabelle vacation_expiry_notices, siehe expiry.py).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date, timedelta

from .calc import WEEKDAY_COLS, Calculator
from .db import get_setting
from .holidays import holiday_name
from .timeutil import local_today
from .zeitfenster import DAY, absence_span, fmt_hm, is_legacy_half, subtract  # noqa: F401 (fmt_hm: Re-Export)

SICK_TYPES = ("krank",)          # Krankheit im Urlaub zählt nicht als Urlaubstag (§ 9 BUrlG)
ACTIVE_STATUS = ("beantragt", "genehmigt")

ADJUSTMENT_KINDS = {
    "startbestand": "Resturlaub bei Einführung (wie Übertrag)",
    "bereits_genommen": "Vor Einführung bereits genommen",
    "zusatz": "Zusatzurlaub",
    "korrektur": "Korrektur",
}


def iter_dates(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def absence_fraction(a, d: date) -> float:
    """Nur grob: Ist die Abwesenheit am Tag d ganz (1) oder teilweise (0,5) bzw. gar nicht (0)?
    Den genauen Anteil bei stundenweiser Abwesenheit liefert Person.fraction."""
    span = absence_span(a, d)
    if span is None:
        return 0.0
    return 0.5 if (span != DAY or is_legacy_half(a, d)) else 1.0


def fmt_d(d: date | str) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return d.strftime("%d.%m.%Y")


def fmt_days(x: float) -> str:
    """1.0 -> '1', 0.5 -> '0,5', 0.5625 -> '0,56' (stundenweise Abwesenheit)"""
    s = f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")
    return "0" if s == "-0" else s


def fmt_ranges(dates: list[date]) -> str:
    """[3.8., 4.8., 5.8., 10.8.] -> '03.08.–05.08.2026, 10.08.2026'"""
    if not dates:
        return ""
    dates = sorted(dates)
    out, lo, prev = [], dates[0], dates[0]
    for d in dates[1:] + [None]:
        if d is not None and (d - prev).days <= 1:
            prev = d
            continue
        out.append(fmt_d(lo) if lo == prev else f"{lo.strftime('%d.%m.')}–{fmt_d(prev)}")
        if d is not None:
            lo = prev = d
    return ", ".join(out)


def hm_minutes(s: str) -> int:
    """"08:30" -> 510"""
    return int(s[:2]) * 60 + int(s[3:5])


def clean(x: float) -> float:
    """Entfernt nur Rechenreste der Gleitkommazahlen (z. B. -1e-16), rundet fachlich nicht."""
    return round(x, 6) + 0.0


def max_two_decimals(x: float) -> bool:
    """Eingaben in Tagen: höchstens zwei Nachkommastellen (so viele werden auch angezeigt)."""
    return abs(round(x, 2) - x) < 1e-9


class Person:
    """Lädt die Daten einer Person und zählt Arbeits- und Urlaubstage."""

    def __init__(self, conn: sqlite3.Connection, user_id: int):
        self.conn = conn
        self.calc = Calculator(conn, user_id)
        self.user = self.calc.user
        self.id = user_id

    def workday_fraction(self, d: date) -> float:
        c = self.calc
        if not c._employed(d):
            return 0.0
        # Vor dem ersten Sollzeit-Modell (z. B. Urlaub ab 01.12., Modell erst ab 03.12.)
        # gilt für die Urlaubszählung das erste Modell – sonst zählten diese Tage als 0.
        sched = c.schedule_for(d) or (c.schedules[0] if c.schedules else None)
        if sched is None or not sched[WEEKDAY_COLS[d.weekday()]]:
            return 0.0
        if holiday_name(d):
            return 0.0
        sp = c.specials.get(d.isoformat())
        return float(sp["target_factor"]) if sp is not None else 1.0

    def fixed_time(self, d: date) -> dict | None:
        """Feste Arbeitszeit am Tag d laut Sollzeit-Modell ({"von", "bis", "pause"}) oder None."""
        sched = self.calc.schedule_for(d)
        if sched is None or "fixed_times" not in sched.keys() or not sched["fixed_times"]:
            return None
        try:
            ft = json.loads(sched["fixed_times"]).get(WEEKDAY_COLS[d.weekday()])
        except ValueError:
            return None
        return ft or None

    def window(self, d: date) -> tuple[int, int] | None:
        """Feste Arbeitszeit am Tag d als Minuten seit Mitternacht (von, bis); None = keine
        festen Zeiten (gilt dann als den ganzen Tag da)."""
        return self.calc.fixed_window(d)

    def fraction(self, a, d: date) -> float:
        """Anteil des Tages d, an dem die Abwesenheit a gilt (stundenweise genau)."""
        return self.calc.absence_fraction(a, d)

    def day_minutes(self, d: date) -> int:
        """Sollminuten des Tages (mit Sondertag-Faktor; 0 an freien Tagen)."""
        return round(self.calc.day_base(d) * self.workday_fraction(d))

    def presence(self, d: date, absences, *, use_window: bool = True) -> list[tuple[int, int]]:
        """Wann ist die Person am Tag d da? Arbeitszeit (feste Zeiten bzw. ganzer Tag) ohne
        die Zeiträume der übergebenen Abwesenheiten. Alter „halber Tag“ ohne Uhrzeit zählt als
        ganztägig abwesend. Leere Liste = nicht da."""
        if not self.workday_fraction(d) or self.calc.at_school(d):
            return []
        win = self.window(d) if use_window else None
        parts = [win or DAY]
        for a in absences:
            if a["user_id"] != self.id:
                continue
            span = absence_span(a, d)
            if span is None:
                continue
            if is_legacy_half(a, d):
                return []
            parts = subtract(parts, span)
        return parts

    def days_of(self, a, *, exclude_sick: bool = False,
                sick: list | None = None) -> dict[date, float]:
        """Arbeitstage einer Abwesenheit je Datum (0,5 bei halben Tagen)."""
        out = {}
        for d in iter_dates(date.fromisoformat(a["start_date"]), date.fromisoformat(a["end_date"])):
            f = min(self.workday_fraction(d), self.fraction(a, d))
            if f and exclude_sick:
                for s in sick if sick is not None else self.sick_absences():
                    if s["start_date"] <= d.isoformat() <= s["end_date"]:
                        f = max(0.0, f - self.fraction(s, d))
            if f:
                out[d] = f
        return out

    def sick_absences(self) -> list:
        q = ",".join("?" * len(SICK_TYPES))
        return self.conn.execute(
            f"SELECT * FROM absences WHERE user_id = ? AND status = 'genehmigt' "
            f"AND type_code IN ({q})", (self.id, *SICK_TYPES)).fetchall()

    # ------------------------------------------------------------ Anspruch
    def entitlement(self, year: int, *, start_week: bool = False) -> tuple[float, list[dict]]:
        """Anspruch laut Sollzeit-Modellen: je voll beschäftigtem Kalendermonat 1/12 der
        Urlaubstage des dann gültigen Modells, genau und ohne Rundung (Wunsch vom 30.12.2026).

        Monate, die vor dem ersten Modell enden, zählen nicht – auch wenn dessen Startwoche in
        sie hineinreicht (für das Wochensoll gilt es dort schon; Modell ab Di 01.12. → Mo 30.11.
        darf nicht den ganzen November bringen). start_week=True: Zählung bis 0.2.78."""
        total, detail = 0.0, []
        for m in range(1, 13):
            first = date(year, m, 1)
            last = date(year + (m == 12), m % 12 + 1, 1) - timedelta(days=1)
            if not (self.calc._employed(first) and self.calc._employed(last)):
                continue
            sched = self.calc.schedule_for(first) or self.calc.schedule_for(last)
            if (not start_week and self.calc.schedules
                    and last.isoformat() < self.calc.schedules[0]["valid_from"]):
                sched = None
            per_year = (sched["vacation_days_per_year"] if sched else None) or 0
            total += per_year
            detail.append({"month": m, "days_per_year": per_year})
        return clean(total / 12), detail

    def tracking_year(self) -> int:
        return int(self.user["tracking_start"][:4])

    # -------------------------------------------------------- Urlaubskonto
    def account(self, year: int, *, today: date | None = None, include_pending: bool = False,
                extra: dict[date, float] | None = None, exclude_id: int | None = None,
                _cache: dict | None = None, assume_notice: bool = False) -> dict:
        """Urlaubskonto eines Jahres.

        include_pending: offene Anträge wie genehmigte verbrauchen (für die Prüfung).
        extra:           zusätzliche Urlaubstage (der gerade geprüfte Antrag).
        """
        today = today or local_today()
        cache = _cache if _cache is not None else {}
        key = (year, include_pending, assume_notice)
        if extra is None and key in cache:
            return cache[key]
        first_year = self.tracking_year()
        stichtag = get_setting(self.conn, "urlaub_verfall_stichtag") or ""
        expiry = None
        if stichtag:
            mm, dd = (int(x) for x in stichtag.split("-"))
            expiry = date(year, mm, dd)
        # Verfall nur nach Hinweis durch einen Partner (assume_notice: „was wäre, wenn“)
        notice = self.conn.execute(
            "SELECT * FROM vacation_expiry_notices WHERE user_id = ? AND year = ?",
            (self.id, year)).fetchone()
        possible_expiry = expiry
        if expiry and not assume_notice and not (notice and notice["decision"] == "hinweisen"):
            expiry = None

        base, detail = self.entitlement(year)
        adj = {k: 0.0 for k in ADJUSTMENT_KINDS}
        for r in self.conn.execute("SELECT kind, days FROM vacation_adjustments WHERE user_id = ? "
                                   "AND year = ?", (self.id, year)):
            adj[r["kind"]] += r["days"]

        if year < first_year:
            carry_in = 0.0
        elif year == first_year:
            carry_in = 0.0
        else:
            prev = self.account(year - 1, today=today, include_pending=include_pending,
                                exclude_id=exclude_id, _cache=cache)
            carry_in = prev["rest_end_of_year"]
        carry_in += adj["startbestand"]
        entitlement = base + adj["zusatz"] + adj["korrektur"]
        # Negativer Übertrag (überzogen) mindert den Anspruch des neuen Jahres.
        if carry_in < 0:
            entitlement += carry_in
            carry_in = 0.0

        # Verbrauch in zeitlicher Reihenfolge
        statuses = ("genehmigt", "beantragt") if include_pending else ("genehmigt",)
        y0, y1 = date(year, 1, 1), date(year, 12, 31)
        rows = self.conn.execute(
            f"""SELECT a.* FROM absences a JOIN absence_types t ON t.code = a.type_code
                WHERE a.user_id = ? AND t.counts_vacation = 1
                  AND a.status IN ({",".join("?" * len(statuses))})
                  AND a.start_date <= ? AND a.end_date >= ? AND a.id != ?""",
            (self.id, *statuses, y1.isoformat(), y0.isoformat(), exclude_id or -1)).fetchall()
        sick = self.sick_absences()
        usage: dict[date, float] = {}
        taken = planned = pending = 0.0
        for a in rows:
            for d, f in self.days_of(a, exclude_sick=True, sick=sick).items():
                if not (y0 <= d <= y1):
                    continue
                usage[d] = usage.get(d, 0) + f
                if a["status"] == "beantragt":
                    pending += f
                elif d <= today:
                    taken += f
                else:
                    planned += f
        if extra:
            for d, f in extra.items():
                if y0 <= d <= y1:
                    usage[d] = usage.get(d, 0) + f

        carry_left, n_left, expired = carry_in, entitlement, 0.0
        carry_used = 0.0
        bg = adj["bereits_genommen"]
        use = min(max(carry_left, 0), bg)
        carry_left -= use
        carry_used += use
        n_left -= bg - use
        for d in sorted(usage):
            f = usage[d]
            # Übertrag nur für Urlaubstage bis zum Stichtag
            use = min(carry_left, f) if not (expiry and d > expiry) else 0.0
            carry_left -= use
            carry_used += use
            n_left -= f - use
        will_expire = 0.0
        if expiry:
            if today > expiry:
                expired, carry_left = carry_left, 0.0
            else:
                will_expire = carry_left
        rest_end = n_left + (0.0 if expiry else carry_left)
        result = {
            "year": year,
            "tracked": year >= first_year,
            "entitlement_base": base,
            "entitlement_months": detail,
            "adjustments": adj,
            "entitlement": clean(entitlement),
            "carried_over": clean(carry_in),
            "carryover_expires": expiry.isoformat() if expiry and carry_in else None,
            "expiry_date": possible_expiry.isoformat() if possible_expiry else None,
            "expiry_notice": notice["decision"] if notice else None,
            "carryover_used": clean(carry_used),
            "carryover_expired": clean(expired),
            "carryover_will_expire": clean(will_expire),
            "already_taken_before": bg,
            "taken": taken + bg,
            "planned": planned,
            "pending": pending,
            "available": clean(carry_left + n_left),
            "rest_end_of_year": clean(rest_end),
            "overdrawn": n_left < -0.005,        # weniger wäre in der Anzeige „0 Tage“
            "shortfall": max(0.0, -n_left),
        }
        if extra is None:
            cache[key] = result
        return result

    def summary(self, year: int, today: date | None = None) -> dict:
        """Konto mit genehmigten Tagen und – getrennt – Rest nach offenen Anträgen."""
        cache: dict = {}
        acc = self.account(year, today=today, _cache=cache)
        with_pending = self.account(year, today=today, include_pending=True, _cache={})
        acc = dict(acc)
        acc["available_after_pending"] = with_pending["available"]
        acc["pending"] = with_pending["pending"]
        return acc


# Gruppen mit Untergrenze: „mindestens anwesend“, „höchstens gleichzeitig abwesend“ oder
# Vertretungspflicht „nur wenn sonst zu wenige da“ (die 2 entspricht checks.SUB_SHORT).
# Nur in solchen Gruppen nennt die Antragsprüfung Mitarbeitenden Überschneidungen mit
# anderen (03.12.2026). Den Abwesenheitskalender sehen seit 04.12.2026 alle.


def has_staffing_limit(g) -> bool:
    return bool((g["min_present"] or 0) > 0 or g["max_absent"] is not None
                or g["needs_substitute"] == 2)


def user_groups(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT g.* FROM org_groups g JOIN org_group_members m ON m.group_id = g.id
           WHERE m.user_id = ? ORDER BY g.name""", (user_id,)).fetchall()


@dataclass
class Request:
    user_id: int
    type_code: str
    start_date: date
    end_date: date
    start_half: bool = False
    end_half: bool = False
    exclude_id: int | None = None      # beim Neuprüfen eines bestehenden Antrags
    start_time: str | None = None      # erster Tag erst ab (HH:MM)
    end_time: str | None = None        # letzter Tag nur bis (HH:MM)

    def as_row(self) -> dict:
        return {"start_date": self.start_date.isoformat(), "end_date": self.end_date.isoformat(),
                "start_half": int(self.start_half), "end_half": int(self.end_half),
                "start_time": self.start_time, "end_time": self.end_time,
                "type_code": self.type_code, "user_id": self.user_id}
