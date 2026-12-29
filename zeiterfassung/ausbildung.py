"""Arbeitszeitplan der Auszubildenden (Wunsch Alexander 29.12.2026).

Alle Werte trägt die Kanzlei selbst ein, fest eingebaut ist nichts:

  Gruppenplan  – gilt für eine ganze Gruppe ab einem Datum: Wochenstunden, Uhrzeiten an einem
                 normalen Tag, am langen Tag und in den Ferien an Schultagen, dazu, wer an
                 welchem Wochentag lange bleibt.
  Personenplan – je Person ab einem Datum: was an welchem Wochentag ist (Kanzlei, ganzer
                 Schultag, erst Schule dann Kanzlei, frei), mit eigenen Uhrzeiten und den Stunden,
                 die der Schultag als Arbeitszeit zählt; wahlweise abweichende Wochenstunden.
  Schulferien  – freie Zeiträume. Schultage sind dann Kanzleitage. Die langen Tage bleiben gleich.

Der Plan ersetzt für die Zeit, in der er gilt, das Sollzeit-Modell der Person: `Plans.schedule`
liefert ihn in derselben Form wie eine Zeile aus work_schedules. Urlaubstage pro Jahr kommen
weiterhin aus dem Sollzeit-Modell. Ein später beginnendes Sollzeit-Modell beendet den Plan
(z. B. Übernahme nach der Ausbildung).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import date

from .zeitfenster import hm

DAYS = ["mon", "tue", "wed", "thu", "fri"]
ALL_DAYS = DAYS + ["sat", "sun"]
KANZLEI, SCHULE, BEIDES, FREI = "kanzlei", "schule", "beides", "frei"
KINDS = {KANZLEI: "Kanzlei", SCHULE: "ganzer Schultag", BEIDES: "erst Schule, dann Kanzlei",
         FREI: "frei"}


@dataclass
class PlanDay:
    kind: str                       # wie im Personenplan; in den Ferien KANZLEI statt Schule
    times: dict | None              # {"von", "bis", "pause"} in der Kanzlei; None = nicht da
    school: int                     # Minuten Berufsschule, die als Arbeitszeit zählen
    long: bool                      # langer Tag dieser Person
    holiday: str | None             # Name der Schulferien

    @property
    def window(self) -> tuple[int, int] | None:
        return (hm(self.times["von"]), hm(self.times["bis"])) if self.times else None

    @property
    def minutes(self) -> int:
        """Geplante Stunden des Tages: Schule plus Kanzlei ohne Pause."""
        w = self.window
        return self.school + (w[1] - w[0] - self.times["pause"] if w else 0)


def times_minutes(t: dict) -> int:
    return hm(t["bis"]) - hm(t["von"]) - (t.get("pause") or 0)


def group_plan_dict(r) -> dict:
    return {"id": r["id"], "group_id": r["group_id"], "valid_from": r["valid_from"],
            "weekly_minutes": r["weekly_minutes"], **json.loads(r["times"]),
            "long_days": json.loads(r["long_days"])}


def person_plan_dict(r) -> dict:
    return {"id": r["id"], "user_id": r["user_id"], "group_id": r["group_id"],
            "valid_from": r["valid_from"], "weekly_minutes": r["weekly_minutes"],
            "days": json.loads(r["days"])}


def _latest(rows: list[dict], iso: str) -> dict | None:
    cur = None
    for r in rows:
        if r["valid_from"] <= iso:
            cur = r
    return cur


def plan_day(gp: dict, pp: dict, wd: int, *, long: bool, holiday: str | None) -> PlanDay:
    """Ein Wochentag (0 = Montag) nach Gruppen- und Personenplan."""
    if wd > 4:
        return PlanDay(FREI, None, 0, False, holiday)
    e = pp["days"].get(DAYS[wd]) or {"kind": KANZLEI}
    kind, school = e["kind"], 0
    normal, late = gp["normal"], gp["long"]
    if kind == FREI:
        return PlanDay(FREI, None, 0, long, holiday)
    if kind in (SCHULE, BEIDES) and holiday:
        return PlanDay(KANZLEI, dict(late if long else gp.get("ferien") or normal), 0, long, holiday)
    if kind in (SCHULE, BEIDES):
        school = e.get("school") or 0
    if kind == SCHULE:
        return PlanDay(kind, None, school, long, holiday)
    if kind == BEIDES:
        t = {"von": e["von"], "bis": late["bis"] if long else e.get("bis") or normal["bis"],
             "pause": e.get("pause") or 0}
    elif long:
        t = dict(late)
    else:
        t = {"von": e.get("von") or normal["von"], "bis": e.get("bis") or normal["bis"],
             "pause": normal["pause"] if e.get("pause") is None else e["pause"]}
    return PlanDay(kind, t, school, long, holiday)


def week_minutes(gp: dict, pp: dict, uid: int, *, holiday: bool) -> int:
    """Summe einer Woche laut Plan (Abgleich mit den Wochenstunden)."""
    return sum(plan_day(gp, pp, i, long=gp["long_days"].get(DAYS[i]) == uid,
                        holiday="Ferien" if holiday else None).minutes for i in range(5))


def holiday_on(rows, d: date) -> str | None:
    iso = d.isoformat()
    return next((r["name"] for r in rows if r["start_date"] <= iso <= r["end_date"]), None)


class Plans:
    """Ausbildungsplan einer Person. Ohne Personenplan bleibt alles leer (und billig)."""

    def __init__(self, conn: sqlite3.Connection, user_id: int):
        self.user_id = user_id
        self.persons = [person_plan_dict(r) for r in conn.execute(
            "SELECT * FROM azubi_person_plans WHERE user_id = ? ORDER BY valid_from", (user_id,))]
        self.groups: dict[int, list[dict]] = {}
        self.holidays: list = []
        self.overrides: dict[tuple[int, str], int] = {}
        if not self.persons:
            return
        gids = {p["group_id"] for p in self.persons}
        for gid in gids:
            self.groups[gid] = [group_plan_dict(r) for r in conn.execute(
                "SELECT * FROM azubi_group_plans WHERE group_id = ? ORDER BY valid_from", (gid,))]
            for r in conn.execute("SELECT day, user_id FROM long_day_overrides WHERE group_id = ?",
                                  (gid,)):
                self.overrides[(gid, r["day"])] = r["user_id"]
        self.holidays = conn.execute("SELECT * FROM school_holidays").fetchall()

    def pair(self, d: date) -> tuple[dict, dict] | None:
        iso = d.isoformat()
        pp = _latest(self.persons, iso)
        gp = _latest(self.groups[pp["group_id"]], iso) if pp else None
        return (gp, pp) if gp else None

    def first(self) -> date | None:
        """Erster Tag, an dem ein Plan gilt."""
        starts = [max(p["valid_from"], g[0]["valid_from"]) for p in self.persons[:1]
                  if (g := self.groups[p["group_id"]])]
        return date.fromisoformat(starts[0]) if starts else None

    def day(self, d: date, at: date | None = None) -> PlanDay | None:
        """Plan am Tag d; `at`: nach dem Stand dieses Datums (Tage vor dem ersten Plan)."""
        pr = self.pair(at or d)
        if pr is None:
            return None
        gp, pp = pr
        late = self.overrides.get((gp["group_id"], d.isoformat()),
                                  gp["long_days"].get(ALL_DAYS[d.weekday()]))
        return plan_day(gp, pp, d.weekday(), long=late == self.user_id,
                        holiday=holiday_on(self.holidays, d))

    def schedule(self, d: date, base, at: date | None = None) -> dict | None:
        """Der Plan am Tag d wie eine Zeile aus work_schedules. Die Wochenstunden verteilen sich
        rechnerisch gleichmäßig auf die Tage, die nicht frei sind – Schultage eingeschlossen.
        Feiertag, Urlaub und Krankheit mindern das Wochensoll also um einen solchen Tag."""
        pr = self.pair(at or d)
        if pr is None:
            return None
        gp, pp = pr
        work = [k for k in DAYS if (pp["days"].get(k) or {}).get("kind") != FREI]
        weekly = pp["weekly_minutes"] or gp["weekly_minutes"]
        q, rest = divmod(weekly, len(work)) if work else (0, 0)
        out = dict(base) if base is not None else {"vacation_days_per_year": None}
        out.update({k: 0 for k in ALL_DAYS})
        out.update({k: q + (i < rest) for i, k in enumerate(work)})
        day = self.day(d, at)
        out.update(id=f"plan-{gp['id']}-{pp['id']}", valid_from=pp["valid_from"], workdays=None,
                   fixed_times=json.dumps({ALL_DAYS[d.weekday()]: day.times}) if day.times else None)
        return out
