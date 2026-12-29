"""Gruppen (z. B. Empfang, Sekretariat) und Prüfregeln (konfigurierbar durch Partner und
Verwaltung).

Früher gab es die Auswahl „Stelle / Vertretungsgruppe / Team“. Sie hatte keine Wirkung und
wurde auf Wunsch abgeschafft; die Spalte org_groups.kind bleibt nur in der Datenbank stehen.
"""

from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import audit
from ..checks import RULE_TYPES, SUB_MODES
from ..db import Database, get_setting
from ..deps import CurrentUser, get_db, partner_or_admin

router = APIRouter(prefix="/api", tags=["Stellen und Regeln"])


class GroupIn(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    max_absent: int | None = Field(None, ge=0, le=100)
    min_present: int | None = Field(None, ge=0, le=100)
    # Vertretung: keine / nur wenn sonst zu wenige da („knapp“) / bei jedem Antrag
    substitute_mode: str = Field("keine", pattern="^(keine|knapp|immer)$")
    support_group_ids: list[int] = []   # übergreifend einsetzbare Gruppen (z. B. Auszubildende)
    support_user_ids: list[int] = []    # einzelne Personen anderer Gruppen dürfen hier vertreten
    hide_in_calendar: bool = False      # Mitarbeitende sehen die Abwesenheiten nicht im Kalender
    note: str | None = Field(None, max_length=500)
    member_ids: list[int] = []


class PartnerCalendarIn(BaseModel):
    hide_in_calendar: bool


class RuleIn(BaseModel):
    rule_type: str
    user_id: int | None = None
    group_id: int | None = None
    params: dict = {}
    note: str | None = Field(None, max_length=500)
    active: bool = True


@router.get("/people")
def people(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, display_name, role, active FROM users WHERE deleted_at IS NULL "
            "ORDER BY active DESC, display_name")]


class PersonSubstitutionIn(BaseModel):
    required: bool
    substitute_ids: list[int] = []


def _person_substitution(c, uid: int) -> dict:
    u = c.execute("SELECT id, display_name, active, needs_substitute FROM users "
                  "WHERE id = ? AND deleted_at IS NULL", (uid,)).fetchone()
    if u is None:
        raise HTTPException(404, "Unbekannte Person.")
    return {"user_id": u["id"], "display_name": u["display_name"], "active": bool(u["active"]),
            "required": bool(u["needs_substitute"]),
            "substitutes": [dict(r) for r in c.execute(
                """SELECT u.id, u.display_name, u.active FROM user_substitutes s
                   JOIN users u ON u.id = s.substitute_id WHERE s.user_id = ?
                   ORDER BY u.display_name""", (uid,))]}


@router.get("/person-substitutions")
def list_person_substitutions(user: CurrentUser = Depends(partner_or_admin),
                              db: Database = Depends(get_db)):
    """Personen, die unabhängig von ihren Gruppen bei jedem Antrag eine Vertretung brauchen."""
    with db.conn() as c:
        return [_person_substitution(c, r["id"]) for r in c.execute(
            "SELECT id FROM users WHERE needs_substitute = 1 AND deleted_at IS NULL "
            "ORDER BY display_name").fetchall()]


@router.put("/person-substitutions/{uid}")
def save_person_substitution(uid: int, data: PersonSubstitutionIn,
                             user: CurrentUser = Depends(partner_or_admin),
                             db: Database = Depends(get_db)):
    ids = sorted(set(data.substitute_ids)) if data.required else []
    if uid in ids:
        raise HTTPException(400, "Niemand kann sich selbst vertreten.")
    if data.required and not ids:
        raise HTTPException(400, "Bitte mindestens eine Person auswählen, die vertreten darf.")
    with db.tx() as c:
        old = _person_substitution(c, uid)
        if ids:
            found = c.execute(f"SELECT COUNT(*) FROM users WHERE id IN ({','.join('?' * len(ids))}) "
                              "AND deleted_at IS NULL", ids).fetchone()[0]
            if found != len(ids):
                raise HTTPException(400, "Unbekannte Person bei der Vertretung.")
        c.execute("UPDATE users SET needs_substitute = ? WHERE id = ?", (int(data.required), uid))
        c.execute("DELETE FROM user_substitutes WHERE user_id = ?", (uid,))
        for sid in ids:
            c.execute("INSERT INTO user_substitutes (user_id, substitute_id) VALUES (?, ?)",
                      (uid, sid))
        new = _person_substitution(c, uid)
        before, after = ({"vertretung_noetig": x["required"], "vertretungsberechtigt":
                          ", ".join(s["display_name"] for s in x["substitutes"])}
                         for x in (old, new))
        if before != after:
            audit.log(c, actor_id=user.id, target_user_id=uid, entity="urlaubsvertretung",
                      entity_id=uid, action="geaendert", old=before, new=after)
    return new


