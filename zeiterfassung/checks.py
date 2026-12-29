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

from .langtag import Team, misses_evening
from .timeutil import local_today
from .vacation import (ACTIVE_STATUS, Person, Request, fmt_d, fmt_days, fmt_ranges,
                       has_staffing_limit, iter_dates, user_groups)
from .zeitfenster import (DAY, Window, absence_span, coverage_gaps, fmt_hm, fmt_span, fmt_spans,
                          LUNCH, hm, intersect, is_legacy_half, merge, overlaps,
                          subtract, trim_lunch)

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
    if req.start_date == req.end_date and req.start_time and req.end_time \
            and req.end_time <= req.start_time:
        errors.append("Die Uhrzeit „bis“ muss nach „von“ liegen.")
    if ctx.total == 0:
        errors.append("Im gewählten Zeitraum liegt keine Arbeitszeit (Wochenende, Feiertag, "
                      "ohne Sollzeit oder außerhalb der festen Arbeitszeit).")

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
        if _halves_only(a, req) or _no_time_overlap(a, req):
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
            problems += check_training(ctx)
        problems += check_configured_rules(ctx)
        problems += check_own_substitutions(ctx)
        if req.start_date < local_today() and ctx.type["needs_approval"]:
            problems.append(_problem("vergangenheit", "Der Antrag betrifft Tage in der "
                                     "Vergangenheit (Nachtrag).", "info"))
    need = None
    if not errors and ctx.type["needs_approval"]:
        need = substitution_need(ctx)
    minutes = sum(ctx.person.calc.absence_cost(d, f) for d, f in ctx.days.items())
    return {"days": ctx.total, "minutes": minutes, "errors": errors, "problems": problems,
            "days_by_year": _by_year(ctx.days), "after": ctx.after, "substitution": need}


def _halves_only(a, req: Request) -> bool:
    """Zwei halbe Tage am selben Tag (vormittags/nachmittags) schließen sich nicht aus."""
    if a["start_date"] != a["end_date"] or req.start_date != req.end_date:
        return False
    if a["start_date"] != req.start_date.isoformat():
        return False
    return bool((a["start_half"] or a["end_half"]) and (req.start_half or req.end_half))


def _no_time_overlap(a, req: Request) -> bool:
    """Stundenweise Abwesenheiten am selben Tag, die sich zeitlich nicht überschneiden
    (z. B. 08–12 Uhr Arzttermin, 13–17 Uhr Urlaub)."""
    row = req.as_row()
    for d in iter_dates(max(req.start_date, date.fromisoformat(a["start_date"])),
                        min(req.end_date, date.fromisoformat(a["end_date"]))):
        sa, sr = absence_span(a, d), absence_span(row, d)
        if sa is None or sr is None:
            continue
        if is_legacy_half(a, d) or is_legacy_half(row, d) or overlaps(sa, sr):
            return False
    return True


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


# ------------------------------------------------------------- Auszubildende
def check_training(ctx: Context) -> list[dict]:
    """Ausbildungsplan: Wäre ein langer Tag unbesetzt? Liegen Schultage im Zeitraum?"""
    calc, row, out = ctx.person.calc, ctx.req.as_row(), []
    if not calc.plans.persons:
        return out
    plan = {d: p for d in sorted(ctx.days) if (p := calc.plan_day(d))}
    late = [d for d, p in plan.items() if p.long and misses_evening(p, [row], d)]
    if late:        # Bleibt eine zweite eingeteilte Person da, ist der Tag besetzt
        teams: dict[int, Team] = {}
        for d in list(late):
            gid = calc.plans.pair(d)[0]["group_id"]
            team = teams.get(gid) or teams.setdefault(gid, Team(ctx.conn, gid))
            if team.staffed(d, without=calc.user_id):
                late.remove(d)
    if late:
        out.append(_problem("langer_tag", "Langer Tag wäre nicht besetzt: "
                            + ", ".join(f"{WEEKDAYS[d.weekday()]} {fmt_d(d)} bis {plan[d].times['bis']} Uhr"
                                        for d in late)
                            + ". Bitte tauschen oder Ersatz bestimmen."))
    school = [d for d, p in plan.items() if p.school]
    if school:
        out.append(_problem("berufsschule", f"Berufsschule im Zeitraum: {fmt_ranges(school)}. "
                            "Urlaub oder Freizeitausgleich befreit nicht vom Unterricht.", "info"))
    return out


