"""Auszubildende: Arbeitszeitplan je Gruppe und Person, Schulferien, lange Tage, Tausch.

Partner und Verwaltung tragen ein; alle Mitglieder der Gruppe sehen den Wochenplan und
tauschen lange Tage untereinander (die andere Person bestätigt, die Partner werden informiert).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator

from .. import audit, schulferien
from ..ausbildung import (BEIDES, DAYS, FREI, KANZLEI, KINDS, SCHULE, group_plan_dict, holiday_on,
                          own_day, person_plan_dict, times_minutes, week_minutes)
from ..calc import Calculator, week_start
from ..db import Database
from ..deps import CurrentUser, current_user, get_db, partner_or_admin
from ..holidays import holiday_name
from ..langtag import (MAX_PEOPLE, WD, Team, day_text, drop_stale_swaps, group_ids,
                       replace_person, set_override, swap_problem, swap_ref, sync_gaps)
from ..notify import notify, partner_ids, resolve
from ..timeutil import from_db, local_today, now_utc, to_db, to_local_str
from ..zeitfenster import hm

router = APIRouter(prefix="/api/ausbildung", tags=["Ausbildung"])
HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
MAX_WEEK = 60 * 60


class Times(BaseModel):
    von: str = Field(..., pattern=HHMM)
    bis: str = Field(..., pattern=HHMM)
    pause: int = Field(0, ge=0, le=240)

    @model_validator(mode="after")
    def _positive(self):
        if times_minutes(self.model_dump()) <= 0:
            raise ValueError("Ende und Pause passen nicht zum Beginn.")
        return self


class GroupPlanIn(BaseModel):
    valid_from: date
    weekly_minutes: int = Field(..., gt=0, le=MAX_WEEK)
    normal: Times
    long: Times
    ferien: Times | None = None                 # leer = wie ein normaler Tag
    long_days: dict[str, list[int]] = {}        # Wochentag -> bis zu zwei Personen


class DayIn(BaseModel):
    kind: str = Field(KANZLEI, pattern="^(kanzlei|schule|beides|frei)$")
    von: str | None = Field(None, pattern=HHMM)
    bis: str | None = Field(None, pattern=HHMM)
    pause: int | None = Field(None, ge=0, le=240)
    school_von: str | None = Field(None, pattern=HHMM)
    school_bis: str | None = Field(None, pattern=HHMM)
    school: int | None = Field(None, ge=0, le=720)   # zählt als Arbeitszeit; leer = ganze Schulzeit
    ferien: Times | None = None                      # Kanzleizeit an diesem Schultag in den Ferien


class PersonPlanIn(BaseModel):
    group_id: int
    valid_from: date
    weekly_minutes: int | None = Field(None, gt=0, le=MAX_WEEK)   # leer = wie die Gruppe
    days: dict[str, DayIn]


class FerienIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    start_date: date
    end_date: date


class SchoolDayIn(BaseModel):
    """Ein einzelnes Datum, an dem die ganze Gruppe in der Schule ist."""
    group_id: int
    day: date
    name: str | None = Field(None, max_length=100)
    von: str = Field(..., pattern=HHMM)
    bis: str = Field(..., pattern=HHMM)
    minutes: int | None = Field(None, ge=0, le=720)     # leer = ganze Schulzeit


class LongDayIn(BaseModel):
    group_id: int
    day: date
    user_ids: list[int] = []                    # leer = wieder nach Wochenplan


class SwapIn(BaseModel):
    group_id: int
    give_day: date
    partner_id: int
    take_day: date | None = None
    note: str | None = Field(None, max_length=500)


class AnswerIn(BaseModel):
    accept: bool
    note: str | None = Field(None, max_length=500)


# ------------------------------------------------------------------- Hilfen
def _check_locked(c: sqlite3.Connection, start: str, end: str | None = None) -> None:
    rows = c.execute("SELECT month FROM period_locks WHERE month >= ? AND month <= ? ORDER BY month",
                     (start[:7], (end or "9999-12")[:7])).fetchall()
    if rows:
        raise HTTPException(409, "Die Änderung würde abgeschlossene Monate betreffen "
                                 f"({', '.join(r['month'] for r in rows)}). Bitte ein späteres "
                                 "Datum wählen.")


def _day(label: str, e: DayIn) -> dict:
    """Einen Wochentag des Personenplans prüfen: Jede Uhrzeit wird ausdrücklich eingetragen."""
    d: dict = {"kind": e.kind}
    if e.kind in (KANZLEI, BEIDES):
        if not e.von or not e.bis:
            raise HTTPException(400, f"{label}: Bitte eintragen, von wann bis wann die Person in "
                                     "der Kanzlei ist.")
        d |= {"von": e.von, "bis": e.bis, "pause": e.pause or 0}
        if times_minutes(d) <= 0:
            raise HTTPException(400, f"{label}: In der Kanzlei muss „bis“ nach „von“ liegen "
                                     f"({e.von}–{e.bis}, Pause {d['pause']} Min.).")
    if e.kind in (SCHULE, BEIDES):
        if not e.school_von or not e.school_bis:
            raise HTTPException(400, f"{label}: Bitte eintragen, von wann bis wann Schule ist.")
        length = hm(e.school_bis) - hm(e.school_von)
        if length <= 0:
            raise HTTPException(400, f"{label}: In der Schule muss „bis“ nach „von“ liegen.")
        if e.kind == BEIDES and hm(e.von) < hm(e.school_bis) and hm(e.school_von) < hm(e.bis):
            raise HTTPException(400, f"{label}: Schule ({e.school_von}–{e.school_bis}) und Kanzlei "
                                     f"({e.von}–{e.bis}) überschneiden sich.")
        if e.ferien is None:
            raise HTTPException(400, f"{label}: Bitte eintragen, von wann bis wann die Person an "
                                     "diesem Tag in den Schulferien in der Kanzlei ist.")
        d |= {"school_von": e.school_von, "school_bis": e.school_bis,
              "school": length if e.school is None else e.school, "ferien": e.ferien.model_dump()}
    return d


def _plan_view(p: dict, gps: list[dict]) -> dict:
    """Personenplan mit allen Uhrzeiten; `from_group`: Tage, die noch die Vorgaben nutzen."""
    if not gps:
        return p | {"from_group": []}
    gp = next((g for g in reversed(gps) if g["valid_from"] <= p["valid_from"]), gps[0])
    raw = p["days"]
    need = {KANZLEI: ("von", "bis"), BEIDES: ("von", "bis", "school_von", "ferien"),
            SCHULE: ("school_von", "ferien"), FREI: ()}
    return p | {
        "days": {k: own_day(gp, p, i, regular=p["user_id"] in gp["long_days"].get(k, []))
                 for i, k in enumerate(DAYS)},
        "from_group": [k for k in DAYS if (e := raw.get(k) or {"kind": KANZLEI})
                       and not all(e.get(f) for f in need[e["kind"]])]}


def _group_name(c, gid: int) -> str:
    r = c.execute("SELECT name FROM org_groups WHERE id = ?", (gid,)).fetchone()
    if r is None:
        raise HTTPException(404, "Gruppe nicht gefunden.")
    return r["name"]


def _name(c, uid: int | None) -> str | None:
    r = c.execute("SELECT display_name FROM users WHERE id = ?", (uid,)).fetchone()
    return r["display_name"] if r else None


def _names(c, uids: list[int]) -> str | None:
    return " und ".join(_name(c, u) or "?" for u in uids) or None


def _people(uids: list[int]) -> list[int]:
    uids = list(dict.fromkeys(uids))
    if len(uids) > MAX_PEOPLE:
        raise HTTPException(400, "Je Tag lassen sich höchstens zwei Personen einteilen.")
    return uids


def _t(t: dict | None) -> str | None:
    return f"{t['von']}–{t['bis']}, Pause {t['pause']} Min." if t else None


def _group_audit(c, p: dict | None) -> dict | None:
    if p is None:
        return None
    return {"gruppe": _group_name(c, p["group_id"]), "valid_from": p["valid_from"],
            "weekly_minutes": p["weekly_minutes"], "normaler_tag": _t(p["normal"]),
            "langer_tag": _t(p["long"]), "ferientag": _t(p.get("ferien")),
            "lange_tage": ", ".join(f"{WD[i]} {_names(c, p['long_days'][k])}"
                                    for i, k in enumerate(DAYS) if p["long_days"].get(k)) or None}


def _person_audit(p: dict | None) -> dict | None:
    if p is None:
        return None
    out = {"valid_from": p["valid_from"], "weekly_minutes": p["weekly_minutes"]}
    for i, k in enumerate(DAYS):
        e = p["days"].get(k) or {"kind": KANZLEI}
        txt = KINDS[e["kind"]]
        if e.get("von") or e.get("bis"):
            txt += f" {e.get('von') or ''}–{e.get('bis') or ''}"
        if e.get("pause") is not None:
            txt += f", Pause {e['pause']} Min."
        if e.get("school_von"):
            txt += f", Schule {e['school_von']}–{e['school_bis']}"
        if e.get("ferien"):
            txt += f", in den Ferien {_t(e['ferien'])}"
        if e.get("school"):
            txt += f", Schule zählt {e['school'] // 60}:{e['school'] % 60:02d}"
        out[f"tag_{k}"] = txt
    return out


def _refresh(c) -> None:
    """Nach jeder Änderung am Plan: überholte Tauschanfragen schließen, Lücken neu melden."""
    for gid in group_ids(c):
        drop_stale_swaps(c, gid)
    sync_gaps(c)


def _later_model(c, uid: int, valid_from: str) -> str | None:
    """Ein später beginnendes Sollzeit-Modell würde den Plan gleich wieder beenden."""
    return c.execute("SELECT MAX(valid_from) FROM work_schedules WHERE user_id = ? "
                     "AND valid_from > ?", (uid, valid_from)).fetchone()[0]


def plan_groups(c, uid: int) -> list[int]:
    """Gruppen, deren Wochenplan die Person sehen darf (Wunsch Alexander 29.12.2026): jedes
    Mitglied einer Gruppe mit Plan, auch ohne eigenen Plan, und wessen eigener Plan noch gilt."""
    gids = [r[0] for r in c.execute(
        """SELECT m.group_id FROM org_group_members m JOIN org_groups g ON g.id = m.group_id
           WHERE m.user_id = ? AND m.group_id IN (SELECT group_id FROM azubi_group_plans)
           ORDER BY g.name""", (uid,))]
    if c.execute("SELECT 1 FROM azubi_person_plans WHERE user_id = ?", (uid,)).fetchone():
        calc = Calculator(c, uid)
        today = local_today()
        pr = calc.plans.pair(today) if calc.plan_day(today) else None
        if pr and pr[0]["group_id"] not in gids:
            gids.append(pr[0]["group_id"])
    return gids


# ---------------------------------------------------------------- Einrichtung
@router.get("/setup")
def setup(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    """Alles, was Partner und Verwaltung eintragen: Gruppenpläne, Personenpläne, Ferien."""
    today = local_today().isoformat()
    with db.conn() as c:
        groups = []
        for g in c.execute("SELECT id, name FROM org_groups ORDER BY name").fetchall():
            plans = [group_plan_dict(r) for r in c.execute(
                "SELECT * FROM azubi_group_plans WHERE group_id = ? ORDER BY valid_from", (g["id"],))]
            current = next((p for p in reversed(plans) if p["valid_from"] <= today),
                           plans[0] if plans else None)
            people = c.execute(
                """SELECT u.id, u.display_name,
                          EXISTS (SELECT 1 FROM org_group_members m
                                  WHERE m.user_id = u.id AND m.group_id = ?) AS member
                   FROM users u WHERE u.active = 1 AND (
                     EXISTS (SELECT 1 FROM org_group_members m WHERE m.user_id = u.id AND m.group_id = ?)
                     OR EXISTS (SELECT 1 FROM azubi_person_plans p WHERE p.user_id = u.id AND p.group_id = ?))
                   ORDER BY u.display_name""", (g["id"], g["id"], g["id"])).fetchall()
            persons = []
            for u in people:
                pps = [person_plan_dict(r) for r in c.execute(
                    "SELECT * FROM azubi_person_plans WHERE user_id = ? AND group_id = ? "
                    "ORDER BY valid_from", (u["id"], g["id"]))]
                cur = next((p for p in reversed(pps) if p["valid_from"] <= today),
                           pps[0] if pps else None)
                d = {"user_id": u["id"], "display_name": u["display_name"],
                     "member": bool(u["member"]), "plans": [_plan_view(p, plans) for p in pps],
                     "current": _plan_view(cur, plans) if cur else None, "ended": None}
                if cur and current:
                    d["weekly_minutes"] = cur["weekly_minutes"] or current["weekly_minutes"]
                    d["planned_school"] = week_minutes(current, cur, u["id"], holiday=False)
                    d["planned_ferien"] = week_minutes(current, cur, u["id"], holiday=True)
                    d["ended"] = _later_model(c, u["id"], pps[-1]["valid_from"])
                persons.append(d)
            groups.append({"id": g["id"], "name": g["name"], "plans": plans, "current": current,
                           "persons": persons})
        ferien = [dict(r) for r in c.execute("SELECT * FROM school_holidays ORDER BY start_date")]
        days = [dict(r) for r in c.execute(
            """SELECT x.*, g.name AS group_name FROM extra_school_days x
               JOIN org_groups g ON g.id = x.group_id ORDER BY x.day, g.name""")]
    return {"groups": groups, "ferien": ferien, "school_days": days,
            "ferien_bis": schulferien.LAST}


@router.get("/plan")
def general_plan(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Allgemeiner Wochenplan je Person, nur zum Lesen, für alle Mitglieder der Gruppe (Wunsch
    Alexander 29.12.2026). Vertragliche Wochenstunden anderer stehen nicht darin."""
    today = local_today().isoformat()
    with db.conn() as c:
        groups = []
        for gid in _my_groups(c, user):
            plans = [group_plan_dict(r) for r in c.execute(
                "SELECT * FROM azubi_group_plans WHERE group_id = ? ORDER BY valid_from", (gid,))]
            gp = next((p for p in reversed(plans) if p["valid_from"] <= today), plans[0])
            persons = []
            for u in c.execute(
                    """SELECT u.id, u.display_name FROM users u
                       JOIN org_group_members m ON m.user_id = u.id AND m.group_id = ?
                       WHERE u.active = 1 ORDER BY u.display_name""", (gid,)).fetchall():
                pps = [person_plan_dict(r) for r in c.execute(
                    "SELECT * FROM azubi_person_plans WHERE user_id = ? AND group_id = ? "
                    "ORDER BY valid_from", (u["id"], gid))]
                now = [p for p in pps if p["valid_from"] <= today]
                later = [p for p in pps if p["valid_from"] > today]
                # aktueller Stand und, wenn schon eingetragen, der nächste
                shown = [_plan_view(p, plans) for p in now[-1:] + later[:1]]
                persons.append({"user_id": u["id"], "display_name": u["display_name"], "plans": [
                    {"valid_from": p["valid_from"], "future": p["valid_from"] > today,
                     "days": p["days"]} for p in shown]})
            groups.append({
                "id": gid, "name": _group_name(c, gid), "persons": persons,
                "long_days": gp["long_days"], "long_until": gp["long"]["bis"],
                "school_days": [{"day": r["day"], "name": r["name"], "von": r["von"], "bis": r["bis"]}
                                for r in c.execute(
                    "SELECT * FROM extra_school_days WHERE group_id = ? AND day >= ? ORDER BY day",
                    (gid, today))]})
        ferien = [{k: r[k] for k in ("name", "start_date", "end_date")} for r in c.execute(
            "SELECT * FROM school_holidays WHERE end_date >= ? ORDER BY start_date LIMIT 5", (today,))]
    return {"groups": groups, "ferien": ferien}