def _group(c, gid: int) -> dict:
    g = c.execute("SELECT * FROM org_groups WHERE id = ?", (gid,)).fetchone()
    if g is None:
        raise HTTPException(404, "Gruppe nicht gefunden.")
    d = dict(g)
    d["hide_in_calendar"] = bool(g["hide_in_calendar"])
    d["substitute_mode"] = {v: k for k, v in SUB_MODES.items()}.get(g["needs_substitute"], "keine")
    d["members"] = [dict(r) for r in c.execute(
        """SELECT u.id, u.display_name, u.active FROM org_group_members m
           JOIN users u ON u.id = m.user_id WHERE m.group_id = ? ORDER BY u.display_name""", (gid,))]
    d["support_groups"] = [dict(r) for r in c.execute(
        """SELECT g.id, g.name FROM org_group_support s JOIN org_groups g ON g.id = s.support_group_id
           WHERE s.group_id = ? ORDER BY g.name""", (gid,))]
    d["support_users"] = [dict(r) for r in c.execute(
        """SELECT u.id, u.display_name FROM org_group_support_users s JOIN users u ON u.id = s.user_id
           WHERE s.group_id = ? AND u.deleted_at IS NULL ORDER BY u.display_name""", (gid,))]
    return d


def _save_support(c, gid: int, ids: list[int]) -> None:
    ids = sorted(set(ids) - {gid})
    for sid in ids:
        if not c.execute("SELECT 1 FROM org_groups WHERE id = ?", (sid,)).fetchone():
            raise HTTPException(400, "Unbekannte Gruppe bei „übergreifend einsetzbar“.")
    c.execute("DELETE FROM org_group_support WHERE group_id = ?", (gid,))
    for sid in ids:
        c.execute("INSERT INTO org_group_support (group_id, support_group_id) VALUES (?, ?)",
                  (gid, sid))


def _save_support_users(c, gid: int, ids: list[int], member_ids: list[int]) -> None:
    """Einzelne Personen, die in dieser Gruppe vertreten dürfen, ohne Mitglied zu sein (und
    ohne dass ihre ganze Gruppe übergreifend einsetzbar ist). Mitglieder selbst entfallen."""
    ids = sorted(set(ids) - set(member_ids))
    if ids:
        found = c.execute(f"SELECT COUNT(*) FROM users WHERE id IN ({','.join('?' * len(ids))}) "
                          "AND deleted_at IS NULL", ids).fetchone()[0]
        if found != len(ids):
            raise HTTPException(400, "Unbekannte Person bei „vertretungsberechtigt“.")
    c.execute("DELETE FROM org_group_support_users WHERE group_id = ?", (gid,))
    for uid in ids:
        c.execute("INSERT INTO org_group_support_users (group_id, user_id) VALUES (?, ?)",
                  (gid, uid))