# ------------------------------------------------------------- Uhrzeiten
def fmt_gaps(gaps: list[Window]) -> str:
    return fmt_spans(gaps)


def fmt_day_gaps(day_gaps: dict[date, list[Window]]) -> str:
    """{10.12.: [(480, 720)]} -> '10.12.2026 08:00–12:00 Uhr'. Aufeinanderfolgende Tage mit
    denselben Zeiten werden zusammengefasst ('03.08.–07.08.2026 ganztägig')."""
    groups: list[tuple[str, list[date]]] = []
    for d in sorted(day_gaps):
        t = fmt_spans(day_gaps[d])
        if groups and groups[-1][0] == t:
            groups[-1][1].append(d)
        else:
            groups.append((t, [d]))
    return "; ".join(f"{fmt_ranges(ds)} {t}" for t, ds in groups)


def own_span(ctx: "Context", d: date) -> tuple[Window | None, bool]:
    """Zeitraum, in dem die antragstellende Person am Tag d fehlt, und ob uhrzeitgenau
    geprüft wird. Uhrzeitgenau heißt: feste Arbeitszeiten oder stundenweise Abwesenheit
    (dann zählt die angenommene Arbeitszeit des Tages, siehe Calculator.work_window).
    Sonst ganzer Tag – andere gelten dann ebenfalls als den ganzen Tag da."""
    row = ctx.req.as_row()
    span = absence_span(row, d)
    if span is None or ctx.person.calc.at_school(d):
        return None, False               # am Schultag fehlt in der Kanzlei niemand
    fixed = ctx.person.window(d)
    if fixed:
        return intersect(span, fixed), True
    if span == DAY or is_legacy_half(row, d):
        return DAY, False
    return intersect(span, ctx.person.calc.work_window(d)), True


def _active_absences(conn: sqlite3.Connection, uids, start: date, end: date,
                     statuses: tuple[str, ...] = ACTIVE_STATUS,
                     exclude_id: int | None = None) -> list[sqlite3.Row]:
    uids = list(uids)
    if not uids:
        return []
    return conn.execute(
        f"""SELECT a.*, t.label FROM absences a JOIN absence_types t ON t.code = a.type_code
            WHERE a.user_id IN ({",".join("?" * len(uids))})
              AND a.status IN ({",".join("?" * len(statuses))})
              AND a.start_date <= ? AND a.end_date >= ? AND a.id != ?""",
        (*uids, *statuses, end.isoformat(), start.isoformat(), exclude_id or -1)).fetchall()


def confirmed_slots(conn: sqlite3.Connection, absence_ids, d: date) -> list[tuple[int, Window]]:
    """Bestätigte Vertretungen am Tag d für diese Abwesenheiten: (Person, Zeitraum)."""
    ids = [i for i in absence_ids if i]
    if not ids:
        return []
    return [(r["user_id"], slot_span(r)) for r in conn.execute(
        f"""SELECT user_id, von, bis FROM absence_sub_slots
            WHERE absence_id IN ({",".join("?" * len(ids))}) AND day = ?
              AND status = 'bestaetigt' AND user_id IS NOT NULL""", (*ids, d.isoformat()))]


def slot_span(r) -> Window:
    return DAY if r["von"] is None else (r["von"], r["bis"])


def _helper_presence(conn, uid: int, d: date, span: Window, statuses, timed: bool) -> list[Window]:
    p = Person(conn, uid)
    pres = p.presence(d, _active_absences(conn, [uid], d, d, statuses), use_window=timed)
    return [w for w in (intersect(x, span) for x in pres) if w]


