"""Anwesenheit je Gruppe für das Partner-Dashboard.

Wer gerade eingestempelt ist, gilt als „da“. Alle anderen bekommen einen Grund:
Urlaub, krank, sonstige Abwesenheit (genehmigt), heute frei (kein Arbeitstag, Feiertag)
oder „nicht eingestempelt“. Die Ampel vergleicht „da“ mit der Mindestbesetzung der Gruppe
(org_groups.min_present):

* grün – mindestens so viele da wie gefordert
* gelb – noch zu wenige da, aber mit den noch nicht Eingestempelten wäre es erreichbar
* rot  – selbst wenn alle noch nicht Eingestempelten kämen, reicht es nicht
* ohne Mindestbesetzung: keine Ampel

Personen übergreifender Gruppen (org_group_support, z. B. Auszubildende) zählen bei einer
anderen Gruppe nur an Tagen mit, an denen sie dort als bestätigte Vertretung eingesetzt sind
(genehmigte Abwesenheit). In ihrer eigenen Gruppe stehen sie dann als „vertritt“.
"""

from __future__ import annotations

from datetime import date, datetime

from .calc import Calculator
from .config import TZ
from .checks import slot_span, support_members
from .timeutil import day_bounds_utc, from_db, local_today, now_utc, to_db, to_local_str
from .zeitfenster import LUNCH, fmt_hm

KRANK = {"krank", "kind_krank"}


def group_member_ids(c, gid: int) -> list[int]:
    return [r["user_id"] for r in c.execute(
        "SELECT user_id FROM org_group_members WHERE group_id = ?", (gid,))]


def person_status(c, user_id: int, day: date, now: datetime) -> dict | None:
    calc = Calculator(c, user_id, now=now)
    if not calc._employed(day):
        return None
    # Nur heute begonnene Abschnitte: läuft einer noch vom Vortag, wurde das Ausstempeln
    # vergessen (niemand arbeitet über Mitternacht).
    running = c.execute(
        "SELECT start_utc FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
        "AND deleted_at IS NULL AND start_utc >= ?",
        (user_id, to_db(day_bounds_utc(local_today())[0]))).fetchone()
    d = calc.days(day, day)[0]
    out = {"id": user_id, "display_name": calc.user["display_name"],
           "role": calc.user["role"], "detail": None}
    absence = d.absence
    half = bool(absence and absence["fraction"] < 1)
    if running:
        out["status"] = "da"
        out["since"] = to_local_str(from_db(running["start_utc"]))
        if absence:  # z. B. vormittags Urlaub, jetzt da
            out["detail"] = absence["label"] + (f" {absence['zeit']}" if absence.get("zeit")
                                                else " (½ Tag)" if half else "")
    elif absence and absence.get("span") and not _now_in(absence["span"], now):
        # stundenweise abwesend, aber gerade nicht in diesem Zeitraum
        out["status"] = "fehlt"
        out["detail"] = f"{absence['label']} {absence['zeit']}"
    elif absence:
        t = absence["type"]
        out["status"] = "urlaub" if t == "urlaub" else "krank" if t in KRANK else "abwesend"
        out["detail"] = absence["label"] + (f" {absence['zeit']}" if absence.get("zeit")
                                            else " (halber Tag)" if half else "")
    elif calc.at_school(day) and not d.worked and d.target:
        out["status"] = "frei"
        out["detail"] = "Berufsschule"
    elif d.target == 0:
        out["status"] = "frei"
        out["detail"] = d.holiday or d.special or "kein Arbeitstag"
    else:
        out["status"] = "fehlt"
        if d.worked:
            out["detail"] = "heute schon gearbeitet, gerade ausgestempelt"
        elif d.school and (w := calc.fixed_window(day)):
            out["detail"] = f"Berufsschule, ab {fmt_hm(w[0])} Uhr in der Kanzlei"
    return out


def _now_in(span, now: datetime) -> bool:
    local = now.astimezone(TZ)
    m = local.hour * 60 + local.minute
    return span[0] <= m < span[1]


def ampel(min_present: int | None, counts: dict) -> str | None:
    if min_present is None:
        return None
    if counts["da"] >= min_present:
        return "gruen"
    if counts["da"] + counts["fehlt"] >= min_present:
        return "gelb"
    return "rot"


