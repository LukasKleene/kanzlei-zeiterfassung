"""Urlaub und Abwesenheiten: Antrag, Prüfung, Entscheidung, Urlaubskonto, Übersichten."""

from __future__ import annotations

import json
import sqlite3
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .. import audit, urlaub_start
from ..calc import WEEKDAY_COLS, month_range
from ..checks import FOR_PARTNERS, available_on, problems_for, public_label, run_checks
from ..db import Database, get_setting
from ..deps import CurrentUser, current_user, get_db, partner, partner_or_admin
from ..expiry import candidates, decide as expiry_decide_one, expiry_date
from ..holidays import holiday_name
from ..notify import notify, partner_ids
from ..pdf_vacation import absence_request_pdf, vacation_calendar_pdf, vacation_overview_pdf
from ..timeutil import from_db, local_today, now_utc, to_db, to_local_str
from ..vacation import ADJUSTMENT_KINDS, Person, Request, absence_fraction, fmt_d, fmt_days, \
    fmt_ranges, iter_dates, user_groups

router = APIRouter(prefix="/api", tags=["Urlaub"])


class AbsenceIn(BaseModel):
    type_code: str
    start_date: date
    end_date: date
    start_half: bool = False
    end_half: bool = False
    comment: str | None = Field(None, max_length=1000)
    user_id: int | None = None          # Partner/Verwaltung: für eine andere Person eintragen
    substitute_id: int | None = None    # Vertretung: bestimmte Person anfragen …
    substitute_team: bool = False       # … oder offene Anfrage an alle, die infrage kommen


class SubstituteIn(BaseModel):
    substitute_id: int | None = None
    substitute_team: bool = False


class SubstitutionAnswerIn(BaseModel):
    accept: bool
    note: str | None = Field(None, max_length=500)


class DecisionIn(BaseModel):
    approve: bool
    note: str | None = Field(None, max_length=1000)


class CancelIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class ExpiryItem(BaseModel):
    user_id: int
    decision: str = Field(..., pattern="^(hinweisen|nicht_melden)$")


class ExpiryIn(BaseModel):
    year: int = Field(..., ge=2000, le=2100)
    items: list[ExpiryItem] = Field(..., min_length=1, max_length=500)


class AdjustmentIn(BaseModel):
    user_id: int
    year: int = Field(..., ge=2000, le=2100)
    kind: str = Field(..., pattern="^(startbestand|bereits_genommen|zusatz|korrektur)$")
    days: float = Field(..., ge=-366, le=366)
    reason: str = Field(..., min_length=3, max_length=500)


# ------------------------------------------------------------------- Hilfen
def _can_enter_for_others(user: CurrentUser) -> bool:
    # Annahme: Partner und Verwaltung dürfen Abwesenheiten für andere eintragen
    # (z. B. telefonische Krankmeldung). Alles wird protokolliert.
    return user.is_partner or user.is_admin


def _check_locked(c: sqlite3.Connection, start: date, end: date) -> None:
    months = {d.strftime("%Y-%m") for d in (start, end)}
    y, m = start.year, start.month
    while (y, m) < (end.year, end.month):
        m += 1
        if m > 12:
            y, m = y + 1, 1
        months.add(f"{y}-{m:02d}")
    for month in sorted(months):
        if c.execute("SELECT 1 FROM period_locks WHERE month = ?", (month,)).fetchone():
            raise HTTPException(409, f"Der Monat {month} ist abgeschlossen und kann nicht mehr "
                                     "geändert werden.")


class _People:
    """Zwischenspeicher für Person-Objekte innerhalb einer Anfrage."""

    def __init__(self, conn):
        self.conn, self.cache = conn, {}

    def __call__(self, uid: int) -> Person:
        if uid not in self.cache:
            self.cache[uid] = Person(self.conn, uid)
        return self.cache[uid]


ABSENCE_SQL = """SELECT a.*, t.label AS type_label, t.counts_vacation, t.needs_approval,
                        t.credits_target, u.display_name AS user_name,
                        cb.display_name AS created_by_name, db.display_name AS decided_by_name,
                        su.display_name AS sub_user_name
                 FROM absences a
                 JOIN absence_types t ON t.code = a.type_code
                 JOIN users u ON u.id = a.user_id
                 LEFT JOIN users cb ON cb.id = a.created_by
                 LEFT JOIN users db ON db.id = a.decided_by
                 LEFT JOIN users su ON su.id = a.sub_user_id"""

# Anträge, die erst noch eine Vertretung brauchen, liegen den Partnern noch nicht vor.
WAITING_SUB = ("offen", "abgelehnt")


def _sub_days(row) -> list[date]:
    return [date.fromisoformat(x) for x in json.loads(row["sub_days"] or "[]")]


def _substitute_view(row) -> dict | None:
    """Stand der Vertretung (für antragstellende Person und Partner)."""
    if not row["sub_status"]:
        return None
    return {"status": row["sub_status"], "team": bool(row["sub_team"]),
            "user_id": row["sub_user_id"], "name": row["sub_user_name"],
            "group": row["sub_group"], "days_text": fmt_ranges(_sub_days(row)),
            "at": to_local_str(from_db(row["sub_at"])), "note": row["sub_note"]}


def _public(row, people: _People, viewer: CurrentUser, *, checks: dict | None = None) -> dict:
    """Ein Eintrag, wie ihn `viewer` sehen darf (nur eigene Einträge oder Partner/Verwaltung)."""
    p = people(row["user_id"])
    days = p.days_of(row, exclude_sick=bool(row["counts_vacation"]))
    stored = json.loads(row["check_result"]) if row["check_result"] else None
    return {
        "id": row["id"], "user_id": row["user_id"], "user_name": row["user_name"],
        "type_code": row["type_code"], "type_label": row["type_label"],
        "counts_vacation": bool(row["counts_vacation"]),
        "start_date": row["start_date"], "end_date": row["end_date"],
        "start_half": bool(row["start_half"]), "end_half": bool(row["end_half"]),
        "days": sum(days.values()),
        "status": row["status"], "comment": row["comment"],
        "problems": problems_for((checks or stored or {}).get("problems", []),
                                 full=viewer.sees_all),
        "created_at": to_local_str(from_db(row["created_at"])),
        "created_by": row["created_by"], "created_by_name": row["created_by_name"],
        "decided_at": to_local_str(from_db(row["decided_at"])),
        "decided_by_name": row["decided_by_name"], "decision_note": row["decision_note"],
        "substitute": _substitute_view(row),
        "waiting_substitute": row["status"] == "beantragt" and row["sub_status"] in WAITING_SUB,
    }