# ------------------------------------------------- Stellen / Vertretungsgruppen
def check_groups(ctx: Context, statuses: tuple[str, ...] = ACTIVE_STATUS, *,
                 audience: str = FOR_PARTNERS) -> list[dict]:
    """Überschneidungen mit Abwesenheiten anderer aus denselben Gruppen.

    Uhrzeitgenau (feste Arbeitszeiten oder stundenweise Abwesenheit, siehe own_span): Wer
    ist in dem Zeitraum da, in dem die antragstellende Person fehlt? Abwesenheiten anderer
    zählen nur, soweit sie sich zeitlich überschneiden (vormittags/nachmittags schließt sich
    nicht aus). Bei Unterschreitung der Mindestbesetzung nennt der Hinweis die genauen
    Zeiten („ganztägig“, „08:00–12:00 Uhr“, „ab 12:00 Uhr“)."""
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
        absences = _active_absences(conn, others, req.start_date, req.end_date, statuses)
        if not absences and min_present is None:
            continue
        helpers = set(support_members(conn, g["id"], exclude={req.user_id, *others}))
        people = {u: Person(conn, u) for u in others}
        conflict_days: list[date] = []
        overlap_days: list[date] = []
        day_gaps: dict[date, list[Window]] = {}
        involved: dict[int, sqlite3.Row] = {}
        for d in sorted(ctx.days):
            span, timed = own_span(ctx, d)
            if span is None:
                continue
            absent = {}
            for a in absences:
                sp = absence_span(a, d)
                if sp is None or not people[a["user_id"]].workday_fraction(d):
                    continue
                if timed and not is_legacy_half(a, d) and not overlaps(sp, span):
                    continue
                absent[a["user_id"]] = a
            if absent:
                overlap_days.append(d)
            for a in absent.values():
                involved.setdefault(a["id"], a)
            too_many = bool(absent) and limit is not None and len(absent) + 1 > limit
            too_few = False
            if min_present is not None:
                pres = [p.presence(d, absences, use_window=timed) for p in people.values()]
                # Übergreifende Gruppen (z. B. Auszubildende) und einzeln Berechtigte zählen nur
                # als bestätigte Vertretung in diesem Zeitraum – für diesen Antrag oder eine
                # der überschneidenden Abwesenheiten.
                for uid, sspan in confirmed_slots(conn, (req.exclude_id, *(a["id"] for a in absent.values())), d):
                    if uid in helpers:
                        pres.append(_helper_presence(conn, uid, d, sspan, statuses, timed))
                gaps = trim_lunch(coverage_gaps(span, [p for p in pres if p], min_present))
                if span == DAY and confirmed_slots(conn, (req.exclude_id,), d):
                    # Vertretung mit Uhrzeiten eingetragen: außerhalb der Arbeitszeit der
                    # antragstellenden Person fehlt niemand.
                    work = ctx.person.calc.work_window(d)
                    gaps = [x for x in gaps if x == DAY or overlaps(x, work)]
                if gaps:
                    too_few = True
                    day_gaps[d] = gaps
            if (absent and limit is None and min_present is None) or too_many or too_few:
                conflict_days.append(d)
        if not overlap_days and not conflict_days:
            continue
        who = "; ".join(
            f"{others[a['user_id']]} ({public_label(a['type_code'], a['label'])}, "
            + (f"{a['status']}, " if show_status else "")
            + f"{_period_short(a)})"
            for a in sorted(involved.values(), key=lambda r: r["start_date"]))
        rahmen = []
        if limit is not None:
            rahmen.append(f"höchstens {limit} gleichzeitig abwesend")
        if min_present is not None:
            rahmen.append(f"mindestens {min_present} anwesend")
        rahmen_txt = f" ({', '.join(rahmen)})" if rahmen else ""
        times = fmt_day_gaps({d: day_gaps[d] for d in conflict_days if d in day_gaps})
        times_txt = f" Mindestbesetzung unterschritten: {times}." if times else ""
        if conflict_days and who:
            p = _problem(
                "vertretung",
                f"„{g['name']}“{rahmen_txt}: Überschneidung mit {who} an "
                f"{len(conflict_days)} Arbeitstag(en): {fmt_ranges(conflict_days)}.{times_txt}")
        elif conflict_days:
            p = _problem(
                "vertretung",
                f"„{g['name']}“{rahmen_txt}: Es wären zu wenige da.{times_txt}")
        else:
            p = _problem(
                "vertretung",
                f"„{g['name']}“: Überschneidung mit {who}, aber innerhalb des Rahmens"
                f"{rahmen_txt}.", "info")
        p["audience"] = audience
        out.append(p)
    return out


