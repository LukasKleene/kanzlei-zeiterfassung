"""Automatische Prüfung von Abwesenheitsanträgen.

Ergebnis einer Prüfung:
  errors   – harte Fehler; der Antrag kann so nicht gestellt werden
             (z. B. keine Arbeitstage im Zeitraum, Überschneidung mit eigener Abwesenheit).
  problems – Problempunkte für die Partner (level "problem") bzw. Hinweise ("info").
             Sie verhindern den Antrag nicht; die Partner entscheiden.

Fest eingebaut sind die Prüfungen „Urlaubsanspruch“ und „Stellen/Vertretungsgruppen“.
Weitere Regeln stehen in der Tabelle check_rules (kanzleiweit, je Gruppe oder je Person)
und werden über RULE_TYPES ausgewertet. Eine neue Regelart braucht nur eine Funktion mit
@rule_type("name") – Eintragen geht dann über die Oberfläche bzw. /api/check-rules.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from typing import Callable

from .timeutil import local_today
from .vacation import (ACTIVE_STATUS, Person, Request, absence_fraction, fmt_d, fmt_days,
                       fmt_hm, fmt_ranges, has_staffing_limit, iter_dates, user_groups)

RuleFn = Callable[["Context", sqlite3.Row, dict], list[dict]]
RULE_TYPES: dict[str, dict] = {}


def rule_type(name: str, label: str, params: dict[str, str], *,
              param_kinds: dict[str, str] | None = None, needs_group: bool = False,
              help: str = ""):
    """Registriert eine Regelart. params: Feldname -> Beschriftung (für die Oberfläche).

    param_kinds: Feldname -> Eingabeart ("date"); sonst Textfeld.
    needs_group: Regel kann nur für eine Gruppe gelten (nicht kanzleiweit/Person).
    """
    def deco(fn: RuleFn) -> RuleFn:
        RULE_TYPES[name] = {"fn": fn, "label": label, "params": params,
                            "param_kinds": param_kinds or {}, "needs_group": needs_group,
                            "help": help}
        return fn
    return deco


class Context:
    def __init__(self, conn: sqlite3.Connection, req: Request):
        self.conn = conn
        self.req = req
        self.after: dict[int, dict] = {}     # Urlaubskonto je Jahr nach Genehmigung
        self.person = Person(conn, req.user_id)
        self.type = conn.execute("SELECT * FROM absence_types WHERE code = ?",
                                 (req.type_code,)).fetchone()
        # Arbeitstage des Antrags (bei Urlaub ohne Krankheitstage)
        self.days = self.person.days_of(req.as_row(),
                                        exclude_sick=bool(self.type and self.type["counts_vacation"]))

    @property
    def total(self) -> float:
        return sum(self.days.values())


def _problem(code: str, text: str, level: str = "problem") -> dict:
    return {"code": code, "level": level, "text": text}


FOR_PARTNERS = "partner"   # nur für Partner/Verwaltung sichtbar
FOR_SELF = "selbst"        # nur für die antragstellende Person (ohne Partnerrechte)


def problems_for(problems: list[dict], *, full: bool) -> list[dict]:
    """Problempunkte, die eine Person sehen darf.

    full=True: Partner/Verwaltung. full=False: die antragstellende Person selbst. Ältere
    gespeicherte Prüfungen ohne Kennzeichnung enthalten fremde Details; deren
    Vertretungs-Punkte werden Mitarbeitenden daher nicht gezeigt.
    """
    out = []
    for p in problems:
        aud = p.get("audience")
        if full:
            if aud != FOR_SELF:
                out.append(p)
        elif aud == FOR_SELF or (aud is None and p.get("code") != "vertretung"):
            out.append(p)
    return out


def public_label(type_code: str, label: str) -> str:
    """Bezeichnung einer fremden Abwesenheit: Gründe außer Urlaub bleiben vertraulich."""
    return label if type_code == "urlaub" else "abwesend"


def run_checks(conn: sqlite3.Connection, req: Request) -> dict:
    errors: list[str] = []
    problems: list[dict] = []
    if req.end_date < req.start_date:
        return {"days": 0, "errors": ["Das Ende liegt vor dem Beginn."], "problems": []}
    if (req.end_date - req.start_date).days > 366:
        return {"days": 0, "errors": ["Der Zeitraum ist länger als ein Jahr."], "problems": []}
    ctx = Context(conn, req)
    if ctx.type is None or not ctx.type["active"]:
        return {"days": 0, "errors": ["Unbekannte Art der Abwesenheit."], "problems": []}
    if req.start_date == req.end_date and req.start_half and req.end_half:
        errors.append("Bei einem einzelnen Tag bitte nur einmal „halber Tag“ wählen.")
    if ctx.total == 0:
        errors.append("Im gewählten Zeitraum liegen keine Arbeitstage (Wochenende, Feiertag "
                      "oder ohne Sollzeit).")

    # Überschneidung mit eigenen Abwesenheiten. Krankheit darf andere Abwesenheiten
    # überlagern (Krankheit im Urlaub, § 9 BUrlG).
    own = conn.execute(
        f"""SELECT a.*, t.label FROM absences a JOIN absence_types t ON t.code = a.type_code
            WHERE a.user_id = ? AND a.status IN ({",".join("?" * len(ACTIVE_STATUS))})
              AND a.start_date <= ? AND a.end_date >= ? AND a.id != ?""",
        (req.user_id, *ACTIVE_STATUS, req.end_date.isoformat(), req.start_date.isoformat(),
         req.exclude_id or -1)).fetchall()
    for a in own:
        if req.type_code == "krank" and a["type_code"] != "krank":
            problems.append(_problem("krank_im_urlaub",
                f"Überschneidet sich mit {a['label']} ({fmt_d(a['start_date'])}–"
                f"{fmt_d(a['end_date'])}). Krankheitstage werden nicht als Urlaub gezählt.",
                "info"))
            continue
        if _halves_only(a, req):
            continue
        errors.append(f"Für diesen Zeitraum ist schon „{a['label']}“ eingetragen "
                      f"({fmt_d(a['start_date'])}–{fmt_d(a['end_date'])}, {a['status']}).")

    if not errors:
        if ctx.type["counts_vacation"]:
            problems += check_entitlement(ctx)
        if ctx.type["needs_approval"]:
            # Zwei Fassungen: Partner sehen alle Überschneidungen (auch offene Anträge der
            # Kollegen), die antragstellende Person nur genehmigte Abwesenheiten ihrer
            # Gruppenkollegen (nur in Gruppen mit Untergrenze) – ohne Status und ohne Art (außer „Urlaub“).
            problems += check_groups(ctx, ACTIVE_STATUS, audience=FOR_PARTNERS)
            problems += check_groups(ctx, ("genehmigt",), audience=FOR_SELF)
        problems += check_configured_rules(ctx)
        problems += check_own_substitutions(ctx)
        if req.start_date < local_today() and ctx.type["needs_approval"]:
            problems.append(_problem("vergangenheit", "Der Antrag betrifft Tage in der "
                                     "Vergangenheit (Nachtrag).", "info"))
    need = None
    if not errors and ctx.type["needs_approval"]:
        need = substitution_need(ctx)
    return {"days": ctx.total, "errors": errors, "problems": problems,
            "days_by_year": _by_year(ctx.days), "after": ctx.after, "substitution": need}


def _halves_only(a, req: Request) -> bool:
    """Zwei halbe Tage am selben Tag (vormittags/nachmittags) schließen sich nicht aus."""
    if a["start_date"] != a["end_date"] or req.start_date != req.end_date:
        return False
    if a["start_date"] != req.start_date.isoformat():
        return False
    return bool((a["start_half"] or a["end_half"]) and (req.start_half or req.end_half))


def _by_year(days: dict[date, float]) -> dict[int, float]:
    out: dict[int, float] = {}
    for d, f in days.items():
        out[d.year] = out.get(d.year, 0) + f
    return out


# --------------------------------------------------------------- Urlaubsanspruch
def check_entitlement(ctx: Context) -> list[dict]:
    out = []
    for year, n in sorted(_by_year(ctx.days).items()):
        acc = ctx.person.account(year, include_pending=True, extra=ctx.days,
                                 exclude_id=ctx.req.exclude_id)
        if not acc["tracked"]:
            out.append(_problem("anspruch", f"Für {year} wird noch kein Urlaubskonto geführt "
                                "(Erfassung beginnt später).", "info"))
            continue
        base = ctx.person.account(year, extra=ctx.days, exclude_id=ctx.req.exclude_id)
        ctx.after[year] = {"available": base["available"],
                           "will_expire": base["carryover_will_expire"],
                           "expires": base["carryover_expires"]}
        if acc["overdrawn"]:
            others = ""
            if not base["overdrawn"]:
                others = " (erst zusammen mit weiteren offenen Anträgen)"
            out.append(_problem(
                "anspruch",
                f"Urlaubsanspruch {year} reicht nicht{others}: beantragt {fmt_days(n)} Tage, "
                f"es fehlen {fmt_days(acc['shortfall'])} Tage."))
    return out


# ------------------------------------------------------------- feste Arbeitszeiten
Window = tuple[int, int]


def coverage_gaps(span: Window, windows: list[Window | None], need: int) -> list[Window]:
    """Zeiträume innerhalb von span (Minuten seit Mitternacht), in denen weniger als `need`
    der Personen da sind. windows: Arbeitszeit je anwesender Person; None = keine festen
    Zeiten (gilt als den ganzen Tag da). Geplante Pausen werden nicht berücksichtigt
    (Annahme: Pausen werden untereinander abgestimmt)."""
    a, b = span
    points = sorted({a, b} | {x for w in windows if w for x in w if a < x < b})
    gaps: list[list[int]] = []
    for s, e in zip(points, points[1:]):
        n = sum(1 for w in windows if w is None or (w[0] <= s and e <= w[1]))
        if n < need:
            if gaps and gaps[-1][1] == s:
                gaps[-1][1] = e
            else:
                gaps.append([s, e])
    return [(s, e) for s, e in gaps]


def fmt_gaps(gaps: list[Window]) -> str:
    return ", ".join(f"{fmt_hm(s)}–{fmt_hm(e)}" for s, e in gaps) + " Uhr"


def fmt_day_gaps(day_gaps: dict[date, list[Window]]) -> str:
    """{10.12.: [(480, 720)]} -> '10.12. 08:00–12:00 Uhr'"""
    return "; ".join(f"{d.strftime('%d.%m.')} {fmt_gaps(g)}"
                     for d, g in sorted(day_gaps.items()) if g)


# ------------------------------------------------- Stellen / Vertretungsgruppen
def check_groups(ctx: Context, statuses: tuple[str, ...] = ACTIVE_STATUS, *,
                 audience: str = FOR_PARTNERS) -> list[dict]:
    """Überschneidungen mit Abwesenheiten anderer aus denselben Gruppen.

    Hat die antragstellende Person an einem Tag feste Arbeitszeiten und die Gruppe eine
    Mindestbesetzung, wird uhrzeitgenau geprüft: Wer ist in diesem Zeitraum da (feste Zeiten
    der anderen; ohne feste Zeiten gilt jemand als den ganzen Tag da)? Dann zählen auch
    Lücken, die ohne Abwesenheiten anderer entstehen (z. B. Kollegin arbeitet donnerstags
    erst ab 12 Uhr)."""
    conn, req = ctx.conn, ctx.req
    show_status = audience != FOR_SELF
    out = []
    for g in user_groups(conn, req.user_id):
        # Ohne Untergrenze erfährt die antragstellende Person nichts über andere.
        if audience == FOR_SELF and not has_staffing_limit(g):
            continue
        members = conn.execute(
            """SELECT u.id, u.display_name FROM org_group_members m JOIN users u ON u.id = m.user_id
               WHERE m.group_id = ? AND u.active = 1""", (g["id"],)).fetchall()
        others = {m["id"]: m["display_name"] for m in members if m["id"] != req.user_id}
        if not others:
            continue
        limit, min_present = g["max_absent"], g["min_present"]
        timed = min_present is not None and any(ctx.person.window(d) for d in ctx.days)
        absences = conn.execute(
            f"""SELECT a.*, t.label FROM absences a JOIN absence_types t ON t.code = a.type_code
                WHERE a.user_id IN ({",".join("?" * len(others))})
                  AND a.status IN ({",".join("?" * len(statuses))})
                  AND a.start_date <= ? AND a.end_date >= ?""",
            (*others, *statuses, req.end_date.isoformat(),
             req.start_date.isoformat())).fetchall()
        if not absences and not timed:
            continue
        helpers = set(support_members(conn, g["id"], exclude={req.user_id, *others}))
        own_row = conn.execute("SELECT * FROM absences WHERE id = ?",
                               (req.exclude_id,)).fetchone() if req.exclude_id else None
        people = {u: Person(conn, u) for u in others} if timed else {}
        conflict_days: list[date] = []
        overlap_days: list[date] = []
        day_gaps: dict[date, list[Window]] = {}
        involved: dict[int, sqlite3.Row] = {}
        for d in ctx.days:
            absent = {}
            for a in absences:
                if a["start_date"] <= d.isoformat() <= a["end_date"] and absence_fraction(a, d):
                    absent[a["user_id"]] = a
            own_win = ctx.person.window(d) if timed else None
            if not absent and own_win is None:
                continue
            if absent:
                overlap_days.append(d)
            for a in absent.values():
                involved.setdefault(a["id"], a)
            n_absent = len(absent) + 1
            too_many = bool(absent) and limit is not None and n_absent > limit
            # Übergreifende Gruppen (z. B. Auszubildende) zählen nur als bestätigte Vertretung
            # an diesem Tag – für diesen Antrag oder eine der überschneidenden Abwesenheiten.
            subs = [confirmed_substitute(a, d) for a in (own_row, *absent.values())]
            subs = sorted({u for u in subs if u in helpers})
            if own_win is not None:
                present = [p.window(d) for u, p in people.items()
                           if u not in absent and p.workday_fraction(d)]
                present += [Person(conn, u).window(d)
                            for u in _present_ids(conn, subs, d, statuses)]
                gaps = coverage_gaps(own_win, present, min_present)
                too_few = bool(gaps)
                if gaps:
                    day_gaps[d] = gaps
            else:
                too_few = min_present is not None and (
                    len(others) + 1 - n_absent + len(_present_ids(conn, subs, d, statuses))
                ) < min_present
            if (absent and limit is None and min_present is None) or too_many or too_few:
                conflict_days.append(d)
        if not overlap_days and not conflict_days:
            continue
        who = "; ".join(
            f"{others[a['user_id']]} ({public_label(a['type_code'], a['label'])}, "
            + (f"{a['status']}, " if show_status else "")
            + f"{fmt_d(a['start_date'])}–{fmt_d(a['end_date'])})"
            for a in sorted(involved.values(), key=lambda r: r["start_date"]))
        rahmen = []
        if limit is not None:
            rahmen.append(f"höchstens {limit} gleichzeitig abwesend")
        if min_present is not None:
            rahmen.append(f"mindestens {min_present} anwesend")
        rahmen_txt = f" ({', '.join(rahmen)})" if rahmen else ""
        times = fmt_day_gaps({d: day_gaps[d] for d in conflict_days if d in day_gaps})
        times_txt = f" Zu wenige da: {times}." if times else ""
        if conflict_days and who:
            p = _problem(
                "vertretung",
                f"„{g['name']}“{rahmen_txt}: Überschneidung mit {who} an "
                f"{len(conflict_days)} Arbeitstag(en): {fmt_ranges(conflict_days)}.{times_txt}")
        elif conflict_days:
            p = _problem(
                "vertretung",
                f"„{g['name']}“{rahmen_txt}: Während der festen Arbeitszeiten wären zu wenige "
                f"da an {fmt_ranges(conflict_days)}.{times_txt}")
        else:
            p = _problem(
                "vertretung",
                f"„{g['name']}“: Überschneidung mit {who}, aber innerhalb des Rahmens"
                f"{rahmen_txt}.", "info")
        p["audience"] = audience
        out.append(p)
    return out


# --------------------------------------------------------- konfigurierbare Regeln
def applicable_rules(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    group_ids = [g["id"] for g in user_groups(conn, user_id)]
    q = ",".join("?" * len(group_ids)) or "NULL"
    return conn.execute(
        f"""SELECT * FROM check_rules WHERE active = 1 AND (
              (user_id IS NULL AND group_id IS NULL) OR user_id = ? OR group_id IN ({q}))
            ORDER BY id""", (user_id, *group_ids)).fetchall()


def check_configured_rules(ctx: Context) -> list[dict]:
    out = []
    for r in applicable_rules(ctx.conn, ctx.req.user_id):
        spec = RULE_TYPES.get(r["rule_type"])
        if spec is None:
            continue
        try:
            params = json.loads(r["params"] or "{}")
        except ValueError:
            params = {}
        out += spec["fn"](ctx, r, params)
    return out


@rule_type("sperrzeit", "Sperrzeit (kein Urlaub in diesem Zeitraum)",
           {"von": "von (Datum)", "bis": "bis (Datum)", "text": "Hinweistext (optional)"},
           param_kinds={"von": "date", "bis": "date"})
def rule_blackout(ctx: Context, rule: sqlite3.Row, params: dict) -> list[dict]:
    # Gilt nur für genehmigungspflichtige Abwesenheiten (nicht für Krankheit).
    if not ctx.type["needs_approval"]:
        return []
    try:
        von, bis = date.fromisoformat(params["von"]), date.fromisoformat(params["bis"])
    except (KeyError, ValueError):
        return []
    hit = [d for d in ctx.days if von <= d <= bis]
    if not hit:
        return []
    text = params.get("text") or rule["note"] or ""
    return [_problem("sperrzeit", f"Sperrzeit {fmt_d(von)}–{fmt_d(bis)}"
                     f"{': ' + text if text else ''} – betrifft {fmt_ranges(hit)}.")]


# ------------------------------------------------ Vertretung aus der Gruppe
def support_members(conn: sqlite3.Connection, group_id: int, exclude: set[int] = frozenset()
                    ) -> list[int]:
    """Aktive Mitglieder der übergreifend einsetzbaren Gruppen (z. B. Auszubildende)."""
    return [r["user_id"] for r in conn.execute(
        """SELECT DISTINCT m.user_id FROM org_group_support s
           JOIN org_group_members m ON m.group_id = s.support_group_id
           JOIN users u ON u.id = m.user_id
           WHERE s.group_id = ? AND u.active = 1""", (group_id,)) if r["user_id"] not in exclude]


def confirmed_substitute(row, d: date) -> int | None:
    """Person, die für diese Abwesenheit am Tag d als Vertretung bestätigt hat (oder None)."""
    if row is None or row["sub_status"] != "bestaetigt" or not row["sub_user_id"]:
        return None
    days = json.loads(row["sub_days"] or "[]")
    if days and d.isoformat() not in days:
        return None
    return row["sub_user_id"]


def _present_ids(conn: sqlite3.Connection, uids: list[int], d: date,
                 statuses: tuple[str, ...]) -> list[int]:
    """Wer von diesen Personen arbeitet am Tag d und ist nicht abwesend?"""
    if not uids:
        return []
    absent = {r["user_id"] for r in conn.execute(
        f"""SELECT * FROM absences WHERE user_id IN ({",".join("?" * len(uids))})
              AND status IN ({",".join("?" * len(statuses))})
              AND start_date <= ? AND end_date >= ?""",
        (*uids, *statuses, d.isoformat(), d.isoformat())) if absence_fraction(r, d)}
    return [u for u in uids if u not in absent and Person(conn, u).workday_fraction(d)]


def _absent_ids(conn: sqlite3.Connection, user_ids: list[int], d: date,
                exclude_id: int | None = None) -> set[int]:
    """Personen mit Abwesenheit (beantragt oder genehmigt, auch halber Tag) am Tag d."""
    if not user_ids:
        return set()
    rows = conn.execute(
        f"""SELECT * FROM absences WHERE user_id IN ({",".join("?" * len(user_ids))})
              AND status IN ({",".join("?" * len(ACTIVE_STATUS))})
              AND start_date <= ? AND end_date >= ? AND id != ?""",
        (*user_ids, *ACTIVE_STATUS, d.isoformat(), d.isoformat(), exclude_id or -1)).fetchall()
    return {r["user_id"] for r in rows if absence_fraction(r, d)}


def available_on(conn: sqlite3.Connection, uid: int, days: list[date],
                 exclude_id: int | None = None) -> list[date]:
    """Tage aus `days`, an denen die Person NICHT da ist (frei, abwesend, nicht beschäftigt)."""
    p = Person(conn, uid)
    return [d for d in days if not p.workday_fraction(d)
            or uid in _absent_ids(conn, [uid], d, exclude_id)]


# Einstellung je Gruppe (Spalte org_groups.needs_substitute)
SUB_NONE, SUB_ALWAYS, SUB_SHORT = 0, 1, 2
SUB_MODES = {"keine": SUB_NONE, "immer": SUB_ALWAYS, "knapp": SUB_SHORT}


def _short_days(ctx: Context, g: sqlite3.Row) -> dict[date, list[Window]]:
    """Tage, an denen ohne die antragstellende Person zu wenige aus der Gruppe da wären:
    weniger als „mindestens anwesend“ bzw. – ohne diese Grenze – niemand. Gezählt werden nur
    Gruppenmitglieder – übergreifende Gruppen (z. B. Auszubildende) arbeiten auch anderswo und
    müssen deshalb als Vertretung erst zusagen. „Da“ heißt: arbeitet laut Sollzeit und ist nicht
    abwesend (auch kein offener Antrag, kein halber Tag).

    Hat die antragstellende Person an dem Tag feste Arbeitszeiten, wird uhrzeitgenau geprüft:
    Ergebnis sind dann je Tag die Zeiträume, in denen zu wenige da wären (feste Zeiten der
    anderen; ohne feste Zeiten gilt jemand als den ganzen Tag da). Leere Liste = ganzer Tag."""
    conn, req = ctx.conn, ctx.req
    others = [r["user_id"] for r in conn.execute(
        """SELECT m.user_id FROM org_group_members m JOIN users u ON u.id = m.user_id
           WHERE m.group_id = ? AND u.active = 1 AND u.id != ?""", (g["id"], req.user_id))]
    need = max(g["min_present"] or 0, 1)
    people = {u: Person(conn, u) for u in others}
    out: dict[date, list[Window]] = {}
    for d in sorted(ctx.days):
        absent = _absent_ids(conn, others, d, req.exclude_id)
        present = [p for u, p in people.items() if u not in absent and p.workday_fraction(d)]
        own_win = ctx.person.window(d)
        if own_win is not None:
            gaps = coverage_gaps(own_win, [p.window(d) for p in present], need)
            if gaps:
                out[d] = gaps
        elif len(present) < need:
            out[d] = []
    return out


def _covers(win: Window | None, gaps: list[Window]) -> bool:
    return win is None or all(win[0] <= s and e <= win[1] for s, e in gaps)


def substitution_need(ctx: Context) -> dict | None:
    """Muss für diesen Antrag eine Vertretung bestätigen?

    Je Gruppe einstellbar: „keine“, „immer“ (jeder genehmigungspflichtige Antrag) oder
    „knapp“ (nur an Tagen, an denen sonst zu wenige aus der Gruppe da wären, siehe
    _short_days). Vertreten können nur andere Mitglieder dieser Gruppe und Mitglieder der dort
    als übergreifend eingetragenen Gruppen (z. B. Auszubildende), die an allen betroffenen
    Tagen selbst arbeiten und nicht abwesend sind. Ergebnis: Gruppe, Tage, infrage kommende
    Personen.
    """
    conn, req = ctx.conn, ctx.req
    if not ctx.days:
        return None
    need_days: set[date] = set()
    gaps: dict[date, list[Window]] = {}
    groups = []
    for g in user_groups(conn, req.user_id):
        mode = g["needs_substitute"]
        if mode == SUB_ALWAYS:
            hit = sorted(ctx.days)
        elif mode == SUB_SHORT:
            short = _short_days(ctx, g)
            hit = sorted(short)
            for d, gl in short.items():
                gaps[d] = sorted(set(gaps.get(d, [])) | set(gl))
        else:
            hit = []
        if hit:
            groups.append(g)
            need_days.update(hit)
    if not groups:
        return None
    days = sorted(need_days)
    gids = [g["id"] for g in groups]
    gids += [r[0] for r in conn.execute(
        f"""SELECT support_group_id FROM org_group_support
            WHERE group_id IN ({",".join("?" * len(groups))})""", [g["id"] for g in groups])]
    candidates = []
    for u in conn.execute(
            f"""SELECT DISTINCT u.id, u.display_name FROM org_group_members m
                JOIN users u ON u.id = m.user_id
                WHERE m.group_id IN ({",".join("?" * len(gids))}) AND u.active = 1 AND u.id != ?
                ORDER BY u.display_name""", (*gids, req.user_id)):
        if available_on(conn, u["id"], days, req.exclude_id):
            continue
        # Bei festen Zeiten: Wer vertritt, muss zu den fehlenden Zeiten selbst arbeiten.
        if gaps:
            p = Person(conn, u["id"])
            if not all(_covers(p.window(d), gl) for d, gl in gaps.items() if gl):
                continue
        candidates.append({"id": u["id"], "name": u["display_name"]})
    times = fmt_day_gaps({d: g for d, g in gaps.items() if d in need_days})
    return {"group": ", ".join(g["name"] for g in groups), "days": [d.isoformat() for d in days],
            "days_text": fmt_ranges(days) + (f" ({times})" if times else ""),
            "times": {d.isoformat(): [[fmt_hm(a), fmt_hm(b)] for a, b in g]
                      for d, g in gaps.items() if g and d in need_days},
            "candidates": candidates}


def check_own_substitutions(ctx: Context) -> list[dict]:
    """Wer als Vertretung zugesagt hat, bekommt bei eigenem Urlaub an diesen Tagen einen Hinweis."""
    if not ctx.type["needs_approval"]:
        return []
    out = []
    for a in ctx.conn.execute(
            """SELECT a.sub_days, u.display_name FROM absences a JOIN users u ON u.id = a.user_id
               WHERE a.sub_user_id = ? AND a.sub_status = 'bestaetigt'
                 AND a.status IN ('beantragt','genehmigt')
                 AND a.start_date <= ? AND a.end_date >= ?""",
            (ctx.req.user_id, ctx.req.end_date.isoformat(), ctx.req.start_date.isoformat())):
        days = [date.fromisoformat(x) for x in json.loads(a["sub_days"] or "[]")]
        hit = [d for d in days if d in ctx.days]
        if hit:
            out.append(_problem("vertretung_zugesagt",
                                f"Als Vertretung für {a['display_name']} zugesagt an "
                                f"{fmt_ranges(hit)}."))
    return out


__all__ = ["RULE_TYPES", "run_checks", "public_label", "problems_for", "iter_dates"]
