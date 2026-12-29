"""Arbeitszeitplan der Auszubildenden (Wunsch Alexander 29.12.2026).

Alle Werte trägt die Kanzlei selbst ein, fest eingebaut ist nichts:

  Personenplan – je Person ab einem Datum: für jeden Wochentag, von wann bis wann sie in der
                 Kanzlei und in der Schule ist, mit den Stunden, die der Schultag als Arbeitszeit
                 zählt, und den Kanzleizeiten an Schultagen in den Ferien; wahlweise abweichende
                 Wochenstunden. Diese Zeiten gelten, auch am langen Tag.
  Gruppenplan  – für eine ganze Gruppe ab einem Datum: Wochenstunden, wer an welchem Wochentag
                 lange bleibt, dazu Vorgaben für einen normalen und einen langen Tag. Die Vorgaben
                 gelten nur, solange für eine Person noch nichts eingetragen ist, und an Tagen, an
                 denen nach Tausch oder Ersatz jemand anderes lange bleibt als sonst.
  Schultage    – einzelne Daten, an denen die ganze Gruppe in der Schule ist (extra_school_days),
                 statt des sonstigen Plans dieses Tages, auch in den Ferien.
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
KINDS = {KANZLEI: "Kanzlei", SCHULE: "ganzer Schultag", BEIDES: "Schule und Kanzlei",
         FREI: "frei"}


@dataclass
class PlanDay:
    kind: str                       # wie im Personenplan; in den Ferien KANZLEI statt Schule
    times: dict | None              # {"von", "bis", "pause"} in der Kanzlei; None = nicht da
    school: int                     # Minuten Berufsschule, die als Arbeitszeit zählen
    long: bool                      # langer Tag dieser Person
    holiday: str | None             # Name der Schulferien
    school_times: dict | None = None    # {"von", "bis"} in der Schule, wenn eingetragen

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
            # Wochentag -> Personen (bis 0.2.71 stand dort eine einzelne Person)
            "long_days": {k: v if isinstance(v, list) else [v]
                          for k, v in json.loads(r["long_days"]).items() if v}}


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


def own_day(gp: dict, pp: dict, wd: int, *, regular: bool) -> dict:
    """Eintrag eines Wochentags mit allen Uhrzeiten der Person. Was für die Person noch nicht
    eingetragen ist, kommt aus den Vorgaben der Gruppe (`regular`: sie bleibt an diesem Wochentag
    laut Einteilung lange)."""
    e = dict(pp["days"].get(DAYS[wd]) or {"kind": KANZLEI})
    std = gp["long"] if regular else gp["normal"]
    if e["kind"] in (KANZLEI, BEIDES):
        pause = e.get("pause")
        if pause is None:
            pause = std["pause"] if e["kind"] == KANZLEI else 0
        e |= {"von": e.get("von") or std["von"], "bis": e.get("bis") or std["bis"], "pause": pause}
    if e["kind"] in (SCHULE, BEIDES):
        e["school"] = e.get("school") or 0
        e["ferien"] = dict(e.get("ferien") or (gp["long"] if regular else gp.get("ferien") or gp["normal"]))
    return e


def _switched(own: dict, gp: dict, e: dict, kind: str, long: bool) -> dict:
    """Uhrzeiten an einem Tag, an dem nach Tausch oder Ersatz jemand anderes lange bleibt als
    sonst: mit dem langen bzw. normalen Tag aus den Vorgaben der Gruppe. Passen die eigenen Zeiten
    schon, bleiben sie. Neben der Schule ändert sich nur das Ende."""
    late, normal = gp["long"], gp["normal"]
    if (hm(own["bis"]) >= hm(late["bis"])) == long:
        return own
    if kind == KANZLEI:
        return dict(late if long else normal)
    if e.get("school_von") and hm(e["school_von"]) >= hm(own["bis"]):
        return own                       # Schule erst nach der Kanzlei
    t = own | {"bis": late["bis"] if long else normal["bis"]}
    return t if times_minutes(t) > 0 else own


def plan_day(gp: dict, pp: dict, wd: int, *, long: bool, holiday: str | None,
             regular: bool | None = None) -> PlanDay:
    """Ein Wochentag (0 = Montag) nach dem Plan der Person. `long`: bleibt an diesem Tag lange;
    `regular`: laut Einteilung des Wochentags (weicht nach Tausch oder Ersatz davon ab)."""
    if wd > 4:
        return PlanDay(FREI, None, 0, False, holiday)
    regular = long if regular is None else regular
    e = own_day(gp, pp, wd, regular=regular)
    kind = e["kind"]
    if kind == FREI:
        return PlanDay(FREI, None, 0, long, holiday)
    school, hours = 0, None
    if kind in (SCHULE, BEIDES) and holiday:
        kind, own = KANZLEI, e["ferien"]
    else:
        if kind in (SCHULE, BEIDES):
            school = e["school"]
            hours = {"von": e["school_von"], "bis": e["school_bis"]} if e.get("school_von") else None
        if kind == SCHULE:
            return PlanDay(kind, None, school, long, holiday, hours)
        own = {k: e[k] for k in ("von", "bis", "pause")}
    if long != regular:
        own = _switched(own, gp, e, kind, long)
    return PlanDay(kind, dict(own), school, long, holiday, hours)


def week_minutes(gp: dict, pp: dict, uid: int, *, holiday: bool) -> int:
    """Summe einer Woche laut Plan (Abgleich mit den Wochenstunden)."""
    return sum(plan_day(gp, pp, i, long=uid in gp["long_days"].get(DAYS[i], []),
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
        self.overrides: dict[tuple[int, str], set[int]] = {}
        self.extra: dict[tuple[int, str], sqlite3.Row] = {}
        if not self.persons:
            return
        gids = {p["group_id"] for p in self.persons}
        for gid in gids:
            self.groups[gid] = [group_plan_dict(r) for r in conn.execute(
                "SELECT * FROM azubi_group_plans WHERE group_id = ? ORDER BY valid_from", (gid,))]
            for r in conn.execute("SELECT day, user_id FROM long_day_overrides WHERE group_id = ?",
                                  (gid,)):
                self.overrides.setdefault((gid, r["day"]), set()).add(r["user_id"])
            for r in conn.execute("SELECT * FROM extra_school_days WHERE group_id = ?", (gid,)):
                self.extra[(gid, r["day"])] = r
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

    def day(self, d: date, at: date | None = None, long: bool | None = None) -> PlanDay | None:
        """Plan am Tag d; `at`: nach dem Stand dieses Datums (Tage vor dem ersten Plan);
        `long`: angenommen, die Person bliebe an diesem Tag lange (oder nicht)."""
        pr = self.pair(at or d)
        if pr is None:
            return None
        gp, pp = pr
        x = self.extra.get((gp["group_id"], d.isoformat()))
        if x:                            # Schultag für alle: niemand ist in der Kanzlei
            return PlanDay(SCHULE, None, x["minutes"], False, None, {"von": x["von"], "bis": x["bis"]})
        usual = gp["long_days"].get(ALL_DAYS[d.weekday()], [])
        if long is None:
            long = self.user_id in self.overrides.get((gp["group_id"], d.isoformat()), usual)
        return plan_day(gp, pp, d.weekday(), long=long, regular=self.user_id in usual,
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