def substitutes_on(c, day: date, now: datetime | None = None) -> dict[int, dict[int, str]]:
    """Wer vertritt am Tag `day` als Mitglied einer übergreifenden Gruppe in einer anderen
    Gruppe? Grundlage: genehmigte Abwesenheit mit bestätigter Vertretung, deren Vertretungstage
    `day` enthalten. Ergebnis: {Gruppe: {vertretende Person: vertretene Person}}.
    Ist `now` an diesem Tag, zählen nur Vertretungen, deren Uhrzeit gerade gilt (in der
    Mittagspause alle des Tages)."""
    iso = day.isoformat()
    out: dict[int, dict[int, str]] = {}
    rows = c.execute(
        """SELECT DISTINCT a.user_id, s.user_id AS sub_user_id, s.von, s.bis, u.display_name AS absent_name
           FROM absence_sub_slots s JOIN absences a ON a.id = s.absence_id
           JOIN users u ON u.id = a.user_id
           WHERE a.status = 'genehmigt' AND s.status = 'bestaetigt' AND s.user_id IS NOT NULL
             AND s.day = ?""", (iso,)).fetchall()
    timed = now is not None and now.astimezone(TZ).date() == day and not _now_in(LUNCH, now)
    for r in rows:
        if timed and not _now_in(slot_span(r), now):
            continue
        for g in c.execute("SELECT group_id FROM org_group_members WHERE user_id = ?",
                           (r["user_id"],)):
            gid = g["group_id"]
            if r["sub_user_id"] in support_members(c, gid):
                out.setdefault(gid, {})[r["sub_user_id"]] = r["absent_name"]
    return out


def presence_by_group(c, day: date | None = None, now: datetime | None = None) -> dict:
    day = day or local_today()
    now = now or now_utc()
    people: dict[int, dict] = {}
    for r in c.execute("SELECT id FROM users WHERE active = 1 ORDER BY display_name"):
        st = person_status(c, r["id"], day, now)
        if st is not None:
            people[r["id"]] = st
    group_rows = c.execute("SELECT id, name, min_present FROM org_groups ORDER BY name").fetchall()
    names = {g["id"]: g["name"] for g in group_rows}
    subs = substitutes_on(c, day, now)
    away: dict[int, list[str]] = {}          # Person -> Gruppen, in denen sie heute vertritt
    for gid, helpers in subs.items():
        for uid in helpers:
            away.setdefault(uid, []).append(names[gid])

    def block(name, member_ids, min_present=None, gid=None, helpers=None):
        """helpers: Personen übergreifender Gruppen (z. B. Auszubildende), die heute hier
        als bestätigte Vertretung eingesetzt sind – nur dann zählen sie hier mit. In ihrer
        eigenen Gruppe stehen sie an diesem Tag als „vertritt“ (keine Doppelzählung)."""
        own = set(member_ids)
        members = []
        for u in own:
            if u not in people:
                continue
            m = dict(people[u])
            if u in away and m["status"] in ("da", "fehlt"):
                m["status"] = "vertritt"
                m["detail"] = "vertritt heute in " + ", ".join(sorted(away[u]))
            members.append(m)
        for u, absent_name in (helpers or {}).items():
            if u in people and u not in own:
                members.append({**people[u], "support": True, "for": absent_name})
        members.sort(key=lambda p: (p.get("support", False), p["display_name"].lower()))
        counts = {k: 0 for k in ("da", "urlaub", "krank", "abwesend", "frei", "fehlt", "vertritt")}
        for m in members:
            counts[m["status"]] += 1
        return {"id": gid, "name": name, "min_present": min_present, "counts": counts,
                "total": len(members), "ampel": ampel(min_present, counts), "members": members}

    groups, grouped = [], set()
    for g in group_rows:
        ids = group_member_ids(c, g["id"])
        grouped.update(ids)
        groups.append(block(g["name"], ids, g["min_present"], g["id"], subs.get(g["id"])))
    rest = [u for u in people if u not in grouped]
    if rest:
        groups.append(block("Ohne Gruppe", rest))
    all_counts = {k: 0 for k in ("da", "urlaub", "krank", "abwesend", "frei", "fehlt")}
    for p in people.values():
        all_counts[p["status"]] += 1
    return {"date": day.isoformat(), "updated": to_local_str(now)[11:16],
            "groups": groups, "all": all_counts}