def _period_short(a) -> str:
    """Zeitraum einer Abwesenheit, bei stundenweiser Abwesenheit mit Uhrzeit."""
    s, e = str(a["start_date"]), str(a["end_date"])
    st, et = a["start_time"] if "start_time" in a.keys() else None, \
        a["end_time"] if "end_time" in a.keys() else None
    if s == e:
        txt = fmt_d(s)
        if st or et:
            txt += " " + fmt_span((hm(st) or 0, hm(et) or DAY[1]))
        elif a["start_half"] or a["end_half"]:
            txt += " halber Tag"
        return txt
    return (f"{fmt_d(s)}{' ab ' + st if st else ''}–{fmt_d(e)}{' bis ' + et if et else ''}")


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
    """Wer darf in dieser Gruppe vertreten, ohne Mitglied zu sein? Aktive Mitglieder der
    übergreifend einsetzbaren Gruppen (z. B. Auszubildende) und einzeln als
    vertretungsberechtigt eingetragene Personen. Sie zählen erst nach ihrer Zusage mit."""
    rows = conn.execute(
        """SELECT m.user_id FROM org_group_support s
           JOIN org_group_members m ON m.group_id = s.support_group_id
           JOIN users u ON u.id = m.user_id
           WHERE s.group_id = ? AND u.active = 1
           UNION
           SELECT su.user_id FROM org_group_support_users su JOIN users u ON u.id = su.user_id
           WHERE su.group_id = ? AND u.active = 1""", (group_id, group_id)).fetchall()
    return sorted({r["user_id"] for r in rows} - set(exclude))


# Beim ganzen Tag ist die genaue Arbeitszeit der abwesenden Person nicht bekannt (nur angenommen).
# Wer feste Zeiten hat, darf deshalb bis zu einer Stunde später kommen bzw. früher gehen.
OPEN_TOLERANCE = 60


def cover_windows(conn: sqlite3.Connection, uid: int, d: date, work: Window,
                  exclude_id: int | None = None) -> list[dict]:
    """Zeiträume, in denen die Person am Tag d vertreten kann: ihre Arbeitszeit (feste Zeiten
    bzw. ganzer Tag) ohne eigene Abwesenheiten, auch offene Anträge. Die Mittagspause muss
    niemand abdecken; sie verbindet deshalb Vormittag und Nachmittag.

    work: (angenommene) Arbeitszeit der abwesenden Person. from_start/to_end: Reicht der
    Zeitraum für „ab Arbeitsbeginn“ bzw. „bis Arbeitsende“? feierabend: reguläres
    Arbeitsende, wenn der Zeitraum damit endet (und nicht wegen einer Abwesenheit), sonst None."""
    p = Person(conn, uid)
    parts = p.presence(d, _active_absences(conn, [uid], d, d, exclude_id=exclude_id))
    if not parts:
        return []
    begin, end = p.window(d) or DAY
    starts, ends = {begin}, {end}      # hier endet die Arbeitszeit, nicht wegen Abwesenheit
    if LUNCH[0] <= end < LUNCH[1]:
        ends.add(LUNCH[1])             # merge() verlängert den Vormittag um die Mittagspause
    out = []
    for s, e in merge([*parts, LUNCH]):
        if (s, e) == LUNCH:
            continue
        out.append({"von": s, "bis": e,
                    "from_start": s <= work[0] or (s in starts and s <= work[0] + OPEN_TOLERANCE),
                    "to_end": e >= work[1] or (e in ends and e >= work[1] - OPEN_TOLERANCE),
                    "feierabend": end if e in ends and end < DAY[1] else None})
    return out