@router.get("/org-groups")
def list_groups(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        return [_group(c, r["id"]) for r in c.execute("SELECT id FROM org_groups ORDER BY name")]


def _save_members(c, gid: int, member_ids: list[int]) -> None:
    ids = sorted(set(member_ids))
    if ids:
        found = c.execute(f"SELECT COUNT(*) FROM users WHERE id IN ({','.join('?' * len(ids))})",
                          ids).fetchone()[0]
        if found != len(ids):
            raise HTTPException(400, "Unbekannte Person in der Mitgliederliste.")
    c.execute("DELETE FROM org_group_members WHERE group_id = ?", (gid,))
    for uid in ids:
        c.execute("INSERT INTO org_group_members (group_id, user_id) VALUES (?, ?)", (gid, uid))


def _audit_group(g: dict) -> dict:
    return {"name": g["name"], "max_absent": g["max_absent"],
            "min_present": g["min_present"], "note": g["note"],
            "vertretung": g["substitute_mode"],
            "im_kalender_ausgeblendet": "ja" if g["hide_in_calendar"] else "nein",
            "uebergreifend": ", ".join(s["name"] for s in g["support_groups"]),
            "vertretungsberechtigt": ", ".join(s["display_name"] for s in g["support_users"]),
            "mitglieder": ", ".join(m["display_name"] for m in g["members"])}


@router.post("/org-groups")
def create_group(data: GroupIn, user: CurrentUser = Depends(partner_or_admin),
                 db: Database = Depends(get_db)):
    with db.tx() as c:
        if c.execute("SELECT 1 FROM org_groups WHERE name = ?", (data.name.strip(),)).fetchone():
            raise HTTPException(409, "Eine Gruppe mit diesem Namen gibt es schon.")
        cur = c.execute("INSERT INTO org_groups (name, kind, min_present, max_absent, note, "
                        "needs_substitute, hide_in_calendar) VALUES (?, 'vertretung', ?, ?, ?, ?, ?)",
                        (data.name.strip(), data.min_present, data.max_absent, data.note,
                         SUB_MODES[data.substitute_mode], int(data.hide_in_calendar)))
        _save_members(c, cur.lastrowid, data.member_ids)
        _save_support(c, cur.lastrowid, data.support_group_ids)
        _save_support_users(c, cur.lastrowid, data.support_user_ids, data.member_ids)
        g = _group(c, cur.lastrowid)
        audit.log(c, actor_id=user.id, target_user_id=None, entity="gruppe", entity_id=g["id"],
                  action="angelegt", new=_audit_group(g))
    return g


@router.put("/org-groups/{gid}")
def update_group(gid: int, data: GroupIn, user: CurrentUser = Depends(partner_or_admin),
                 db: Database = Depends(get_db)):
    with db.tx() as c:
        old = _group(c, gid)
        if c.execute("SELECT 1 FROM org_groups WHERE name = ? AND id != ?",
                     (data.name.strip(), gid)).fetchone():
            raise HTTPException(409, "Eine Gruppe mit diesem Namen gibt es schon.")
        c.execute("UPDATE org_groups SET name = ?, min_present = ?, max_absent = ?, "
                  "note = ?, needs_substitute = ?, hide_in_calendar = ? WHERE id = ?",
                  (data.name.strip(), data.min_present, data.max_absent, data.note,
                   SUB_MODES[data.substitute_mode], int(data.hide_in_calendar), gid))
        _save_members(c, gid, data.member_ids)
        _save_support(c, gid, data.support_group_ids)
        _save_support_users(c, gid, data.support_user_ids, data.member_ids)
        new = _group(c, gid)
        if _audit_group(old) != _audit_group(new):
            audit.log(c, actor_id=user.id, target_user_id=None, entity="gruppe", entity_id=gid,
                      action="geaendert", old=_audit_group(old), new=_audit_group(new))
    return new


@router.delete("/org-groups/{gid}")
def delete_group(gid: int, user: CurrentUser = Depends(partner_or_admin),
                 db: Database = Depends(get_db)):
    with db.tx() as c:
        old = _group(c, gid)
        if c.execute("SELECT 1 FROM azubi_group_plans WHERE group_id = ? UNION "
                     "SELECT 1 FROM azubi_person_plans WHERE group_id = ?", (gid, gid)).fetchone():
            raise HTTPException(409, "Für diese Gruppe gibt es einen Arbeitszeitplan (Ausbildung). "
                                     "Beim Löschen gingen die Sollzeiten verloren. Bitte die Gruppe "
                                     "behalten oder zuerst die Pläne entfernen.")
        for t in ("long_day_swaps", "long_day_overrides", "long_day_gap_notices", "extra_school_days"):
            c.execute(f"DELETE FROM {t} WHERE group_id = ?", (gid,))
        c.execute("DELETE FROM check_rules WHERE group_id = ?", (gid,))
        c.execute("DELETE FROM org_group_members WHERE group_id = ?", (gid,))
        c.execute("DELETE FROM org_group_support WHERE group_id = ? OR support_group_id = ?",
                  (gid, gid))
        c.execute("DELETE FROM org_group_support_users WHERE group_id = ?", (gid,))
        c.execute("DELETE FROM org_groups WHERE id = ?", (gid,))
        audit.log(c, actor_id=user.id, target_user_id=None, entity="gruppe", entity_id=gid,
                  action="geloescht", old=_audit_group(old))
    return {"ok": True}


# Die Partner sind im Kalender ein eigener Block, aber keine angelegte Gruppe.
def _partner_calendar(c) -> dict:
    return {"hide_in_calendar": get_setting(c, "kalender_partner_ausblenden") == "1",
            "members": [dict(r) for r in c.execute(
                "SELECT id, display_name FROM users WHERE role = 'partner' AND active = 1 "
                "AND deleted_at IS NULL ORDER BY display_name")]}


@router.get("/partner-calendar")
def get_partner_calendar(user: CurrentUser = Depends(partner_or_admin),
                         db: Database = Depends(get_db)):
    with db.conn() as c:
        return _partner_calendar(c)


@router.put("/partner-calendar")
def set_partner_calendar(data: PartnerCalendarIn, user: CurrentUser = Depends(partner_or_admin),
                         db: Database = Depends(get_db)):
    with db.tx() as c:
        old = _partner_calendar(c)["hide_in_calendar"]
        if old != data.hide_in_calendar:
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                      ("kalender_partner_ausblenden", str(int(data.hide_in_calendar))))
            text = {True: "ja", False: "nein"}
            audit.log(c, actor_id=user.id, target_user_id=None, entity="einstellungen",
                      entity_id=None, action="geaendert",
                      old={"kalender_partner_ausblenden": text[old]},
                      new={"kalender_partner_ausblenden": text[data.hide_in_calendar]})
        return _partner_calendar(c)