def _audit_view(row) -> dict:
    return {"art": row["type_code"], "von": row["start_date"], "bis": row["end_date"],
            "halb_beginn": bool(row["start_half"]), "halb_ende": bool(row["end_half"]),
            "status": row["status"], "kommentar": row["comment"]}


def _period(row) -> str:
    s, e = row["start_date"], row["end_date"]
    txt = fmt_d(s) if s == e else f"{fmt_d(s)}–{fmt_d(e)}"
    return txt + (" (halber Tag)" if s == e and (row["start_half"] or row["end_half"]) else "")


def _cal_link(row) -> str:
    """Kalender im Monat, in dem die Abwesenheit beginnt (sonst öffnet er den aktuellen Monat)."""
    return f"#/urlaub/kalender?monat={str(row['start_date'])[:7]}"


def _own_link(row) -> str:
    """„Mein Urlaub“ im Jahr der Abwesenheit."""
    return f"#/urlaub?jahr={str(row['start_date'])[:4]}"


def _request(data: AbsenceIn, uid: int, exclude_id: int | None = None) -> Request:
    return Request(user_id=uid, type_code=data.type_code, start_date=data.start_date,
                   end_date=data.end_date, start_half=data.start_half, end_half=data.end_half,
                   exclude_id=exclude_id)