def fits(windows: list[dict], span: Window, *, regular: bool = False) -> bool:
    """Darf die Person mit diesen Zeiträumen (cover_windows) `span` vertreten? 0 bzw. 24 Uhr
    heißt „ab Arbeitsbeginn“ bzw. „bis Arbeitsende“. Gleiche Regel in app.js (slotFits).

    Ein früheres reguläres Arbeitsende steht nicht entgegen; ob es passt, entscheidet die
    Person mit ihrer Zusage. regular=True: nur, wer laut Arbeitszeit bis zum Schluss da ist."""
    s, e = span
    for w in windows:
        ok_start = w["von"] <= s if s > 0 else w["from_start"] and w["von"] <= max(e - 60, 0)
        ok_end = w["bis"] >= e if e < DAY[1] else w["to_end"] and w["bis"] >= min(s + 60, DAY[1])
        ok_end = ok_end or (not regular and w["feierabend"] is not None)
        if ok_start and ok_end:
            return True
    return False


def can_cover(conn: sqlite3.Connection, uid: int, d: date, span: Window | None, *,
              absent_id: int, exclude_id: int | None = None) -> bool:
    """Darf die Person am Tag d im Zeitraum `span` (None/DAY = ganzer Tag) für absent_id
    einspringen (siehe fits)?"""
    work = Person(conn, absent_id).calc.work_window(d)
    return fits(cover_windows(conn, uid, d, work, exclude_id), span or DAY)


# Einstellung je Gruppe (Spalte org_groups.needs_substitute)
SUB_NONE, SUB_ALWAYS, SUB_SHORT = 0, 1, 2
SUB_MODES = {"keine": SUB_NONE, "immer": SUB_ALWAYS, "knapp": SUB_SHORT}


def _short_days(ctx: Context, g: sqlite3.Row) -> dict[date, list[Window]]:
    """Zeiträume je Tag, in denen ohne die antragstellende Person zu wenige aus der Gruppe da
    wären: weniger als „mindestens anwesend“ bzw. – ohne diese Grenze – niemand. Gezählt
    werden nur Gruppenmitglieder – übergreifend Einsetzbare (z. B. Auszubildende) arbeiten auch
    anderswo und müssen deshalb als Vertretung erst zusagen. Abwesenheiten anderer (auch
    offene Anträge) zählen mit ihren Uhrzeiten. DAY = ganzer Tag."""
    conn, req = ctx.conn, ctx.req
    others = [r["user_id"] for r in conn.execute(
        """SELECT m.user_id FROM org_group_members m JOIN users u ON u.id = m.user_id
           WHERE m.group_id = ? AND u.active = 1 AND u.id != ?""", (g["id"], req.user_id))]
    need = max(g["min_present"] or 0, 1)
    people = [Person(conn, u) for u in others]
    absences = _active_absences(conn, others, req.start_date, req.end_date,
                                exclude_id=req.exclude_id)
    out: dict[date, list[Window]] = {}
    for d in sorted(ctx.days):
        span, timed = own_span(ctx, d)
        if span is None:
            continue
        pres = [p.presence(d, absences, use_window=timed) for p in people]
        gaps = trim_lunch(coverage_gaps(span, [x for x in pres if x], need))
        if gaps:
            out[d] = gaps
    return out


def slot_key(day: str, span: Window | None) -> str:
    if span is None or span == DAY:
        return f"{day}|"
    return f"{day}|{span[0]}-{span[1]}"