# ----------------------------------------------------------------- Prüfregeln
@router.get("/check-rules/types")
def rule_types(user: CurrentUser = Depends(partner_or_admin)):
    return [{"code": k, "label": v["label"], "params": v["params"], "param_kinds": v["param_kinds"],
             "needs_group": v["needs_group"], "help": v["help"]} for k, v in RULE_TYPES.items()]


@router.get("/check-rules")
def list_rules(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        rows = c.execute(
            """SELECT r.*, u.display_name AS user_name, g.name AS group_name FROM check_rules r
               LEFT JOIN users u ON u.id = r.user_id LEFT JOIN org_groups g ON g.id = r.group_id
               ORDER BY r.id""").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["params"] = json.loads(r["params"] or "{}")
        d["active"] = bool(r["active"])
        spec = RULE_TYPES.get(r["rule_type"], {})
        d["type_label"] = spec.get("label", r["rule_type"])
        # Anzeige: Beschriftung -> Wert
        d["params_shown"] = {label: d["params"][k] for k, label in spec.get("params", {}).items()
                             if d["params"].get(k)}
        out.append(d)
    return out


def _validate_rule(c, data: RuleIn) -> dict:
    spec = RULE_TYPES.get(data.rule_type)
    if spec is None:
        raise HTTPException(400, "Unbekannte Regelart.")
    if data.user_id and data.group_id:
        raise HTTPException(400, "Eine Regel gilt entweder für eine Person oder für eine Gruppe.")
    params = {k: str(v).strip() for k, v in data.params.items() if k in spec["params"] and v}
    if data.rule_type == "sperrzeit":
        try:
            von, bis = date.fromisoformat(params["von"]), date.fromisoformat(params["bis"])
        except (KeyError, ValueError):
            raise HTTPException(400, "Bitte „von“ und „bis“ als Datum angeben.")
        if bis < von:
            raise HTTPException(400, "„bis“ liegt vor „von“.")
    if spec["needs_group"] and not data.group_id:
        raise HTTPException(400, "Diese Regel gilt immer für eine Gruppe – bitte eine Gruppe wählen.")
    if data.group_id and not c.execute("SELECT 1 FROM org_groups WHERE id = ?",
                                       (data.group_id,)).fetchone():
        raise HTTPException(400, "Unbekannte Gruppe.")
    return params


@router.post("/check-rules")
def create_rule(data: RuleIn, user: CurrentUser = Depends(partner_or_admin),
                db: Database = Depends(get_db)):
    from ..timeutil import now_utc, to_db
    with db.tx() as c:
        params = _validate_rule(c, data)
        cur = c.execute(
            """INSERT INTO check_rules (user_id, group_id, rule_type, params, active, note,
                   created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (data.user_id, data.group_id, data.rule_type, json.dumps(params, ensure_ascii=False),
             int(data.active), data.note, to_db(now_utc()), user.id))
        audit.log(c, actor_id=user.id, target_user_id=data.user_id, entity="pruefregel",
                  entity_id=cur.lastrowid, action="angelegt",
                  new={"rule_type": data.rule_type, "group_id": data.group_id, **params,
                       "note": data.note})
    return {"id": cur.lastrowid}


@router.delete("/check-rules/{rid}")
def delete_rule(rid: int, user: CurrentUser = Depends(partner_or_admin),
                db: Database = Depends(get_db)):
    with db.tx() as c:
        old = c.execute("SELECT * FROM check_rules WHERE id = ?", (rid,)).fetchone()
        if old is None:
            raise HTTPException(404, "Nicht gefunden.")
        c.execute("DELETE FROM check_rules WHERE id = ?", (rid,))
        audit.log(c, actor_id=user.id, target_user_id=old["user_id"], entity="pruefregel",
                  entity_id=rid, action="geloescht",
                  old={"rule_type": old["rule_type"], "group_id": old["group_id"],
                       **json.loads(old["params"] or "{}"), "note": old["note"]})
    return {"ok": True}
