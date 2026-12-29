"""Lange Tage der Auszubildenden: Wer bleibt wann lange, wo fehlt jemand, wer tauscht mit wem?

Eingeteilt werden je Wochentag bis zu zwei Personen; besetzt ist der Tag schon mit einer
(Wunsch Alexander 29.12.2026). Die Einteilung steht im Gruppenplan (ausbildung.py), auch in den Schulferien
unverändert. Für einzelne Tage gilt stattdessen long_day_overrides: nach einem bestätigten
Tausch oder wenn Partner bzw. Verwaltung Ersatz bestimmen.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

from .ausbildung import ALL_DAYS, PlanDay, group_plan_dict
from .calc import Calculator
from .holidays import holiday_name
from .notify import notify, partner_ids, resolve
from .timeutil import local_today, now_utc, to_db
from .zeitfenster import absence_span, hm, is_legacy_half, overlaps

WD = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
MAX_PEOPLE = 2                    # so viele Personen lassen sich je langem Tag einteilen
NOTICE_DAYS = 366                 # so weit im Voraus werden Lücken gemeldet


def day_text(d: date | str) -> str:
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return f"{WD[d.weekday()]} {d:%d.%m.%Y}"


def misses_evening(plan: PlanDay, absences, d: date) -> bool:
    """Fehlt die Person am Ende ihres (langen) Tages? Entscheidend ist die letzte Stunde."""
    w = plan.window
    if w is None:
        return False
    for a in absences:
        span = absence_span(a, d)
        if span and (is_legacy_half(a, d) or overlaps(span, (w[1] - 60, w[1]))):
            return True
    return False


class Team:
    """Lange Tage einer Gruppe; lädt Personen und Abwesenheiten bei Bedarf und merkt sie sich."""

    def __init__(self, conn: sqlite3.Connection, group_id: int):
        self.conn, self.gid = conn, group_id
        self.names = {r["id"]: r["display_name"] for r in conn.execute(
            """SELECT DISTINCT u.id, u.display_name FROM users u
               JOIN azubi_person_plans p ON p.user_id = u.id
               WHERE p.group_id = ? AND u.active = 1 ORDER BY u.display_name""", (group_id,))}
        self.calcs = {u: Calculator(conn, u) for u in self.names}
        self.specials = {r["date"]: r["target_factor"] for r in conn.execute(
            "SELECT date, target_factor FROM special_days")}
        self.overrides: dict[str, list[int]] = {}
        for r in conn.execute("SELECT day, user_id FROM long_day_overrides WHERE group_id = ? "
                              "ORDER BY rowid", (group_id,)):
            self.overrides.setdefault(r["day"], []).append(r["user_id"])
        self.plans = [group_plan_dict(r) for r in conn.execute(
            "SELECT * FROM azubi_group_plans WHERE group_id = ? ORDER BY valid_from", (group_id,))]
        self.school_days = {r["day"]: r["name"] or "Schultag" for r in conn.execute(
            "SELECT day, name FROM extra_school_days WHERE group_id = ?", (group_id,))}
        self._abs: dict[int, list] = {}

    def group_plan(self, d: date) -> dict | None:
        rows = [p for p in self.plans if p["valid_from"] <= d.isoformat()]
        return rows[-1] if rows else None

    def absences(self, uid: int) -> list:
        if uid not in self._abs:
            self._abs[uid] = self.conn.execute(
                "SELECT * FROM absences WHERE user_id = ? AND status = 'genehmigt'",
                (uid,)).fetchall()
        return self._abs[uid]

    def person(self, uid: int, d: date, long: bool | None = None) -> PlanDay | None:
        """Plan der Person am Tag d, sofern sie in dieser Gruppe und beschäftigt ist.
        `long`: angenommen, sie bliebe an dem Tag lange."""
        calc = self.calcs.get(uid)
        if calc is None or not calc._employed(d):
            return None
        pr = calc.plans.pair(d)
        return calc.plan_day(d, long) if pr and pr[0]["group_id"] == self.gid else None

    def needed(self, d: date) -> bool:
        """Mo–Fr, kein Feiertag, kein (halber) Sondertag, kein Schultag für alle, Plan gilt schon."""
        return (d.weekday() < 5 and not holiday_name(d) and d.isoformat() not in self.school_days
                and self.specials.get(d.isoformat(), 1) >= 1 and self.group_plan(d) is not None)

    def assigned(self, d: date) -> list[int]:
        gp = self.group_plan(d)
        return self.overrides.get(d.isoformat(),
                                  gp["long_days"].get(ALL_DAYS[d.weekday()], []) if gp else [])

    def unable(self, uid: int, d: date) -> str | None:
        """Warum kann die Person am Tag d nicht lange bleiben? None = sie kann."""
        p = self.person(uid, d, True)
        if p is None:
            return "nicht im Plan"
        if p.window is None:
            return "Berufsschule" if p.kind == "schule" else "frei"
        if misses_evening(p, self.absences(uid), d):
            return "abwesend"
        if p.window[1] < hm(self.group_plan(d)["long"]["bis"]):
            return f"laut Plan nur bis {p.times['bis']} Uhr da"
        return None

    def staffed(self, d: date, without: int | None = None) -> bool:
        """Bleibt an dem Tag wenigstens eine eingeteilte Person lange (außer `without`)?"""
        return any(u != without and not self.unable(u, d) for u in self.assigned(d))

    def gap(self, d: date) -> dict | None:
        """Ist der lange Tag unbesetzt? {"reason", "names"} oder None. Eine Person genügt."""
        if not self.needed(d) or self.staffed(d):
            return None
        who = self.assigned(d)
        if not who:
            return {"reason": "niemand eingeteilt", "names": ""}
        whys = [self.unable(u, d) for u in who]
        return {"reason": "abwesend" if "abwesend" in whys else whys[0],
                "names": " und ".join(self.names.get(u, "nicht im Plan") for u in who)}


def group_ids(conn: sqlite3.Connection) -> list[int]:
    return [r[0] for r in conn.execute("SELECT DISTINCT group_id FROM azubi_group_plans")]


# --------------------------------------------------------------- Lücken melden
def sync_gaps(conn: sqlite3.Connection) -> None:
    """Partner und Verwaltung über lange Tage informieren, die durch eine Abwesenheit frei
    werden. Je Gruppe gibt es höchstens eine Nachricht mit allen offenen Tagen: Kommt einer
    dazu, erscheint sie neu; sind alle besetzt, verschwindet sie. Dass für einen Wochentag
    gar niemand (oder jemand in der Schule) eingeteilt ist, zeigt nur die Planseite – das ist
    ein Eintrag im Plan und kein Ausfall."""
    today = local_today()
    for gid in group_ids(conn):
        team = Team(conn, gid)
        days = {today + timedelta(days=i) for u in team.names for a in team.absences(u)
                for i in _offsets(a, today)}
        open_days = {d.isoformat(): g for d in sorted(days)
                     if (g := team.gap(d)) and g["reason"] == "abwesend"}
        known = {r["day"] for r in conn.execute(
            "SELECT day FROM long_day_gap_notices WHERE group_id = ?", (gid,))}
        if set(open_days) == known:
            continue
        ref = f"langtag:{gid}"
        lines = [f"{day_text(d)} ({g['names']})" for d, g in open_days.items()]
        more = f" und {len(lines) - 10} weitere" if len(lines) > 10 else ""
        title = ("Langer Tag nicht besetzt" if len(lines) == 1
                 else f"{len(lines)} lange Tage nicht besetzt")
        body = f"{', '.join(lines[:10])}{more}. Bitte Ersatz bestimmen."
        first = next(iter(open_days), today.isoformat())
        link = f"#/ausbildung?woche={first}"
        if set(open_days) - known:
            resolve(conn, ref)
            admins = [r[0] for r in conn.execute(
                "SELECT id FROM users WHERE is_admin = 1 AND active = 1")]
            notify(conn, [*partner_ids(conn), *admins], kind="langer_tag_offen", ref=ref,
                   title=title, body=body, link=link)
        elif open_days:
            conn.execute("UPDATE notifications SET title = ?, body = ?, link = ? WHERE ref = ?",
                         (title, body, link, ref))
        else:
            resolve(conn, ref)
        conn.execute("DELETE FROM long_day_gap_notices WHERE group_id = ?", (gid,))
        conn.executemany("INSERT INTO long_day_gap_notices (group_id, day) VALUES (?, ?)",
                         [(gid, d) for d in open_days])


def _offsets(a, today: date) -> range:
    s = (date.fromisoformat(a["start_date"]) - today).days
    e = (date.fromisoformat(a["end_date"]) - today).days
    return range(max(0, s), min(NOTICE_DAYS, e) + 1)


# --------------------------------------------------------------------- Tausch
def swap_problem(team: Team, requester: int, partner: int, give: date, take: date | None
                 ) -> str | None:
    """Warum geht dieser Tausch nicht? None = er geht. Gründe anderer bleiben allgemein."""
    today = local_today()
    if requester == partner:
        return "Bitte eine andere Person auswählen."
    if partner not in team.names or requester not in team.names:
        return "Diese Person gehört nicht zum Plan."
    for d in filter(None, (give, take)):
        if d < today:
            return f"{day_text(d)} liegt in der Vergangenheit."
        if not team.needed(d):
            return f"Am {day_text(d)} gibt es keinen langen Tag."
    if requester not in team.assigned(give):
        return f"Der lange Tag am {day_text(give)} ist nicht (mehr) bei der anfragenden Person."
    if partner in team.assigned(give):
        return f"{team.names[partner]} ist am {day_text(give)} schon eingeteilt."
    if team.unable(partner, give):
        return f"{team.names[partner]} ist am {day_text(give)} nachmittags nicht in der Kanzlei."
    if take is not None:
        if partner not in team.assigned(take):
            return f"Der lange Tag am {day_text(take)} ist nicht (mehr) bei {team.names[partner]}."
        if requester in team.assigned(take):
            return f"Die anfragende Person ist am {day_text(take)} schon eingeteilt."
        if team.unable(requester, take):
            return (f"{team.names.get(requester, 'Die anfragende Person')} ist am "
                    f"{day_text(take)} nachmittags nicht in der Kanzlei.")
    return None


def set_override(conn: sqlite3.Connection, gid: int, d: date, uids: list[int]) -> None:
    """Einzelnen langen Tag umbesetzen ([] = wieder nach Wochenplan)."""
    conn.execute("DELETE FROM long_day_overrides WHERE group_id = ? AND day = ?",
                 (gid, d.isoformat()))
    conn.executemany("INSERT INTO long_day_overrides (group_id, day, user_id) VALUES (?, ?, ?)",
                     [(gid, d.isoformat(), u) for u in uids])


def replace_person(conn: sqlite3.Connection, team: Team, d: date, old: int, new: int) -> None:
    """Tausch: `new` bleibt an diesem Tag statt `old` lange; eine zweite Person bleibt eingeteilt."""
    set_override(conn, team.gid, d, [new if u == old else u for u in team.assigned(d)])


def swap_ref(swap_id: int) -> str:
    return f"tausch:{swap_id}"


def drop_stale_swaps(conn: sqlite3.Connection, gid: int) -> None:
    """Offene Anfragen, die nach einer Änderung nicht mehr möglich sind, schließen."""
    rows = conn.execute("SELECT * FROM long_day_swaps WHERE group_id = ? AND status = 'offen'",
                        (gid,)).fetchall()
    if not rows:
        return
    team = Team(conn, gid)
    for r in rows:
        why = swap_problem(team, r["requester_id"], r["partner_id"],
                           date.fromisoformat(r["give_day"]),
                           date.fromisoformat(r["take_day"]) if r["take_day"] else None)
        if why is None:
            continue
        conn.execute("UPDATE long_day_swaps SET status = 'hinfaellig', decided_at = ? WHERE id = ?",
                     (to_db(now_utc()), r["id"]))
        resolve(conn, swap_ref(r["id"]))
        notify(conn, [r["requester_id"]], kind="tausch_hinfaellig",
               title=f"Tauschanfrage für {day_text(r['give_day'])} hat sich erledigt",
               body=why, link="#/ausbildung")