def slot_text(day: str, span: Window | None) -> str:
    d = date.fromisoformat(day)
    return f"{WEEKDAYS[d.weekday()]} {fmt_d(d)}, {fmt_span(span)}"


WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def personal_substitutes(conn: sqlite3.Connection, user_id: int) -> list[int]:
    """Wer darf diese Person laut Eintrag bei der Person vertreten (nur Aktive)?"""
    return [r["substitute_id"] for r in conn.execute(
        """SELECT s.substitute_id FROM user_substitutes s JOIN users u ON u.id = s.substitute_id
           WHERE s.user_id = ? AND u.active = 1""", (user_id,))]


def substitution_need(ctx: Context) -> dict | None:
    """Muss für diesen Antrag eine Vertretung bestätigen – und für welche Zeitbereiche?

    Direkt bei der Person einstellbar (users.needs_substitute): immer, für die ganze
    Abwesenheit; vertreten dürfen die dort eingetragenen Personen (user_substitutes).
    Je Gruppe einstellbar: „keine“, „immer“ (die ganze Abwesenheit) oder „knapp“ (nur die
    Zeiten, in denen sonst zu wenige aus der Gruppe da wären, siehe _short_days). Ergebnis
    sind Zeitbereiche (je Tag ganztägig oder mit Uhrzeit). Je Zeitbereich kommen andere
    Mitglieder dieser Gruppe, Mitglieder der übergreifenden Gruppen (z. B. Auszubildende) und
    einzeln Vertretungsberechtigte infrage, die in diesem Zeitbereich selbst da sind; ein
    früheres reguläres Arbeitsende steht nicht entgegen (siehe fits). Die
    Mittagspause (LUNCH) muss nicht vertreten werden. Ein Zeitbereich darf beim Anfragen frei
    aufgeteilt werden (z. B. vormittags A, ab 14 Uhr B); „people“ sagt, wer wann kann.
    „candidates“ sind die, die alle Zeitbereiche übernehmen könnten.
    """
    conn, req = ctx.conn, ctx.req
    if not ctx.days:
        return None
    spans: dict[date, list[Window]] = {}
    groups = []
    labels = []                          # wofür die Vertretung nötig ist: Person und/oder Gruppen

    def whole_absence() -> dict[date, list[Window]]:
        hit = {}
        for d in ctx.days:
            span, _ = own_span(ctx, d)
            ws = trim_lunch([span]) if span else []
            if ws:
                hit[d] = ws
        return hit

    me = conn.execute("SELECT display_name, needs_substitute FROM users WHERE id = ?",
                      (req.user_id,)).fetchone()
    personal = whole_absence() if me["needs_substitute"] else {}
    if personal:
        labels.append(me["display_name"])
        spans.update(personal)
    for g in user_groups(conn, req.user_id):
        mode = g["needs_substitute"]
        hit: dict[date, list[Window]] = {}
        if mode == SUB_ALWAYS:
            hit = whole_absence()
        elif mode == SUB_SHORT:
            hit = _short_days(ctx, g)
        if hit:
            groups.append(g)
            labels.append(g["name"])
            for d, ws in hit.items():
                spans[d] = merge(spans.get(d, []) + ws)
    if not labels:
        return None
    gids = [g["id"] for g in groups]
    pool_ids = {r["user_id"] for r in conn.execute(
        f"""SELECT m.user_id FROM org_group_members m JOIN users u ON u.id = m.user_id
            WHERE m.group_id IN ({",".join("?" * len(gids))}) AND u.active = 1""", gids)}
    for gid in gids:
        pool_ids.update(support_members(conn, gid))
    if personal:
        pool_ids.update(personal_substitutes(conn, req.user_id))
    pool_ids.discard(req.user_id)
    names = {}
    if pool_ids:
        names = {r["id"]: r["display_name"] for r in conn.execute(
            f"SELECT id, display_name FROM users WHERE id IN ({','.join('?' * len(pool_ids))})",
            list(pool_ids))}
    order = sorted(names, key=lambda u: names[u].lower())
    slots = []
    for d in sorted(spans):
        work = ctx.person.calc.work_window(d)
        windows = {u: cover_windows(conn, u, d, work, req.exclude_id) for u in order}
        for w in spans[d]:
            span = None if w == DAY else w
            iso = d.isoformat()
            cands = [u for u in order if fits(windows[u], w)]
            slots.append({"key": slot_key(iso, span), "day": iso,
                          "von": fmt_hm(span[0]) if span else None,
                          "bis": fmt_hm(span[1]) if span else None,
                          "text": slot_text(iso, span),
                          "candidates": [{"id": u, "name": names[u]} for u in cands],
                          # für die Aufteilung des Zeitbereichs: wer kann wann?
                          "work": list(work),
                          "people": [{"id": u, "name": names[u], "windows": windows[u]}
                                     for u in order
                                     if fits(windows[u], w)
                                     or any(overlaps((x["von"], x["bis"]), part)
                                            for x in windows[u] for part in subtract([w], LUNCH))]})
    all_ids = set(order)
    for sl in slots:
        all_ids &= {c["id"] for c in sl["candidates"]}
    days = sorted(spans)
    times = {d: ws for d, ws in spans.items() if any(w != DAY for w in ws)}
    tt = fmt_day_gaps(times)
    return {"group": ", ".join(labels), "days": [d.isoformat() for d in days],
            "days_text": fmt_ranges(days) + (f" ({tt})" if tt else ""),
            "times": {d.isoformat(): [[fmt_hm(a), fmt_hm(b)] for a, b in ws if (a, b) != DAY]
                      for d, ws in times.items()},
            "slots": slots, "lunch": [fmt_hm(LUNCH[0]), fmt_hm(LUNCH[1])],
            "candidates": [{"id": u, "name": names[u]} for u in order if u in all_ids]}