@router.put("/groups/{gid}/plan")
def save_group_plan(gid: int, data: GroupPlanIn, user: CurrentUser = Depends(partner_or_admin),
                    db: Database = Depends(get_db)):
    """Gruppenplan ab einem Datum anlegen oder (gleiches Datum) ändern. Mitglieder ohne eigenen
    Plan bekommen einen: zunächst jeden Tag Kanzlei nach den Vorgaben der Gruppe, bis für die
    Person eigene Zeiten eingetragen sind."""
    unknown = set(data.long_days) - set(DAYS)
    if unknown:
        raise HTTPException(400, "Lange Tage gibt es nur von Montag bis Freitag.")
    vf = data.valid_from.isoformat()
    long_days = {k: _people(v) for k, v in data.long_days.items() if v}
    with db.tx() as c:
        _group_name(c, gid)
        members = [r["user_id"] for r in c.execute(
            """SELECT m.user_id FROM org_group_members m JOIN users u ON u.id = m.user_id
               WHERE m.group_id = ? AND u.active = 1""", (gid,))]
        if not members:
            raise HTTPException(400, "Die Gruppe hat noch keine Mitglieder.")
        allowed = set(members) | {r["user_id"] for r in c.execute(
            "SELECT user_id FROM azubi_person_plans WHERE group_id = ?", (gid,))}
        if {u for v in long_days.values() for u in v} - allowed:
            raise HTTPException(400, "Lange Tage können nur Personen dieser Gruppe übernehmen.")
        _check_locked(c, vf)
        row = c.execute("SELECT * FROM azubi_group_plans WHERE group_id = ? AND valid_from = ?",
                        (gid, vf)).fetchone()
        old = _group_audit(c, group_plan_dict(row)) if row else None
        times = {"normal": data.normal.model_dump(), "long": data.long.model_dump(),
                 "ferien": data.ferien.model_dump() if data.ferien else None}
        c.execute("""INSERT INTO azubi_group_plans (group_id, valid_from, weekly_minutes, times, long_days)
                     VALUES (?, ?, ?, ?, ?) ON CONFLICT (group_id, valid_from) DO UPDATE SET
                     weekly_minutes = excluded.weekly_minutes, times = excluded.times,
                     long_days = excluded.long_days""",
                  (gid, vf, data.weekly_minutes, json.dumps(times), json.dumps(long_days)))
        new = c.execute("SELECT * FROM azubi_group_plans WHERE group_id = ? AND valid_from = ?",
                        (gid, vf)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=None, entity="ausbildungsplan",
                  entity_id=new["id"], action="geaendert" if old else "angelegt", old=old,
                  new=_group_audit(c, group_plan_dict(new)))
        for uid in members:
            if c.execute("SELECT 1 FROM azubi_person_plans WHERE user_id = ?", (uid,)).fetchone():
                continue
            start = max(vf, _later_model(c, uid, vf) or vf)
            days = {k: {"kind": KANZLEI} for k in DAYS}
            cur = c.execute("INSERT INTO azubi_person_plans (user_id, group_id, valid_from, days) "
                            "VALUES (?, ?, ?, ?)", (uid, gid, start, json.dumps(days)))
            audit.log(c, actor_id=user.id, target_user_id=uid, entity="ausbildungsplan",
                      entity_id=cur.lastrowid, action="angelegt",
                      new=_person_audit({"valid_from": start, "weekly_minutes": None, "days": days}))
        _refresh(c)
    return {"id": new["id"]}


