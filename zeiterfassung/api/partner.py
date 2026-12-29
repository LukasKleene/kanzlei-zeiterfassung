"""Übersicht für Partner und Änderungsprotokoll."""

from __future__ import annotations

import json
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from ..calc import Calculator, month_range
from ..db import Database
from ..deps import CurrentUser, current_user, get_db, partner, partner_or_admin
from ..expiry import expiry_reminder
from ..presence import presence_by_group
from ..timeutil import day_bounds_utc, from_db, local_today, now_utc, to_db, to_local_str

router = APIRouter(prefix="/api", tags=["Partner"])


def _group_names(c) -> dict[int, list[str]]:
    """Gruppennamen je Person, alphabetisch."""
    names: dict[int, list[str]] = {}
    for r in c.execute("""SELECT m.user_id, g.name FROM org_group_members m
                          JOIN org_groups g ON g.id = m.group_id ORDER BY g.name"""):
        names.setdefault(r["user_id"], []).append(r["name"])
    return names


@router.get("/partner/overview")
def overview(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    """Alle aktiven Personen mit Anwesenheit, Monatsstunden und Überstundenkonto.

    Gearbeitete Stunden zählen bis jetzt. Über-/Unterstunden und Konto enden gestern: Mit dem
    laufenden Tag stünde sonst jede Person morgens mit einem vollen Tag im Minus."""
    today = local_today()
    first, _ = month_range(today.strftime("%Y-%m"))
    out = []
    with db.conn() as c:
        groups = _group_names(c)
        users = c.execute("SELECT id FROM users WHERE active = 1 ORDER BY display_name").fetchall()
        for u in users:
            calc = Calculator(c, u["id"])
            st = calc.status()
            month_days = calc.days(first, today)
            out.append({
                "id": u["id"],
                "display_name": calc.user["display_name"],
                "role": calc.user["role"],
                "is_admin": bool(calc.user["is_admin"]),
                "groups": groups.get(u["id"], []),
                "has_schedule": calc.schedule_for(today) is not None,
                "running": st["running"],
                "running_since": st["running_since"],
                "month_worked": sum(d.net for d in month_days if d.employed),
                # Überstundenabbau mindert das Soll und ist kein Minus des Monats; vom Konto
                # ("balance") ist er abgezogen
                "month_diff": sum(d.diff + d.reduced for d in month_days if d.counts and d.date < today),
                "balance": st["balance_until_yesterday"],
                "open_hints": sum(len(d.hints) for d in month_days),
            })
    return out


@router.get("/partner/anwesenheit")
def anwesenheit(user: CurrentUser = Depends(partner), db: Database = Depends(get_db)):
    """Dashboard: wer ist je Gruppe gerade da? Nur Partner (zeigt auch Krankheit)."""
    with db.conn() as c:
        return presence_by_group(c)


@router.get("/audit")
def audit_log(user_id: int | None = None, von: date | None = None, bis: date | None = None,
              limit: int = Query(200, ge=1, le=2000),
              user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Änderungsprotokoll – nur für Partner (auch nicht für die Verwaltung)."""
    if not user.is_partner:
        raise HTTPException(403, "Das Änderungsprotokoll ist nur für Partner einsehbar.")
    where, params = [], []
    if user_id:
        where.append("a.target_user_id = ?")
        params.append(user_id)
    if von:
        where.append("a.created_at >= ?")
        params.append(to_db(day_bounds_utc(von)[0]))
    if bis:
        where.append("a.created_at < ?")
        params.append(to_db(day_bounds_utc(bis)[1]))
    sql = """SELECT a.*, ua.display_name AS actor_name, ut.display_name AS target_name
             FROM audit_log a
             LEFT JOIN users ua ON ua.id = a.actor_id
             LEFT JOIN users ut ON ut.id = a.target_user_id"""
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY a.id DESC LIMIT ?"
    params.append(limit)
    with db.conn() as c:
        rows = c.execute(sql, params).fetchall()
    return [{
        "id": r["id"],
        "created_at": to_local_str(from_db(r["created_at"])),
        "actor": r["actor_name"], "actor_id": r["actor_id"],
        "target": r["target_name"], "target_user_id": r["target_user_id"],
        "entity": r["entity"], "entity_id": r["entity_id"], "action": r["action"],
        "old": json.loads(r["old_json"]) if r["old_json"] else None,
        "new": json.loads(r["new_json"]) if r["new_json"] else None,
        "reason": r["reason"],
    } for r in rows]


@router.get("/notifications")
def notifications(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    if user.is_partner:
        with db.tx() as c:
            expiry_reminder(c)
    with db.conn() as c:
        rows = c.execute("SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 50",
                         (user.id,)).fetchall()
        unread = c.execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL",
                           (user.id,)).fetchone()[0]
    return {"unread": unread, "items": [
        {**dict(r), "created_at": to_local_str(from_db(r["created_at"]))} for r in rows]}


@router.post("/notifications/read-all")
def notifications_read_all(user: CurrentUser = Depends(current_user),
                           db: Database = Depends(get_db)):
    with db.tx() as c:
        c.execute("UPDATE notifications SET read_at = ? WHERE user_id = ? AND read_at IS NULL",
                  (to_db(now_utc()), user.id))
    return {"ok": True}


@router.post("/notifications/{nid}/read")
def notification_read(nid: int, user: CurrentUser = Depends(current_user),
                      db: Database = Depends(get_db)):
    with db.tx() as c:
        c.execute("UPDATE notifications SET read_at = ? WHERE id = ? AND user_id = ? "
                  "AND read_at IS NULL", (to_db(now_utc()), nid, user.id))
    return {"ok": True}