def check_own_substitutions(ctx: Context) -> list[dict]:
    """Wer als Vertretung zugesagt hat, bekommt bei eigener Abwesenheit in diesen Zeiten einen
    Hinweis."""
    if not ctx.type["needs_approval"]:
        return []
    out: dict[str, list[str]] = {}
    for r in ctx.conn.execute(
            """SELECT s.day, s.von, s.bis, u.display_name FROM absence_sub_slots s
               JOIN absences a ON a.id = s.absence_id JOIN users u ON u.id = a.user_id
               WHERE s.user_id = ? AND s.status = 'bestaetigt'
                 AND a.status IN ('beantragt','genehmigt') AND s.day BETWEEN ? AND ?""",
            (ctx.req.user_id, ctx.req.start_date.isoformat(), ctx.req.end_date.isoformat())):
        d = date.fromisoformat(r["day"])
        if d not in ctx.days:
            continue
        mine = absence_span(ctx.req.as_row(), d)
        span = slot_span(r)
        if mine is None or not any(overlaps(mine, x) for x in subtract([span], LUNCH)):
            continue
        out.setdefault(r["display_name"], []).append(
            fmt_d(d) + ("" if span == DAY else " " + fmt_span(span)))
    return [_problem("vertretung_zugesagt",
                     f"Als Vertretung für {name} zugesagt: {', '.join(when)}.")
            for name, when in out.items()]


def early_end(conn: sqlite3.Connection, uid: int, d: date, span: Window, absent_id: int) -> str | None:
    """Reguläres Arbeitsende der Vertretung („15:00“), wenn es vor dem Ende von `span` liegt."""
    work = Person(conn, absent_id).calc.work_window(d)
    window = Person(conn, uid).window(d)
    end = trim_lunch([(span[0], work[1])]) if span[1] == DAY[1] and work[1] > span[0] else [span]
    if window and end and window[1] < end[-1][1]:
        return fmt_hm(window[1])
    return None


__all__ = ["RULE_TYPES", "run_checks", "public_label", "problems_for", "iter_dates"]