@router.delete("/groups/plan/{pid}")
def delete_group_plan(pid: int, user: CurrentUser = Depends(partner_or_admin),
                      db: Database = Depends(get_db)):
    with db.tx() as c:
        row = c.execute("SELECT * FROM azubi_group_plans WHERE id = ?", (pid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Nicht gefunden.")
        _check_locked(c, row["valid_from"])
        old = _group_audit(c, group_plan_dict(row))
        c.execute("DELETE FROM azubi_group_plans WHERE id = ?", (pid,))
        audit.log(c, actor_id=user.id, target_user_id=None, entity="ausbildungsplan",
                  entity_id=pid, action="geloescht", old=old)
        if row["group_id"] not in group_ids(c):       # letzter Stand: nichts mehr zu melden
            resolve(c, f"langtag:{row['group_id']}")
            c.execute("DELETE FROM long_day_gap_notices WHERE group_id = ?", (row["group_id"],))
        _refresh(c)
    return {"ok": True}


@router.put("/persons/{uid}/plan")
def save_person_plan(uid: int, data: PersonPlanIn, user: CurrentUser = Depends(partner_or_admin),
                     db: Database = Depends(get_db)):
    """Personenplan ab einem Datum anlegen oder (gleiches Datum) ändern."""
    if set(data.days) - set(DAYS):
        raise HTTPException(400, "Unbekannter Wochentag.")
    vf = data.valid_from.isoformat()
    days = {k: _day(WD[i], data.days.get(k) or DayIn(kind=FREI)) for i, k in enumerate(DAYS)}
    if all(d["kind"] == FREI for d in days.values()):
        raise HTTPException(400, "Mindestens ein Tag muss Kanzlei oder Schule sein.")
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ? AND deleted_at IS NULL", (uid,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        if data.group_id not in group_ids(c):
            raise HTTPException(400, "Bitte zuerst die Arbeitszeit der Gruppe eintragen.")
        if not c.execute("SELECT 1 FROM org_group_members WHERE group_id = ? AND user_id = ?",
                         (data.group_id, uid)).fetchone() and not c.execute(
                "SELECT 1 FROM azubi_person_plans WHERE group_id = ? AND user_id = ?",
                (data.group_id, uid)).fetchone():
            raise HTTPException(400, "Die Person gehört nicht zu dieser Gruppe.")
        later = _later_model(c, uid, vf)
        if later:
            raise HTTPException(409, "Für die Person gibt es ein Sollzeit-Modell ab "
                                     f"{day_text(later)[3:]}. Es würde den Plan gleich wieder "
                                     "beenden. Bitte den Plan ab diesem Datum oder später eintragen.")
        _check_locked(c, vf)
        row = c.execute("SELECT * FROM azubi_person_plans WHERE user_id = ? AND valid_from = ?",
                        (uid, vf)).fetchone()
        c.execute("""INSERT INTO azubi_person_plans (user_id, group_id, valid_from, weekly_minutes, days)
                     VALUES (?, ?, ?, ?, ?) ON CONFLICT (user_id, valid_from) DO UPDATE SET
                     group_id = excluded.group_id, weekly_minutes = excluded.weekly_minutes,
                     days = excluded.days""",
                  (uid, data.group_id, vf, data.weekly_minutes, json.dumps(days)))
        new = c.execute("SELECT * FROM azubi_person_plans WHERE user_id = ? AND valid_from = ?",
                        (uid, vf)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=uid, entity="ausbildungsplan",
                  entity_id=new["id"], action="geaendert" if row else "angelegt",
                  old=_person_audit(person_plan_dict(row)) if row else None,
                  new=_person_audit(person_plan_dict(new)))
        _refresh(c)
    return {"id": new["id"]}


@router.delete("/persons/plan/{pid}")
def delete_person_plan(pid: int, user: CurrentUser = Depends(partner_or_admin),
                       db: Database = Depends(get_db)):
    with db.tx() as c:
        row = c.execute("SELECT * FROM azubi_person_plans WHERE id = ?", (pid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Nicht gefunden.")
        _check_locked(c, row["valid_from"])
        c.execute("DELETE FROM azubi_person_plans WHERE id = ?", (pid,))
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="ausbildungsplan",
                  entity_id=pid, action="geloescht", old=_person_audit(person_plan_dict(row)))
        _refresh(c)
    return {"ok": True}


# --------------------------------------------------------------- Schulferien
def _save_ferien(c, data: FerienIn, user: CurrentUser, fid: int | None) -> int:
    if data.end_date < data.start_date:
        raise HTTPException(400, "Das Ende liegt vor dem Beginn.")
    s, e = data.start_date.isoformat(), data.end_date.isoformat()
    clash = c.execute("SELECT name FROM school_holidays WHERE start_date <= ? AND end_date >= ? "
                      "AND id != ?", (e, s, fid or -1)).fetchone()
    if clash:
        raise HTTPException(409, f"Der Zeitraum überschneidet sich mit „{clash['name']}“.")
    _check_locked(c, s, e)
    old = None
    if fid is None:
        fid = c.execute("INSERT INTO school_holidays (name, start_date, end_date) VALUES (?, ?, ?)",
                        (data.name.strip(), s, e)).lastrowid
    else:
        row = c.execute("SELECT * FROM school_holidays WHERE id = ?", (fid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Nicht gefunden.")
        _check_locked(c, row["start_date"], row["end_date"])
        old = {"name": row["name"], "von": row["start_date"], "bis": row["end_date"]}
        c.execute("UPDATE school_holidays SET name = ?, start_date = ?, end_date = ? WHERE id = ?",
                  (data.name.strip(), s, e, fid))
    audit.log(c, actor_id=user.id, target_user_id=None, entity="schulferien", entity_id=fid,
              action="geaendert" if old else "angelegt", old=old,
              new={"name": data.name.strip(), "von": s, "bis": e})
    _refresh(c)
    return fid


@router.post("/ferien")
def add_ferien(data: FerienIn, user: CurrentUser = Depends(partner_or_admin),
               db: Database = Depends(get_db)):
    with db.tx() as c:
        return {"id": _save_ferien(c, data, user, None)}


@router.put("/ferien/{fid}")
def update_ferien(fid: int, data: FerienIn, user: CurrentUser = Depends(partner_or_admin),
                  db: Database = Depends(get_db)):
    with db.tx() as c:
        return {"id": _save_ferien(c, data, user, fid)}


@router.delete("/ferien/{fid}")
def delete_ferien(fid: int, user: CurrentUser = Depends(partner_or_admin),
                  db: Database = Depends(get_db)):
    with db.tx() as c:
        row = c.execute("SELECT * FROM school_holidays WHERE id = ?", (fid,)).fetchone()
        if row is None:
            raise HTTPException(404, "Nicht gefunden.")
        _check_locked(c, row["start_date"], row["end_date"])
        c.execute("DELETE FROM school_holidays WHERE id = ?", (fid,))
        audit.log(c, actor_id=user.id, target_user_id=None, entity="schulferien", entity_id=fid,
                  action="geloescht",
                  old={"name": row["name"], "von": row["start_date"], "bis": row["end_date"]})
        _refresh(c)
    return {"ok": True}


# ------------------------------------------------------- Weitere Schultage
def _tell_school_day(c, r, title: str, user: CurrentUser) -> None:
    if r["day"] >= local_today().isoformat():
        people = [x[0] for x in c.execute(
            """SELECT m.user_id FROM org_group_members m JOIN users u ON u.id = m.user_id
               WHERE m.group_id = ? AND u.active = 1 AND u.id != ?""", (r["group_id"], user.id))]
        notify(c, people, kind="schultag", title=title, link=f"#/ausbildung?woche={r['day']}",
               body=f"{r['name'] or 'Schule'}, {r['von']}–{r['bis']} Uhr.")


def _school_day_audit(c, r) -> dict:
    return {"gruppe": _group_name(c, r["group_id"]), "datum": r["day"], "name": r["name"],
            "von": r["von"], "bis": r["bis"], "minutes": r["minutes"]}


@router.post("/schultage")
def add_school_day(data: SchoolDayIn, user: CurrentUser = Depends(partner_or_admin),
                   db: Database = Depends(get_db)):
    """Weiterer Schultag für die ganze Gruppe an einem frei gewählten Datum. Er geht dem Wochenplan
    vor, auch in den Schulferien."""
    d, iso = data.day, data.day.isoformat()
    length = hm(data.bis) - hm(data.von)
    if length <= 0:
        raise HTTPException(400, "„bis“ muss nach „von“ liegen.")
    if d.weekday() > 4:
        raise HTTPException(400, f"{day_text(d)} ist am Wochenende. Der Wochenplan geht von Montag "
                                 "bis Freitag.")
    if holiday_name(d):
        raise HTTPException(400, f"{day_text(d)} ist ein Feiertag ({holiday_name(d)}).")
    with db.tx() as c:
        _group_name(c, data.group_id)
        if data.group_id not in group_ids(c):
            raise HTTPException(400, "Bitte zuerst die Arbeitszeit der Gruppe eintragen.")
        if c.execute("SELECT 1 FROM extra_school_days WHERE group_id = ? AND day = ?",
                     (data.group_id, iso)).fetchone():
            raise HTTPException(409, f"Für {day_text(d)} ist schon ein Schultag eingetragen.")
        _check_locked(c, iso, iso)
        sid = c.execute("INSERT INTO extra_school_days (group_id, day, name, von, bis, minutes) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        (data.group_id, iso, (data.name or "").strip() or None, data.von, data.bis,
                         length if data.minutes is None else data.minutes)).lastrowid
        r = c.execute("SELECT * FROM extra_school_days WHERE id = ?", (sid,)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=None, entity="schultag", entity_id=sid,
                  action="angelegt", new=_school_day_audit(c, r))
        _tell_school_day(c, r, f"Schultag für alle am {day_text(d)}", user)
        _refresh(c)
    return {"id": sid}


@router.delete("/schultage/{sid}")
def delete_school_day(sid: int, user: CurrentUser = Depends(partner_or_admin),
                      db: Database = Depends(get_db)):
    with db.tx() as c:
        r = c.execute("SELECT * FROM extra_school_days WHERE id = ?", (sid,)).fetchone()
        if r is None:
            raise HTTPException(404, "Nicht gefunden.")
        _check_locked(c, r["day"], r["day"])
        c.execute("DELETE FROM extra_school_days WHERE id = ?", (sid,))
        audit.log(c, actor_id=user.id, target_user_id=None, entity="schultag", entity_id=sid,
                  action="geloescht", old=_school_day_audit(c, r))
        _tell_school_day(c, r, f"Schultag am {day_text(r['day'])} entfällt", user)
        _refresh(c)
    return {"ok": True}


# ----------------------------------------------------------------- Wochenplan
def _my_groups(c, user: CurrentUser) -> list[int]:
    return group_ids(c) if user.sees_all else plan_groups(c, user.id)


def _hidden(c, gid: int) -> bool:
    return bool(c.execute("SELECT hide_in_calendar FROM org_groups WHERE id = ?",
                          (gid,)).fetchone()[0])


@router.get("/woche")
def week(woche: date | None = Query(None), user: CurrentUser = Depends(current_user),
         db: Database = Depends(get_db)):
    """Wochenplan der Gruppe(n): wer ist wann in Schule und Kanzlei, wer bleibt lange?
    Mitarbeitende sehen nur die Gruppen, in denen sie Mitglied sind, Abwesenheiten anderer ohne Grund (und gar nicht,
    wenn die Gruppe im Kalender ausgeblendet ist)."""
    monday = week_start(woche or local_today())
    dates = [monday + timedelta(days=i) for i in range(5)]
    today = local_today()
    with db.conn() as c:
        ferien = c.execute("SELECT * FROM school_holidays").fetchall()
        specials = {r["date"]: r["name"] for r in c.execute("SELECT date, name FROM special_days")}
        days = [{"date": d.isoformat(), "holiday": holiday_name(d),
                 "special": specials.get(d.isoformat()), "ferien": holiday_on(ferien, d)}
                for d in dates]
        groups = []
        for gid in _my_groups(c, user):
            team = Team(c, gid)
            private = not user.sees_all and _hidden(c, gid)
            rows = []
            for uid, name in team.names.items():
                cells = []
                for d in dates:
                    p = team.person(uid, d)
                    if p is None or holiday_name(d):
                        cells.append(None)
                        continue
                    a = team.calcs[uid].days(d, d)[0].absence
                    away = None
                    if a and not (private and uid != user.id):
                        away = "abwesend" + (f" {a['zeit']}" if a.get("zeit") else "")
                    cells.append({"kind": p.kind, "school": p.school, "times": p.times,
                                  "school_times": p.school_times,
                                  "long": p.long and team.needed(d), "away": away})
                if any(cells) or uid == user.id:
                    rows.append({"user_id": uid, "name": name, "cells": cells})
            long = []
            for d in dates:
                if not team.needed(d):
                    long.append(None)
                    continue
                gap = team.gap(d)
                people = [{"user_id": u, "name": team.names.get(u), "why": team.unable(u, d)}
                          for u in team.assigned(d)]
                if private:
                    for x in people:
                        if x["why"] == "abwesend" and x["user_id"] != user.id:
                            x["why"] = gap = None
                long.append({"people": people, "gap": gap["reason"] if gap else None,
                             "changed": d.isoformat() in team.overrides,
                             "able": [u for u in team.names if not team.unable(u, d)]
                             if user.sees_all else None})
            gp = team.group_plan(dates[-1])
            groups.append({"id": gid, "name": _group_name(c, gid), "rows": rows, "long": long,
                           "school_days": [team.school_days.get(d.isoformat()) for d in dates],
                           "long_until": gp["long"]["bis"] if gp else None,
                           "no_plan": not user.sees_all and user.id not in team.names})
        swaps = [_swap_view(r) for r in c.execute(
            SWAP_SQL + (" WHERE s.status = 'offen'" if user.sees_all else
                        " WHERE s.status = 'offen' AND ? IN (s.requester_id, s.partner_id)")
            + " ORDER BY s.give_day", () if user.sees_all else (user.id,))]
        # Kommende lange Tage der Person (zum Tauschen)
        mine = []
        for gid in plan_groups(c, user.id):
            team = Team(c, gid)
            if user.id in team.names:
                mine += [{"group_id": gid, "day": d.isoformat()} for d in _next_days(today, 28)
                         if team.needed(d) and user.id in team.assigned(d)]
    return {"monday": monday.isoformat(), "days": days, "groups": groups, "swaps": swaps,
            "mine": mine, "can_edit": user.sees_all}


def _next_days(start: date, n: int) -> list[date]:
    return [start + timedelta(days=i) for i in range(n)]


@router.put("/langer-tag")
def assign_long_day(data: LongDayIn, user: CurrentUser = Depends(partner_or_admin),
                    db: Database = Depends(get_db)):
    """Partner/Verwaltung bestimmen für einen einzelnen Tag, wer lange bleibt."""
    with db.tx() as c:
        name = _group_name(c, data.group_id)
        team = Team(c, data.group_id)
        if data.day < local_today():
            raise HTTPException(400, "Der Tag liegt in der Vergangenheit.")
        if not team.needed(data.day):
            raise HTTPException(400, "An diesem Tag gibt es keinen langen Tag.")
        for uid in _people(data.user_ids):
            why = team.unable(uid, data.day)
            if why:
                raise HTTPException(400, f"{team.names.get(uid, 'Diese Person')} kann an "
                                         f"diesem Tag nicht lange bleiben ({why}).")
        before = team.assigned(data.day)
        set_override(c, data.group_id, data.day, _people(data.user_ids))
        after = Team(c, data.group_id).assigned(data.day)
        came = [u for u in after if u not in before]
        gone = [u for u in before if u not in after]
        if came or gone:
            audit.log(c, actor_id=user.id, target_user_id=(came or gone)[0], entity="langer_tag",
                      entity_id=None, action="geaendert",
                      old={"datum": data.day.isoformat(), "gruppe": name, "bleibt": _names(c, before)},
                      new={"datum": data.day.isoformat(), "gruppe": name, "bleibt": _names(c, after)})
            link = f"#/ausbildung?woche={data.day.isoformat()}"
            notify(c, came, kind="langer_tag", link=link,
                   title=f"Langer Tag am {day_text(data.day)}: Sie sind eingeteilt",
                   body=f"Eingetragen von {user.display_name}.")
            notify(c, gone, kind="langer_tag", link=link,
                   title=f"Langer Tag am {day_text(data.day)}: Sie sind nicht mehr eingeteilt",
                   body=f"Eingeteilt: {_names(c, after)}." if after else None)
        _refresh(c)
    return {"ok": True}


# --------------------------------------------------------------------- Tausch
SWAP_SQL = """SELECT s.*, r.display_name AS requester, p.display_name AS partner
              FROM long_day_swaps s JOIN users r ON r.id = s.requester_id
              JOIN users p ON p.id = s.partner_id"""


def _swap_view(r) -> dict:
    return {k: r[k] for k in ("id", "group_id", "requester_id", "partner_id", "requester",
                              "partner", "give_day", "take_day", "status", "note")} | {
        "created_at": to_local_str(from_db(r["created_at"]))}


def _swap(c, sid: int):
    r = c.execute(SWAP_SQL + " WHERE s.id = ?", (sid,)).fetchone()
    if r is None:
        raise HTTPException(404, "Anfrage nicht gefunden.")
    if r["status"] != "offen":
        raise HTTPException(409, "Diese Anfrage ist schon erledigt.")
    return r


@router.get("/tausch/moeglich")
def swap_options(group_id: int, give_day: date, user: CurrentUser = Depends(current_user),
                 db: Database = Depends(get_db)):
    """Mit wem lässt sich der eigene lange Tag tauschen, und gegen welche Tage (6 Wochen)?"""
    with db.conn() as c:
        if group_id not in _my_groups(c, user):
            raise HTTPException(403, "Keine Berechtigung.")
        team = Team(c, group_id)
        around = _next_days(max(local_today(), give_day - timedelta(days=21)), 42)
        out = []
        for uid, name in team.names.items():
            if swap_problem(team, user.id, uid, give_day, None):
                continue
            out.append({"user_id": uid, "name": name, "days": [
                d.isoformat() for d in around if d != give_day
                and not swap_problem(team, user.id, uid, give_day, d)]})
    return out


@router.post("/tausch")
def request_swap(data: SwapIn, user: CurrentUser = Depends(current_user),
                 db: Database = Depends(get_db)):
    with db.tx() as c:
        if data.group_id not in _my_groups(c, user):
            raise HTTPException(403, "Keine Berechtigung.")
        team = Team(c, data.group_id)
        why = swap_problem(team, user.id, data.partner_id, data.give_day, data.take_day)
        if why:
            raise HTTPException(400, why)
        if c.execute("SELECT 1 FROM long_day_swaps WHERE requester_id = ? AND give_day = ? "
                     "AND status = 'offen'", (user.id, data.give_day.isoformat())).fetchone():
            raise HTTPException(409, "Für diesen Tag läuft schon eine Anfrage. Bitte sie zuerst "
                                     "zurückziehen.")
        note = (data.note or "").strip() or None
        sid = c.execute(
            """INSERT INTO long_day_swaps (group_id, requester_id, partner_id, give_day, take_day,
                   note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (data.group_id, user.id, data.partner_id, data.give_day.isoformat(),
             data.take_day.isoformat() if data.take_day else None, note,
             to_db(now_utc()))).lastrowid
        notify(c, [data.partner_id], kind="tausch_anfrage", ref=swap_ref(sid),
               title=f"{user.display_name} möchte einen langen Tag tauschen",
               body=_swap_text(user.display_name, data.give_day, data.take_day)
               + (f" „{note}“" if note else "") + " Bitte bestätigen oder ablehnen.",
               link="#/ausbildung")
    return {"id": sid}


def _swap_text(requester: str, give, take) -> str:
    """Aus Sicht der angefragten Person."""
    txt = f"Sie bleiben am {day_text(give)} lange"
    return txt + (f", {requester} dafür am {day_text(take)}." if take else
                  " (ohne Gegentag).")


@router.post("/tausch/{sid}/antwort")
def answer_swap(sid: int, data: AnswerIn, user: CurrentUser = Depends(current_user),
                db: Database = Depends(get_db)):
    """Nur die angefragte Person entscheidet. Die Partner werden informiert, müssen aber nicht
    zustimmen."""
    with db.tx() as c:
        r = _swap(c, sid)
        if r["partner_id"] != user.id:
            raise HTTPException(403, "Nur die angefragte Person kann antworten.")
        give = date.fromisoformat(r["give_day"])
        take = date.fromisoformat(r["take_day"]) if r["take_day"] else None
        note = (data.note or "").strip() or None
        if data.accept:
            team = Team(c, r["group_id"])
            why = swap_problem(team, r["requester_id"], user.id, give, take)
            if why:
                raise HTTPException(409, f"Der Tausch geht nicht mehr: {why}")
            replace_person(c, team, give, r["requester_id"], user.id)
            if take:
                replace_person(c, team, take, user.id, r["requester_id"])
        status = "bestaetigt" if data.accept else "abgelehnt"
        c.execute("UPDATE long_day_swaps SET status = ?, decided_at = ? WHERE id = ?",
                  (status, to_db(now_utc()), sid))
        resolve(c, swap_ref(sid))
        link = f"#/ausbildung?woche={r['give_day']}"
        notify(c, [r["requester_id"]], kind=f"tausch_{status}", link=link,
               title=(f"{user.display_name} übernimmt Ihren langen Tag am {day_text(give)}"
                      if data.accept else
                      f"{user.display_name} kann am {day_text(give)} nicht tauschen"),
               body=" ".join(x for x in (f"Sie bleiben dafür am {day_text(take)} lange."
                                         if data.accept and take else None, note) if x) or None)
        if data.accept:
            what = f"{day_text(give)}: {user.display_name} statt {r['requester']}"
            if take:
                what += f"; {day_text(take)}: {r['requester']} statt {user.display_name}"
            audit.log(c, actor_id=user.id, target_user_id=r["requester_id"], entity="langer_tag",
                      entity_id=sid, action="getauscht", new={"tausch": what})
            notify(c, partner_ids(c), kind="tausch_info", link=link,
                   title=f"Langer Tag getauscht: {r['requester']} und {user.display_name}",
                   body=what + ".")
            _refresh(c)
    return {"status": status}


@router.post("/tausch/{sid}/zurueckziehen")
def withdraw_swap(sid: int, user: CurrentUser = Depends(current_user),
                  db: Database = Depends(get_db)):
    with db.tx() as c:
        r = _swap(c, sid)
        if r["requester_id"] != user.id:
            raise HTTPException(403, "Nur die anfragende Person kann zurückziehen.")
        c.execute("UPDATE long_day_swaps SET status = 'zurueckgezogen', decided_at = ? WHERE id = ?",
                  (to_db(now_utc()), sid))
        resolve(c, swap_ref(sid))
    return {"ok": True}