def _get(c, absence_id: int):
    row = c.execute(ABSENCE_SQL + " WHERE a.id = ?", (absence_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Eintrag nicht gefunden.")
    return row


def _recheck(c, row) -> dict:
    req = Request(user_id=row["user_id"], type_code=row["type_code"],
                  start_date=date.fromisoformat(row["start_date"]),
                  end_date=date.fromisoformat(row["end_date"]),
                  start_half=bool(row["start_half"]), end_half=bool(row["end_half"]),
                  exclude_id=row["id"])
    return run_checks(c, req)


def _substitute_problem(c, row, need: dict | None) -> list[dict]:
    """Problempunkt für die Partner: Vertretung nötig – wer hat bestätigt, passt das noch?"""
    if not need and row["sub_status"] != "bestaetigt":
        return []
    if row["sub_status"] == "bestaetigt":
        days = [date.fromisoformat(x) for x in need["days"]] if need else _sub_days(row)
        txt = (f"Vertretung ({row['sub_group']}): {row['sub_user_name']} hat am "
               f"{fmt_d(to_local_str(from_db(row['sub_at']))[:10])} bestätigt – für {fmt_ranges(days)}.")
        level = "info"
        missing = available_on(c, row["sub_user_id"], days)
        if missing:
            txt += (f" Achtung: {row['sub_user_name']} ist inzwischen selbst nicht da am "
                    f"{fmt_ranges(missing)}.")
            level = "problem"
        p = {"code": "vertretung_bestaetigt", "level": level, "text": txt}
    else:
        txt = f"Vertretung ({need['group']}) nötig für {need['days_text']}, aber nicht bestätigt"
        txt += " – niemand aus der Gruppe ist an allen Tagen da." if not need["candidates"] else "."
        p = {"code": "vertretung_fehlt", "level": "problem", "text": txt}
    p["audience"] = FOR_PARTNERS
    return [p]


def _ask_substitute(c, row, need: dict, sub_id: int | None, team: bool) -> bool:
    """Vertretung anfragen. Gibt False zurück, wenn niemand infrage kommt (der Antrag geht
    dann gleich mit Problempunkt an die Partner)."""
    cands = {x["id"]: x["name"] for x in need["candidates"]}
    if not cands:
        c.execute("UPDATE absences SET sub_status = NULL, sub_user_id = NULL, sub_team = 0, "
                  "sub_pool = NULL, sub_days = ?, sub_group = ? WHERE id = ?",
                  (json.dumps(need["days"]), need["group"], row["id"]))
        return False
    if team:
        pool, sub_id = list(cands), None
    elif sub_id in cands:
        pool = [sub_id]
    elif sub_id:
        raise HTTPException(400, "Die gewählte Person gehört nicht zur Gruppe oder ist an den "
                                 "betroffenen Tagen nicht da.")
    else:
        raise HTTPException(400, f"In „{need['group']}“ muss eine Vertretung aus der Gruppe "
                                 "bestätigen. Bitte eine Person auswählen oder offen anfragen.")
    c.execute("""UPDATE absences SET sub_status = 'offen', sub_user_id = ?, sub_team = ?,
                     sub_pool = ?, sub_days = ?, sub_group = ?, sub_at = NULL, sub_note = NULL
                 WHERE id = ?""",
              (sub_id, int(team), json.dumps(pool), json.dumps(need["days"]), need["group"],
               row["id"]))
    if team:
        title = f"Vertretung gesucht: {row['user_name']}, {_period(row)}"
        body = f"Vertretung nötig am {need['days_text']}. Wer kann, übernimmt."
    else:
        title = f"{row['user_name']} bittet Sie um Vertretung: {_period(row)}"
        body = f"Vertretung nötig am {need['days_text']}. Bitte bestätigen oder ablehnen."
    notify(c, pool, kind="vertretung_anfrage", title=title, body=body, link="#/urlaub/vertretung")
    return True


def _notify_partners_new(c, row, problems: list[dict], days: float) -> None:
    n_prob = sum(1 for p in problems_for(problems, full=True) if p["level"] == "problem")
    notify(c, partner_ids(c, exclude=row["user_id"]), kind="antrag_neu",
           title=f"Neuer Antrag: {row['user_name']} – {row['type_label']} {_period(row)}",
           body=f"{fmt_days(days)} Arbeitstag(e). "
                + (f"{n_prob} Problempunkt(e)." if n_prob else "Keine Problempunkte."),
           link="#/urlaub/antraege")


def _sub_audit(row) -> dict:
    return {"vertretung": row["sub_user_name"] or ("offene Anfrage" if row["sub_team"] else None),
            "vertretung_status": row["sub_status"]}


def _store_checks(c, absence_id: int, problems: list[dict]) -> None:
    c.execute("UPDATE absences SET check_result = ? WHERE id = ?",
              (json.dumps({"problems": problems}, ensure_ascii=False), absence_id))


# ---------------------------------------------------------------- Endpunkte
@router.get("/absence-types")
def absence_types(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    with db.conn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM absence_types WHERE active = 1")]


@router.post("/absences/check")
def check(data: AbsenceIn, user: CurrentUser = Depends(current_user),
          db: Database = Depends(get_db)):
    """Vorschau: Arbeitstage und Problempunkte, ohne etwas zu speichern."""
    uid = data.user_id or user.id
    if uid != user.id and not _can_enter_for_others(user):
        raise HTTPException(403, "Keine Berechtigung.")
    with db.conn() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        res = run_checks(c, _request(data, uid))
    res["problems"] = problems_for(res["problems"], full=user.sees_all)
    return res


@router.post("/absences")
def create(data: AbsenceIn, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    uid = data.user_id or user.id
    for_other = uid != user.id
    if for_other and not _can_enter_for_others(user):
        raise HTTPException(403, "Sie können nur für sich selbst Abwesenheiten eintragen.")
    now = to_db(now_utc())
    with db.tx() as c:
        target = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        if target is None:
            raise HTTPException(404, "Unbekannte Person.")
        t = c.execute("SELECT * FROM absence_types WHERE code = ? AND active = 1",
                      (data.type_code,)).fetchone()
        if t is None:
            raise HTTPException(400, "Unbekannte Art der Abwesenheit.")
        _check_locked(c, data.start_date, data.end_date)
        res = run_checks(c, _request(data, uid))
        if res["errors"]:
            raise HTTPException(400, " ".join(res["errors"]))
        decided_by = decided_at = None
        if not t["needs_approval"]:
            status = "genehmigt"            # z. B. Krankheit: wird nur erfasst
        elif for_other and user.is_partner:
            status, decided_by, decided_at = "genehmigt", user.id, now
        else:
            status = "beantragt"
        cur = c.execute(
            """INSERT INTO absences (user_id, type_code, start_date, end_date, start_half, end_half,
                   status, comment, check_result, created_at, created_by, decided_at, decided_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (uid, data.type_code, data.start_date.isoformat(), data.end_date.isoformat(),
             int(data.start_half), int(data.end_half), status, (data.comment or "").strip() or None,
             json.dumps({"problems": res["problems"]}, ensure_ascii=False), now, user.id,
             decided_at, decided_by))
        row = _get(c, cur.lastrowid)
        need = res.get("substitution") if status == "beantragt" else None
        waiting = False
        if need:
            waiting = _ask_substitute(c, row, need, data.substitute_id, data.substitute_team)
            row = _get(c, row["id"])
            res["problems"] += _substitute_problem(c, row, need)
            _store_checks(c, row["id"], res["problems"])
        audit.log(c, actor_id=user.id, target_user_id=uid, entity="abwesenheit",
                  entity_id=row["id"], action="beantragt" if status == "beantragt" else "eingetragen",
                  new=_audit_view(row) | (_sub_audit(row) if need else {}))
        if status == "beantragt" and not waiting:
            _notify_partners_new(c, row, res["problems"], res["days"])
        elif data.type_code == "krank" and not for_other:
            notify(c, partner_ids(c, exclude=uid), kind="krankmeldung",
                   title=f"Krankmeldung: {target['display_name']} {_period(row)}",
                   link=_cal_link(row))
        if for_other:
            notify(c, [uid], kind="abwesenheit_eingetragen",
                   title=f"{user.display_name} hat für Sie eingetragen: {t['label']} {_period(row)}",
                   body=None if status != "beantragt" else
                   "Der Antrag wartet auf die Bestätigung der Vertretung." if waiting else
                   "Der Antrag liegt den Partnern vor.",
                   link=_cal_link(row) if status == "genehmigt" else _own_link(row))
        out = _public(row, _People(c), user)
    return out


@router.get("/absences")
def list_absences(user_id: int | None = None, jahr: int | None = Query(None, ge=2000, le=2100),
                  status: str | None = Query(None, pattern="^(beantragt|genehmigt|abgelehnt|storniert)$"),
                  user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Abwesenheiten einer Person (Standard: eigene). Partner/Verwaltung: user_id=0 für alle."""
    where, params = [], []
    if user_id == 0:
        if not user.sees_all:
            raise HTTPException(403, "Keine Berechtigung.")
    else:
        uid = user_id or user.id
        if not user.can_view(uid):
            raise HTTPException(403, "Keine Berechtigung.")
        where.append("a.user_id = ?")
        params.append(uid)
    if jahr:
        where.append("a.start_date <= ? AND a.end_date >= ?")
        params += [f"{jahr}-12-31", f"{jahr}-01-01"]
    if status:
        where.append("a.status = ?")
        params.append(status)
    sql = ABSENCE_SQL + (" WHERE " + " AND ".join(where) if where else "") + \
        " ORDER BY a.start_date DESC, a.id DESC LIMIT 1000"
    with db.conn() as c:
        people = _People(c)
        return [_public(r, people, user) for r in c.execute(sql, params).fetchall()]


@router.get("/absences/pending")
def pending(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    """Offene Anträge mit aktuell neu berechneten Problempunkten.

    Anträge, die noch auf eine Vertretung warten, sind mit waiting_substitute gekennzeichnet
    und können noch nicht entschieden werden.
    """
    with db.conn() as c:
        people = _People(c)
        rows = c.execute(ABSENCE_SQL + " WHERE a.status = 'beantragt' ORDER BY a.start_date").fetchall()
        out = []
        for r in rows:
            res = _recheck(c, r)
            res["problems"] += _substitute_problem(c, r, res.get("substitution"))
            d = _public(r, people, user, checks=res)
            d["errors"] = res["errors"]
            d["after"] = res.get("after") or {}
            d["can_decide"] = (user.is_partner and r["user_id"] != user.id
                               and not d["waiting_substitute"])
            out.append(d)
    return out


@router.post("/absences/{absence_id}/decision")
def decide(absence_id: int, data: DecisionIn, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    if not user.is_partner:
        raise HTTPException(403, "Nur Partner entscheiden über Anträge.")
    note = (data.note or "").strip() or None
    if not data.approve and not note:
        raise HTTPException(400, "Bitte bei einer Ablehnung kurz begründen.")
    now = to_db(now_utc())
    with db.tx() as c:
        row = _get(c, absence_id)
        if row["user_id"] == user.id:
            raise HTTPException(403, "Über eigene Anträge entscheidet ein anderer Partner.")
        if row["status"] != "beantragt":
            raise HTTPException(409, "Über diesen Antrag wurde bereits entschieden "
                                     f"(Status: {row['status']}).")
        if row["sub_status"] in WAITING_SUB:
            raise HTTPException(409, "Der Antrag wartet noch auf die Bestätigung der Vertretung.")
        _check_locked(c, date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"]))
        res = _recheck(c, row)
        res["problems"] += _substitute_problem(c, row, res.get("substitution"))
        if data.approve and res["errors"]:
            raise HTTPException(409, "Der Antrag kann so nicht genehmigt werden: "
                                + " ".join(res["errors"]))
        status = "genehmigt" if data.approve else "abgelehnt"
        c.execute("""UPDATE absences SET status = ?, decided_at = ?, decided_by = ?,
                         decision_note = ?, check_result = ? WHERE id = ?""",
                  (status, now, user.id, note,
                   json.dumps({"problems": res["problems"]}, ensure_ascii=False), absence_id))
        new = _get(c, absence_id)
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
                  entity_id=absence_id, action=status, old=_audit_view(row), new=_audit_view(new),
                  reason=note)
        notify(c, [row["user_id"]], kind=f"antrag_{status}",
               title=f"{row['type_label']} {_period(row)} {status} von {user.display_name}",
               body=note, link=_cal_link(row) if data.approve else _own_link(row))
        if row["sub_status"] == "bestaetigt":
            # Die Vertretung erfährt nur, ob es dabei bleibt – nicht die Begründung.
            days = fmt_ranges(_sub_days(row))
            notify(c, [row["sub_user_id"]], kind="vertretung_steht" if data.approve else
                   "vertretung_entfaellt",
                   title=(f"Vertretung steht fest: Sie vertreten {row['user_name']} am {days}"
                          if data.approve else
                          f"Vertretung entfällt: {row['user_name']} am {days}"),
                   link="#/urlaub/vertretung")
        out = _public(new, _People(c), user)
    return out


@router.post("/absences/{absence_id}/cancel")
def cancel(absence_id: int, data: CancelIn, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    """Zurückziehen bzw. stornieren.

    Annahme: Die Person selbst kann offene Anträge jederzeit zurückziehen, selbst erfasste
    Krankheit korrigieren und genehmigte Abwesenheiten stornieren, solange sie noch nicht
    begonnen haben (die Partner werden informiert). Partner und Verwaltung dürfen alles
    stornieren.
    """
    today = local_today().isoformat()
    with db.tx() as c:
        row = _get(c, absence_id)
        own = row["user_id"] == user.id
        boss = user.is_partner or user.is_admin
        if row["status"] not in ("beantragt", "genehmigt"):
            raise HTTPException(409, "Dieser Eintrag ist bereits abgeschlossen.")
        if not boss:
            if not own:
                raise HTTPException(403, "Keine Berechtigung.")
            if (row["status"] == "genehmigt" and row["needs_approval"]
                    and row["start_date"] <= today):
                raise HTTPException(403, "Bereits begonnene genehmigte Abwesenheiten kann nur "
                                         "ein Partner oder die Verwaltung ändern.")
        _check_locked(c, date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"]))
        c.execute("UPDATE absences SET status = 'storniert' WHERE id = ?", (absence_id,))
        new = _get(c, absence_id)
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
                  entity_id=absence_id, action="storniert", old=_audit_view(row),
                  new=_audit_view(new), reason=data.reason.strip())
        title = f"{row['type_label']} {_period(row)} von {row['user_name']} storniert"
        if own:
            if row["status"] == "genehmigt" and row["needs_approval"] or row["status"] == "beantragt":
                notify(c, partner_ids(c, exclude=user.id), kind="storniert", title=title,
                       body=data.reason.strip(), link=_cal_link(row))
        else:
            notify(c, [row["user_id"]], kind="storniert",
                   title=f"{user.display_name} hat storniert: {row['type_label']} {_period(row)}",
                   body=data.reason.strip(), link=_own_link(row))
        if row["sub_status"] in ("offen", "bestaetigt"):
            whom = ([row["sub_user_id"]] if row["sub_status"] == "bestaetigt"
                    else json.loads(row["sub_pool"] or "[]"))
            notify(c, [u for u in whom if u != user.id], kind="vertretung_entfaellt",
                   title=f"Vertretung entfällt: {row['user_name']} {_period(row)}",
                   link="#/urlaub/vertretung")
    return {"ok": True}


# ------------------------------------------------------------- Vertretung
def _sub_request_view(row, viewer_id: int) -> dict:
    """Was die (angefragte) Vertretung sehen darf: Person, Zeitraum, Tage – keine Begründung,
    keine Art außer „Urlaub“."""
    return {"id": row["id"], "user_name": row["user_name"],
            "type_label": public_label(row["type_code"], row["type_label"]),
            "start_date": row["start_date"], "end_date": row["end_date"],
            "start_half": bool(row["start_half"]), "end_half": bool(row["end_half"]),
            "group": row["sub_group"], "days_text": fmt_ranges(_sub_days(row)),
            "team": bool(row["sub_team"]), "sub_status": row["sub_status"],
            "status": row["status"] if row["sub_user_id"] == viewer_id else None,
            "mine": row["sub_user_id"] == viewer_id}


@router.get("/substitutions")
def substitutions(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Vertretungsanfragen an mich (offen) und meine Zusagen (laufend/künftig)."""
    today = local_today().isoformat()
    with db.conn() as c:
        rows = c.execute(ABSENCE_SQL + """ WHERE a.status = 'beantragt' AND a.sub_status = 'offen'
                         AND a.user_id != ? ORDER BY a.start_date""", (user.id,)).fetchall()
        open_ = [_sub_request_view(r, user.id) for r in rows
                 if user.id in json.loads(r["sub_pool"] or "[]")]
        rows = c.execute(ABSENCE_SQL + """ WHERE a.sub_user_id = ? AND a.sub_status = 'bestaetigt'
                         AND a.status IN ('beantragt','genehmigt') AND a.end_date >= ?
                         ORDER BY a.start_date""", (user.id, today)).fetchall()
        confirmed = [_sub_request_view(r, user.id) for r in rows]
    return {"open": open_, "confirmed": confirmed}


@router.post("/absences/{absence_id}/substitution")
def answer_substitution(absence_id: int, data: SubstitutionAnswerIn,
                        user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Die angefragte Person bestätigt oder lehnt ab. Bestätigen muss sie immer selbst."""
    note = (data.note or "").strip() or None
    now = to_db(now_utc())
    with db.tx() as c:
        row = _get(c, absence_id)
        if row["status"] != "beantragt" or row["sub_status"] != "offen":
            raise HTTPException(409, "Diese Anfrage ist nicht mehr offen.")
        if user.id not in json.loads(row["sub_pool"] or "[]") or row["user_id"] == user.id:
            raise HTTPException(403, "Diese Anfrage richtet sich nicht an Sie.")
        if data.accept:
            missing = available_on(c, user.id, _sub_days(row))
            if missing:
                raise HTTPException(409, f"Sie sind selbst nicht da am {fmt_ranges(missing)} und "
                                         "können deshalb nicht vertreten.")
            c.execute("UPDATE absences SET sub_status = 'bestaetigt', sub_user_id = ?, "
                      "sub_at = ?, sub_note = NULL WHERE id = ?", (user.id, now, absence_id))
        else:
            if row["sub_team"]:
                # Offene Anfrage: wer nicht kann, wird nur aus der Liste genommen.
                pool = [u for u in json.loads(row["sub_pool"]) if u != user.id]
                if pool:
                    c.execute("UPDATE absences SET sub_pool = ? WHERE id = ?",
                              (json.dumps(pool), absence_id))
                    audit.log(c, actor_id=user.id, target_user_id=row["user_id"],
                              entity="abwesenheit", entity_id=absence_id,
                              action="vertretung_abgelehnt", reason=note)
                    return {"ok": True}
            c.execute("UPDATE absences SET sub_status = 'abgelehnt', sub_user_id = ?, sub_at = ?, "
                      "sub_note = ? WHERE id = ?", (user.id, now, note, absence_id))
        new = _get(c, absence_id)
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
                  entity_id=absence_id,
                  action="vertretung_bestaetigt" if data.accept else "vertretung_abgelehnt",
                  old=_sub_audit(row), new=_sub_audit(new), reason=note)
        if data.accept:
            notify(c, [row["user_id"]], kind="vertretung_bestaetigt",
                   title=f"{user.display_name} vertritt Sie: {_period(row)}",
                   body="Ihr Antrag liegt jetzt den Partnern vor.", link=_own_link(row))
            if row["sub_team"]:
                others = [u for u in json.loads(row["sub_pool"]) if u != user.id]
                notify(c, others, kind="vertretung_vergeben",
                       title=f"Vertretung für {row['user_name']} ({_period(row)}) übernimmt "
                             f"{user.display_name}", link="#/urlaub/vertretung")
            res = _recheck(c, new)
            res["problems"] += _substitute_problem(c, new, res.get("substitution"))
            _store_checks(c, absence_id, res["problems"])
            _notify_partners_new(c, new, res["problems"], res["days"])
        else:
            who = "Niemand hat die offene Anfrage übernommen" if row["sub_team"] else \
                f"{user.display_name} kann Sie nicht vertreten"
            notify(c, [row["user_id"]], kind="vertretung_abgelehnt",
                   title=f"{who}: {_period(row)}",
                   body=(note + " – " if note else "") + "Bitte eine andere Vertretung anfragen.",
                   link=_own_link(row))
    return {"ok": True}


@router.get("/absences/{absence_id}/substitute-options")
def substitute_options(absence_id: int, user: CurrentUser = Depends(current_user),
                       db: Database = Depends(get_db)):
    """Wer kommt (jetzt) als Vertretung für diesen Antrag infrage?"""
    with db.conn() as c:
        row = _get(c, absence_id)
        if row["user_id"] != user.id and not _can_enter_for_others(user):
            raise HTTPException(403, "Keine Berechtigung.")
        return {"substitution": _recheck(c, row).get("substitution")}


@router.post("/absences/{absence_id}/substitute")
def choose_substitute(absence_id: int, data: SubstituteIn,
                      user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Antragsteller (oder Partner/Verwaltung) fragt eine (andere) Vertretung an."""
    with db.tx() as c:
        row = _get(c, absence_id)
        if row["user_id"] != user.id and not _can_enter_for_others(user):
            raise HTTPException(403, "Keine Berechtigung.")
        if row["status"] != "beantragt" or row["sub_status"] not in WAITING_SUB:
            raise HTTPException(409, "Für diesen Antrag kann keine Vertretung mehr angefragt werden.")
        res = _recheck(c, row)
        need = res.get("substitution")
        if not need:
            # Inzwischen keine Vertretung mehr nötig (z. B. Gruppe umgestellt).
            c.execute("UPDATE absences SET sub_status = NULL, sub_user_id = NULL, sub_team = 0, "
                      "sub_pool = NULL WHERE id = ?", (absence_id,))
            waiting = False
        else:
            waiting = _ask_substitute(c, row, need, data.substitute_id, data.substitute_team)
        new = _get(c, absence_id)
        res["problems"] += _substitute_problem(c, new, need)
        _store_checks(c, absence_id, res["problems"])
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
                  entity_id=absence_id, action="vertretung_angefragt",
                  old=_sub_audit(row), new=_sub_audit(new))
        if not waiting:
            _notify_partners_new(c, new, res["problems"], res["days"])
        return _public(new, _People(c), user)


# ----------------------------------------------------------- Urlaubskonto
@router.get("/vacation/account")
def account(jahr: int = Query(..., ge=2000, le=2100), user_id: int | None = None,
            user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    uid = user_id or user.id
    if not user.can_view(uid):
        raise HTTPException(403, "Keine Berechtigung.")
    with db.conn() as c:
        try:
            p = Person(c, uid)
        except ValueError:
            raise HTTPException(404, "Unbekannte Person.")
        acc = p.summary(jahr)
        adjustments = c.execute(
            """SELECT v.*, u.display_name AS created_by_name FROM vacation_adjustments v
               LEFT JOIN users u ON u.id = v.created_by WHERE v.user_id = ? AND v.year = ?
               ORDER BY v.id""", (uid, jahr)).fetchall()
        groups = [g["name"] for g in user_groups(c, uid)]
        sched = p.calc.schedule_for(date(jahr, 12, 31)) or p.calc.schedule_for(local_today())
    acc["adjustment_list"] = [dict(r) | {"kind_label": ADJUSTMENT_KINDS[r["kind"]]}
                              for r in adjustments]
    acc["user"] = {"id": uid, "display_name": p.user["display_name"]}
    acc["groups"] = groups
    acc["has_vacation_days"] = bool(sched and sched["vacation_days_per_year"])
    return acc


@router.post("/vacation/adjustments")
def add_adjustment(data: AdjustmentIn, user: CurrentUser = Depends(partner_or_admin),
                   db: Database = Depends(get_db)):
    if data.kind == "bereits_genommen" and data.days < 0:
        raise HTTPException(400, "Bitte die bereits genommenen Tage als positive Zahl angeben.")
    if round(data.days * 2) != data.days * 2:
        raise HTTPException(400, "Bitte ganze oder halbe Tage angeben.")
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ?", (data.user_id,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        cur = c.execute(
            """INSERT INTO vacation_adjustments (user_id, year, kind, days, reason, created_at,
                   created_by) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (data.user_id, data.year, data.kind, data.days, data.reason.strip(),
             to_db(now_utc()), user.id))
        audit.log(c, actor_id=user.id, target_user_id=data.user_id, entity="urlaubskonto",
                  entity_id=cur.lastrowid, action="angelegt", new=data.model_dump(),
                  reason=data.reason.strip())
    return {"id": cur.lastrowid}


@router.delete("/vacation/adjustments/{adj_id}")
def delete_adjustment(adj_id: int, data: CancelIn, user: CurrentUser = Depends(partner_or_admin),
                      db: Database = Depends(get_db)):
    with db.tx() as c:
        old = c.execute("SELECT * FROM vacation_adjustments WHERE id = ?", (adj_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Nicht gefunden.")
        c.execute("DELETE FROM vacation_adjustments WHERE id = ?", (adj_id,))
        audit.log(c, actor_id=user.id, target_user_id=old["user_id"], entity="urlaubskonto",
                  entity_id=adj_id, action="geloescht", old=dict(old), reason=data.reason.strip())
    return {"ok": True}


# ------------------------------------------------ Urlaub-Start (Sammeleingabe)
class UrlaubStartRow(BaseModel):
    user_id: int
    days_per_year: float = Field(..., ge=0, le=60)
    carry: float | None = Field(None, ge=-100, le=200)
    taken: float = Field(0, ge=0, le=366)
    open_days: float | None = Field(None, ge=-100, le=400)


class UrlaubStartIn(BaseModel):
    year: int = Field(..., ge=2000, le=2100)
    rows: list[UrlaubStartRow]
    book_deviation: bool = False
    reason: str | None = Field(None, max_length=500)


@router.get("/vacation/start")
def urlaub_start_list(jahr: int | None = Query(None, ge=2000, le=2100),
                      user: CurrentUser = Depends(partner_or_admin),
                      db: Database = Depends(get_db)):
    """Urlaubsstände bei Einführung: je Person Urlaubstage/Jahr, Übertrag, vor Start genommen."""
    today = local_today()
    year = jahr or today.year
    with db.conn() as c:
        ids = [r["id"] for r in c.execute(
            "SELECT id FROM users WHERE active = 1 AND deleted_at IS NULL "
            "ORDER BY role = 'partner' DESC, display_name")]
        rows = [urlaub_start.row_state(c, uid, year, today) for uid in ids]
    return {"year": year, "rows": rows}


@router.put("/vacation/start")
def urlaub_start_save(data: UrlaubStartIn, user: CurrentUser = Depends(partner_or_admin),
                      db: Database = Depends(get_db)):
    """Übernimmt die Stände mehrerer Personen (alles oder nichts), mit Änderungsprotokoll."""
    with db.tx() as c:
        n = sum(urlaub_start.apply_row(
            c, uid=r.user_id, year=data.year, days_per_year=r.days_per_year, carry=r.carry,
            taken=r.taken, open_days=r.open_days, book_deviation=data.book_deviation,
            reason=data.reason, actor_id=user.id) for r in data.rows)
    return {"changed": n}


# ------------------------------------------------- Resturlaub: Verfallhinweis
@router.get("/vacation/expiry")
def expiry_list(jahr: int | None = Query(None, ge=2000, le=2100),
                user: CurrentUser = Depends(partner), db: Database = Depends(get_db)):
    """Übersicht für Partner: Personen mit Übertrag und ob auf den Verfall hingewiesen wird."""
    today = local_today()
    year = jahr or today.year
    with db.conn() as c:
        exp = expiry_date(c, year)
        items = candidates(c, year, today)
    return {"year": year, "expiry": exp.isoformat() if exp else None,
            "deadline_passed": bool(exp and today > exp), "items": items}


@router.post("/vacation/expiry")
def expiry_decide(data: ExpiryIn, user: CurrentUser = Depends(partner),
                  db: Database = Depends(get_db)):
    """Je Person „hinweisen“ (Meldung an die Person) oder „nicht melden“ (kein Verfall)."""
    with db.tx() as c:
        out = []
        for it in data.items:
            if not c.execute("SELECT 1 FROM users WHERE id = ?", (it.user_id,)).fetchone():
                raise HTTPException(404, "Unbekannte Person.")
            try:
                out.append(expiry_decide_one(c, actor_id=user.id, year=data.year, user_id=it.user_id,
                                  decision=it.decision))
            except ValueError as e:
                raise HTTPException(400, str(e))
    return {"ok": True, "items": out}


# ------------------------------------------------------------- Übersichten
@router.get("/vacation/overview")
def overview(jahr: int = Query(..., ge=2000, le=2100), user: CurrentUser = Depends(partner_or_admin),
             db: Database = Depends(get_db)):
    """Jahresübersicht aller Personen: Anspruch, genommen, beantragt, Rest, Krankheitstage."""
    out = []
    y0, y1 = f"{jahr}-01-01", f"{jahr}-12-31"
    with db.conn() as c:
        users = c.execute("SELECT id FROM users WHERE active = 1 ORDER BY display_name").fetchall()
        for u in users:
            p = Person(c, u["id"])
            acc = p.summary(jahr)
            other: dict[str, float] = {}
            for a in c.execute(
                    """SELECT a.*, t.label FROM absences a JOIN absence_types t ON t.code = a.type_code
                       WHERE a.user_id = ? AND a.status = 'genehmigt' AND t.counts_vacation = 0
                         AND a.start_date <= ? AND a.end_date >= ?""", (u["id"], y1, y0)):
                n = sum(f for d, f in p.days_of(a).items() if d.year == jahr)
                other[a["type_code"]] = other.get(a["type_code"], 0) + n
            n_pending = c.execute("SELECT COUNT(*) FROM absences WHERE user_id = ? AND "
                                  "status = 'beantragt'", (u["id"],)).fetchone()[0]
            sched = p.calc.schedule_for(local_today())
            out.append({
                "id": u["id"], "display_name": p.user["display_name"], "role": p.user["role"],
                "tracked": acc["tracked"],
                "has_vacation_days": bool(sched and sched["vacation_days_per_year"]),
                "entitlement": acc["entitlement"], "carried_over": acc["carried_over"],
                "carryover_expires": acc["carryover_expires"],
                "carryover_expired": acc["carryover_expired"],
                "carryover_will_expire": acc["carryover_will_expire"],
                "taken": acc["taken"], "planned": acc["planned"], "pending": acc["pending"],
                "available": acc["available"],
                "available_after_pending": acc["available_after_pending"],
                "open_requests": n_pending,
                "other_days": other,
            })
    return out


# ------------------------------------------------------------- Antrag zum Ausdrucken
def _antrag(c, absence_id: int, user: CurrentUser) -> dict:
    """Ein Antrag mit allem, was auf das Papierformular gehört.

    Sichtbar für die Person selbst und Partner/Verwaltung (wie die Liste der Abwesenheiten).
    Offene Anträge werden neu geprüft; Problempunkte nur in der Fassung, die der Betrachter
    auch am Bildschirm sieht (Mitarbeitende nichts über andere)."""
    row = c.execute(ABSENCE_SQL + " WHERE a.id = ?", (absence_id,)).fetchone()
    if not row or not user.can_view(row["user_id"]):
        raise HTTPException(404, "Antrag nicht gefunden.")
    people = _People(c)
    p = people(row["user_id"])
    after = {}
    if row["status"] == "beantragt":
        res = _recheck(c, row)
        res["problems"] += _substitute_problem(c, row, res.get("substitution"))
        d = _public(row, people, user, checks=res)
        after = res.get("after") or {}
    else:
        d = _public(row, people, user)
    d["groups"] = [g["name"] for g in user_groups(c, row["user_id"])]
    accounts = []
    if row["counts_vacation"] and row["status"] in ("beantragt", "genehmigt"):
        by_year: dict[int, float] = {}
        for day, f in p.days_of(row, exclude_sick=True).items():
            by_year[day.year] = by_year.get(day.year, 0) + f
        for y in sorted(by_year):
            acc = p.account(y)
            if not acc["tracked"]:
                continue
            if row["status"] == "genehmigt":
                rest_after = acc["available"]
            elif y in after:
                rest_after = after[y]["available"]
            else:
                continue
            accounts.append({"year": y, "entitlement": acc["entitlement"],
                             "carried_over": acc["carried_over"], "days": by_year[y],
                             "before": rest_after + by_year[y], "after": rest_after})
    d["accounts"] = accounts
    d["kanzlei"] = get_setting(c, "kanzlei_name") or "Kanzlei"
    return d


@router.get("/absences/{absence_id}/antrag")
def antrag(absence_id: int, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    """Einzelner Antrag für die Druckansicht."""
    with db.conn() as c:
        return _antrag(c, absence_id, user)


@router.get("/absences/{absence_id}/antrag.pdf")
def antrag_pdf(absence_id: int, user: CurrentUser = Depends(current_user),
               db: Database = Depends(get_db)):
    """Antrag als PDF – derselbe Inhalt wie die Druckansicht."""
    with db.conn() as c:
        d = _antrag(c, absence_id, user)
    name = "".join(ch if ch.isalnum() else "_" for ch in d["user_name"]).strip("_")
    return _pdf(absence_request_pdf(d), f"Antrag_{name}_{d['start_date']}.pdf")


@router.get("/vacation/calendar")
def calendar(monat: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
             user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Abwesenheitskalender eines Monats.

    Partner/Verwaltung sehen alle Personen mit Art und offenen Anträgen. Mitarbeitende sehen
    alle Personen, bei anderen aber nur, wer wann nicht da ist: nur Genehmigtes und nur als
    „Urlaub“ oder „abwesend“ (Krankheit, Sonderurlaub usw. neutral). Urlaubsanspruch und
    Resturlaub anderer stehen hier nie (Alexanders Wunsch, 04.12.2026; ersetzt die
    Beschränkung auf Gruppen mit Untergrenze vom 03.12.2026).
    """
    first, last = month_range(monat)
    boss = user.sees_all
    with db.conn() as c:
        users = c.execute("SELECT id, display_name FROM users WHERE active = 1 "
                          "ORDER BY display_name").fetchall()
        ids = [u["id"] for u in users]
        rows = []
        if ids:
            rows = c.execute(
                f"""SELECT a.*, t.label FROM absences a JOIN absence_types t ON t.code = a.type_code
                    WHERE a.user_id IN ({",".join("?" * len(ids))})
                      AND a.status IN ('beantragt','genehmigt')
                      AND a.start_date <= ? AND a.end_date >= ?""",
                (*ids, last.isoformat(), first.isoformat())).fetchall()
        specials = {r["date"]: dict(r) for r in c.execute(
            "SELECT * FROM special_days WHERE date BETWEEN ? AND ?",
            (first.isoformat(), last.isoformat()))}
        people = _People(c)
        out_users = []
        for u in users:
            p = people(u["id"])
            mine = u["id"] == user.id
            cells = {}
            for a in rows:
                if a["user_id"] != u["id"]:
                    continue
                if not (boss or mine) and a["status"] != "genehmigt":
                    continue
                for d in iter_dates(max(first, date.fromisoformat(a["start_date"])),
                                    min(last, date.fromisoformat(a["end_date"]))):
                    if not p.workday_fraction(d):
                        continue
                    prev = cells.get(d.isoformat())
                    if prev and prev["t"] == "krank":
                        continue
                    cells[d.isoformat()] = {
                        "t": a["type_code"] if (boss or mine) else
                        ("urlaub" if a["type_code"] == "urlaub" else "abwesend"),
                        "l": a["label"] if (boss or mine) else public_label(a["type_code"], a["label"]),
                        "s": a["status"], "h": absence_fraction(a, d) < 1,
                    }
            workdays = [d.isoformat() for d in iter_dates(first, last) if p.workday_fraction(d)]
            # Sondertage (nur Anzeige) an Tagen, an denen die Person sonst arbeiten würde
            special_cells = {}
            for ds, sp in specials.items():
                d = date.fromisoformat(ds)
                sched = p.calc.schedule_for(d) if p.calc._employed(d) else None
                if sched is None or not sched[WEEKDAY_COLS[d.weekday()]] or holiday_name(d):
                    continue
                special_cells[ds] = {"l": sp["name"], "h": sp["target_factor"] > 0}
            # Mitarbeitende: Konten ohne Arbeitstage in diesem Monat (z. B. reines
            # Verwaltungskonto) nicht anzeigen – sie sind ohnehin nie „abwesend“.
            if not (boss or mine or workdays or cells):
                continue
            out_users.append({"id": u["id"], "display_name": u["display_name"], "cells": cells,
                              "workdays": workdays, "specials": special_cells})
    days = [{"date": d.isoformat(), "weekday": d.weekday(), "holiday": holiday_name(d),
             "special": (specials.get(d.isoformat()) or {}).get("name"),
             "special_factor": (specials.get(d.isoformat()) or {}).get("target_factor")}
            for d in iter_dates(first, last)]
    return {"month": monat, "days": days, "users": out_users, "full": boss}


# ------------------------------------------------------------- PDF-Fassungen
def _pdf_context(db: Database) -> tuple[str, dict[str, str]]:
    with db.conn() as c:
        kanzlei = get_setting(c, "kanzlei_name") or "Kanzlei"
        labels = {r["code"]: r["label"] for r in c.execute("SELECT code, label FROM absence_types")}
    return kanzlei, labels


def _pdf(data: bytes, filename: str) -> Response:
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/vacation/overview.pdf")
def overview_pdf(jahr: int = Query(..., ge=2000, le=2100),
                 user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    """Jahresübersicht als PDF (gleiche Rechte und Inhalte wie /vacation/overview)."""
    rows = overview(jahr=jahr, user=user, db=db)
    kanzlei, labels = _pdf_context(db)
    return _pdf(vacation_overview_pdf(rows, jahr, kanzlei, labels), f"Urlaubsuebersicht_{jahr}.pdf")


@router.get("/vacation/calendar.pdf")
def calendar_pdf(monat: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
                 user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Abwesenheitskalender als PDF – zeigt genau das, was die Person auch am Bildschirm sieht."""
    cal = calendar(monat=monat, user=user, db=db)
    kanzlei, labels = _pdf_context(db)
    return _pdf(vacation_calendar_pdf(cal, kanzlei, labels), f"Abwesenheitskalender_{monat}.pdf")
