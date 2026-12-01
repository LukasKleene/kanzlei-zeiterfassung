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
                       fmt_ranges, iter_dates, user_groups)

RuleFn = Callable[["Context", sqlite3.Row, dict], list[dict]]
RULE_TYPES: dict[str, dict] = {}


def rule_type(name: str, label: str, params: dict[str, str], *,
              param_kinds: dict[str, str] | None = None, needs_group: bool = False,
              help: str = ""):
    """Registriert eine Regelart. params: Feldname -> Beschriftung (für die Oberfläche).

    param_kinds: Feldname -> Eingabeart ("date", "group"); sonst Textfeld.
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
            # Gruppenkollegen – ohne Status und ohne Art (außer „Urlaub“).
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


# ------------------------------------------------- Stellen / Vertretungsgruppen
def check_groups(ctx: Context, statuses: tuple[str, ...] = ACTIVE_STATUS, *,
                 audience: str = FOR_PARTNERS) -> list[dict]:
    conn, req = ctx.conn, ctx.req
    show_status = audience != FOR_SELF
    out = []
    for g in user_groups(conn, req.user_id):
        members = conn.execute(
            """SELECT u.id, u.display_name FROM org_group_members m JOIN users u ON u.id = m.user_id
               WHERE m.group_id = ? AND u.active = 1""", (g["id"],)).fetchall()
        others = {m["id"]: m["display_name"] for m in members if m["id"] != req.user_id}
        if not others:
            continue
        absences = conn.execute(
            f"""SELECT a.*, t.label FROM absences a JOIN absence_types t ON t.code = a.type_code
                WHERE a.user_id IN ({",".join("?" * len(others))})
                  AND a.status IN ({",".join("?" * len(statuses))})
                  AND a.start_date <= ? AND a.end_date >= ?""",
            (*others, *statuses, req.end_date.isoformat(),
             req.start_date.isoformat())).fetchall()
        if not absences:
            continue
        limit, min_present = g["max_absent"], g["min_present"]
        conflict_days: list[date] = []
        overlap_days: list[date] = []
        involved: dict[int, sqlite3.Row] = {}
        for d in ctx.days:
            absent = {}
            for a in absences:
                if a["start_date"] <= d.isoformat() <= a["end_date"] and absence_fraction(a, d):
                    absent[a["user_id"]] = a
            if not absent:
                continue
            overlap_days.append(d)
            for a in absent.values():
                involved.setdefault(a["id"], a)
            n_absent = len(absent) + 1
            too_many = limit is not None and n_absent > limit
            too_few = min_present is not None and (len(others) + 1 - n_absent) < min_present
            if (limit is None and min_present is None) or too_many or too_few:
                conflict_days.append(d)
        if not overlap_days:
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
        if conflict_days:
            p = _problem(
                "vertretung",
                f"„{g['name']}“{rahmen_txt}: Überschneidung mit {who} an "
                f"{len(conflict_days)} Arbeitstag(en): {fmt_ranges(conflict_days)}.")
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


# ------------------------------------------------------- Vertretung ist Pflicht
VERTRETUNG_PFLICHT = "vertretung_pflicht"


@rule_type(VERTRETUNG_PFLICHT, "Vertretung ist Pflicht, wenn sonst niemand aus der Gruppe da ist",
           {"pool": "Vertretung kommt aus"}, param_kinds={"pool": "group"}, needs_group=True,
           help="Wäre durch einen Antrag an einem Tag niemand sonst aus der Gruppe da, muss die "
                "antragstellende Person eine Vertretung anfragen – eine bestimmte Person oder "
                "offen an alle, die infrage kommen. Erst wenn die Vertretung selbst bestätigt hat, "
                "geht der Antrag an die Partner.")
def rule_substitute(ctx: Context, rule: sqlite3.Row, params: dict) -> list[dict]:
    # Wird gesondert über substitution_need() ausgewertet (Ablauf statt Problempunkt).
    return []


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


def substitution_need(ctx: Context) -> dict | None:
    """Muss für diesen Antrag eine Vertretung bestätigt werden?

    Ja, wenn für eine Gruppe der Antragsteller die Regel „Vertretung ist Pflicht“ gilt und an
    mindestens einem beantragten Tag niemand sonst aus der Gruppe arbeitet (frei, Teilzeit,
    Urlaub, Krankheit oder offener Antrag – auch ein halber Tag zählt als „nicht da“).
    Ergebnis: Gruppe, betroffene Tage und die Personen, die an allen diesen Tagen da sind.
    """
    conn, req = ctx.conn, ctx.req
    rules = [r for r in applicable_rules(conn, req.user_id)
             if r["rule_type"] == VERTRETUNG_PFLICHT and r["group_id"]]
    if not rules:
        return None
    need_days: set[date] = set()
    groups: list[str] = []
    pools: list[str | None] = []
    for r in rules:
        g = conn.execute("SELECT * FROM org_groups WHERE id = ?", (r["group_id"],)).fetchone()
        others = [m["user_id"] for m in conn.execute(
            """SELECT m.user_id FROM org_group_members m JOIN users u ON u.id = m.user_id
               WHERE m.group_id = ? AND u.active = 1 AND u.id != ?""", (g["id"], req.user_id))]
        people = {uid: Person(conn, uid) for uid in others}
        hit = []
        for d in ctx.days:
            absent = _absent_ids(conn, others, d, req.exclude_id)
            if not any(uid not in absent and p.workday_fraction(d) for uid, p in people.items()):
                hit.append(d)
        if hit:
            need_days.update(hit)
            groups.append(g["name"])
            try:
                pools.append(json.loads(r["params"] or "{}").get("pool") or None)
            except ValueError:
                pools.append(None)
    if not need_days:
        return None
    days = sorted(need_days)
    # Wer kommt infrage? Mitglieder der eingestellten Gruppe(n), sonst alle aktiven
    # Mitarbeitenden ohne Partnerrolle (Annahme).
    pool_ids: set[int] = set()
    for pool in pools:
        if pool:
            pool_ids.update(m["user_id"] for m in conn.execute(
                "SELECT user_id FROM org_group_members WHERE group_id = ?", (int(pool),)))
        else:
            pool_ids.update(r["id"] for r in conn.execute(
                "SELECT id FROM users WHERE active = 1 AND role != 'partner'"))
    pool_ids.discard(req.user_id)
    candidates = []
    for u in conn.execute(
            f"""SELECT id, display_name FROM users WHERE active = 1
                AND id IN ({",".join("?" * len(pool_ids)) or "NULL"}) ORDER BY display_name""",
            tuple(pool_ids)):
        if not available_on(conn, u["id"], days):
            candidates.append({"id": u["id"], "name": u["display_name"]})
    return {"group": ", ".join(groups), "days": [d.isoformat() for d in days],
            "days_text": fmt_ranges(days), "candidates": candidates}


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
