"""Korrekturanträge.

Mitarbeitende korrigieren eigene Zeiten nur innerhalb des Korrekturzeitraums
(siehe korrektur.py, Standard 3 Werktage). Für ältere Tage stellen sie einen
Korrekturantrag: nachtragen, ändern, löschen oder Pausendauer setzen. Ein Partner
genehmigt oder lehnt ab (Ablehnung mit Begründung). Erst mit der Genehmigung wird die
Änderung übernommen und – wie jede Korrektur – protokolliert.

Sichtbar sind Anträge nur für die antragstellende Person und die Partner.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from .. import audit, korrektur
from ..config import TZ
from ..db import Database
from ..deps import CurrentUser, current_user, get_db
from ..merge import merge_adjacent
from ..notify import notify, partner_ids, resolve
from ..timeutil import day_bounds_utc, from_db, now_utc, parse_local, to_db, to_local_str
from .times import (_audit_view, _check_locked, _get_day_break, _set_day_break, _validate,
                    MAX_ENTRY_HOURS)

router = APIRouter(prefix="/api", tags=["Korrekturanträge"])

KIND_LABELS = {"nachtragen": "Zeit nachtragen", "aendern": "Zeit ändern",
               "loeschen": "Abschnitt löschen", "pause": "Pause (ohne Uhrzeit)"}


class CorrectionIn(BaseModel):
    kind: str = Field(..., pattern="^(nachtragen|aendern|loeschen|pause)$")
    entry_id: int | None = None          # aendern/loeschen
    datum: date | None = None            # pause
    start: str | None = None             # Ortszeit "2026-11-20T08:00" (nachtragen/aendern)
    end: str | None = None
    minutes: int = Field(0, ge=0, le=600)
    note: str | None = Field(None, max_length=500)
    reason: str = Field(..., max_length=500)


class DecisionIn(BaseModel):
    approve: bool
    note: str | None = Field(None, max_length=1000)


def _local_date(dt: datetime | None) -> date | None:
    return dt.astimezone(TZ).date() if dt else None


def _fmt_time(s: str | None) -> str | None:
    return to_local_str(from_db(s)) if s else None


def _summary(row) -> str:
    """Kurzbeschreibung für Benachrichtigungen."""
    d = date.fromisoformat(row["date"]).strftime("%d.%m.%Y")
    if row["kind"] == "pause":
        return f"Pause am {d}: {row['minutes']} Min."
    if row["kind"] == "loeschen":
        return f"Abschnitt am {d} löschen"
    s, e = _fmt_time(row["start_utc"]), _fmt_time(row["end_utc"])
    verb = "nachtragen" if row["kind"] == "nachtragen" else "ändern auf"
    return f"{d}: {verb} {s[11:]}–{e[11:]}"


def _public(row, names: dict[int, str], viewer: CurrentUser) -> dict:
    return {
        "id": row["id"], "user_id": row["user_id"], "user_name": names.get(row["user_id"]),
        "kind": row["kind"], "kind_label": KIND_LABELS[row["kind"]],
        "entry_id": row["entry_id"], "date": row["date"],
        "start": _fmt_time(row["start_utc"]), "end": _fmt_time(row["end_utc"]),
        "minutes": row["minutes"], "note": row["note"],
        "old": json.loads(row["old_json"]) if row["old_json"] else None,
        "reason": row["reason"], "status": row["status"], "created_at": _fmt_time(row["created_at"]),
        "decided_at": _fmt_time(row["decided_at"]),
        "decided_by_name": names.get(row["decided_by"]) if row["decided_by"] else None,
        "decision_note": row["decision_note"],
        "can_decide": viewer.is_partner and row["user_id"] != viewer.id
                      and row["status"] == "beantragt",
        "can_withdraw": row["user_id"] == viewer.id and row["status"] == "beantragt",
    }


def _names(c: sqlite3.Connection) -> dict[int, str]:
    return {r["id"]: r["display_name"] for r in c.execute("SELECT id, display_name FROM users")}


def _audit_row(row) -> dict:
    d = {"art": KIND_LABELS[row["kind"]], "datum": row["date"]}
    if row["start_utc"]:
        d["beginn"] = _fmt_time(row["start_utc"])
    if row["end_utc"]:
        d["ende"] = _fmt_time(row["end_utc"])
    if row["kind"] == "pause" or row["minutes"]:
        d["pause_min"] = row["minutes"]
    if row["status"] != "beantragt":
        d["status"] = row["status"]
    return d


def _entry(c: sqlite3.Connection, entry_id: int | None, uid: int):
    row = c.execute("SELECT * FROM time_entries WHERE id = ? AND deleted_at IS NULL",
                    (entry_id or -1,)).fetchone()
    if row is None or row["user_id"] != uid:
        raise HTTPException(404, "Der Abschnitt wurde nicht gefunden (evtl. inzwischen geändert "
                                 "oder gelöscht).")
    return row


def _times(start_s: str | None, end_s: str | None) -> tuple[datetime, datetime]:
    if not start_s or not end_s:
        raise HTTPException(400, "Bitte Beginn und Ende angeben.")
    start, end = parse_local(start_s), parse_local(end_s)
    if end <= start:
        raise HTTPException(400, "Das Ende muss nach dem Beginn liegen.")
    if end - start > timedelta(hours=MAX_ENTRY_HOURS) or \
            end > day_bounds_utc(start.astimezone(TZ).date())[1]:
        raise HTTPException(400, "Ein Abschnitt darf nicht über Mitternacht gehen. Bitte für "
                                 "jeden Tag einen eigenen Abschnitt eintragen.")
    return start, end


def _check(c: sqlite3.Connection, req) -> None:
    """Prüft, ob die beantragte Änderung (noch) durchführbar ist."""
    uid = req["user_id"]
    start = from_db(req["start_utc"])
    end = from_db(req["end_utc"])
    if req["kind"] == "nachtragen":
        _check_locked(c, start, end)
        _validate(c, uid, start, end, None)
        if req["minutes"] and req["minutes"] >= int((end - start).total_seconds() // 60):
            raise HTTPException(400, "Die Pause ist länger als der ganze Zeitraum.")
    elif req["kind"] == "aendern":
        e = _entry(c, req["entry_id"], uid)
        if e["end_utc"] is None:
            raise HTTPException(400, "Ein laufender Abschnitt kann direkt korrigiert werden.")
        _check_locked(c, from_db(e["start_utc"]), from_db(e["end_utc"]), start, end)
        _validate(c, uid, start, end, e["id"])
    elif req["kind"] == "loeschen":
        e = _entry(c, req["entry_id"], uid)
        _check_locked(c, from_db(e["start_utc"]), from_db(e["end_utc"]))
    else:
        d = date.fromisoformat(req["date"])
        if c.execute("SELECT 1 FROM period_locks WHERE month = ?",
                     (d.strftime("%Y-%m"),)).fetchone():
            raise HTTPException(409, f"Der Monat {d.strftime('%Y-%m')} ist abgeschlossen und "
                                     "kann nicht mehr geändert werden.")


def _apply(c: sqlite3.Connection, req, actor: CurrentUser) -> None:
    """Genehmigte Änderung übernehmen und protokollieren."""
    _check(c, req)
    uid = req["user_id"]
    reason = f"Korrekturantrag genehmigt: {req['reason']}"
    now = to_db(now_utc())
    if req["kind"] == "nachtragen":
        cur = c.execute(
            """INSERT INTO time_entries (user_id, start_utc, end_utc, source, note, created_at,
                                         updated_at) VALUES (?, ?, ?, 'manuell', ?, ?, ?)""",
            (uid, req["start_utc"], req["end_utc"], req["note"], now, now))
        row = c.execute("SELECT * FROM time_entries WHERE id = ?", (cur.lastrowid,)).fetchone()
        audit.log(c, actor_id=actor.id, target_user_id=uid, entity="zeiteintrag",
                  entity_id=row["id"], action="nachgetragen", new=_audit_view(row), reason=reason)
        if req["minutes"]:
            day = date.fromisoformat(req["date"])
            old_min = _get_day_break(c, uid, day)
            _set_day_break(c, actor=actor.id, uid=uid, day=day, minutes=old_min + req["minutes"],
                           old_min=old_min, reason=reason)
        merge_adjacent(c, row["id"], actor_id=actor.id)
    elif req["kind"] == "aendern":
        old = _entry(c, req["entry_id"], uid)
        c.execute("UPDATE time_entries SET start_utc = ?, end_utc = ?, note = ?, updated_at = ? "
                  "WHERE id = ?", (req["start_utc"], req["end_utc"], req["note"], now, old["id"]))
        new = c.execute("SELECT * FROM time_entries WHERE id = ?", (old["id"],)).fetchone()
        audit.log(c, actor_id=actor.id, target_user_id=uid, entity="zeiteintrag",
                  entity_id=old["id"], action="geaendert", old=_audit_view(old),
                  new=_audit_view(new), reason=reason)
        merge_adjacent(c, old["id"], actor_id=actor.id)
    elif req["kind"] == "loeschen":
        old = _entry(c, req["entry_id"], uid)
        c.execute("UPDATE time_entries SET deleted_at = ?, updated_at = ? WHERE id = ?",
                  (now, now, old["id"]))
        audit.log(c, actor_id=actor.id, target_user_id=uid, entity="zeiteintrag",
                  entity_id=old["id"], action="geloescht", old=_audit_view(old), reason=reason)
    else:
        day = date.fromisoformat(req["date"])
        _set_day_break(c, actor=actor.id, uid=uid, day=day, minutes=req["minutes"],
                       old_min=_get_day_break(c, uid, day), reason=reason)


def _get(c: sqlite3.Connection, req_id: int):
    row = c.execute("SELECT * FROM correction_requests WHERE id = ?", (req_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Antrag nicht gefunden.")
    return row


@router.post("/korrekturantraege")
def create(data: CorrectionIn, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    reason = data.reason.strip()
    if len(reason) < 3:
        raise HTTPException(400, "Bitte kurz begründen, warum die Zeit korrigiert werden muss.")
    note = (data.note or "").strip() or None
    with db.tx() as c:
        first = korrektur.earliest_for(c, user)
        if first is None:
            raise HTTPException(400, "Sie können Ihre Zeiten direkt korrigieren.")
        start = end = None
        old = None
        if data.kind in ("nachtragen", "aendern"):
            start, end = _times(data.start, data.end)
            if end > now_utc():
                raise HTTPException(400, "Zeiten in der Zukunft können nicht erfasst werden.")
        if data.kind in ("aendern", "loeschen"):
            e = _entry(c, data.entry_id, user.id)
            old = _audit_view(e)
            days = [_local_date(from_db(e["start_utc"])), _local_date(start)]
            day = days[0]
            if data.kind == "loeschen":
                note = e["note"]
        elif data.kind == "nachtragen":
            day = _local_date(start)
            days = [day]
        else:
            if data.datum is None:
                raise HTTPException(400, "Bitte den Tag angeben.")
            day = data.datum
            days = [day]
            old = {"pause_min": _get_day_break(c, user.id, day)}
        if all(d is None or d >= first for d in days):
            raise HTTPException(400, "Dieser Tag liegt im Korrekturzeitraum – bitte die Zeit "
                                     "direkt korrigieren.")
        now = to_db(now_utc())
        cur = c.execute(
            """INSERT INTO correction_requests (user_id, kind, entry_id, date, start_utc, end_utc,
                   minutes, note, old_json, reason, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (user.id, data.kind, data.entry_id if data.kind in ("aendern", "loeschen") else None,
             day.isoformat(), to_db(start) if start else None, to_db(end) if end else None,
             data.minutes if data.kind in ("pause", "nachtragen") else None, note,
             json.dumps(old, ensure_ascii=False) if old is not None else None, reason, now))
        req = _get(c, cur.lastrowid)
        _check(c, req)                 # sofortige Rückmeldung bei Überschneidung o. Ä.
        audit.log(c, actor_id=user.id, target_user_id=user.id, entity="korrekturantrag",
                  entity_id=req["id"], action="beantragt", new=_audit_row(req), reason=reason)
        notify(c, partner_ids(c, exclude=user.id), kind="korrektur_neu", ref=f"correction:{req['id']}",
               title=f"Korrekturantrag: {user.display_name} – {_summary(req)}",
               body=reason, link="#/korrekturen")
        return _public(req, _names(c), user)


@router.get("/korrekturantraege")
def list_requests(status: str | None = Query(None, pattern="^(beantragt|genehmigt|abgelehnt|zurueckgezogen)$"),
                  user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Partner: alle Anträge; alle anderen: nur die eigenen."""
    where, params = [], []
    if not user.is_partner:
        where.append("user_id = ?")
        params.append(user.id)
    if status:
        where.append("status = ?")
        params.append(status)
    sql = "SELECT * FROM correction_requests" + (" WHERE " + " AND ".join(where) if where else "")
    sql += " ORDER BY status != 'beantragt', created_at DESC LIMIT 300"
    with db.conn() as c:
        names = _names(c)
        return [_public(r, names, user) for r in c.execute(sql, params).fetchall()]


@router.post("/korrekturantraege/{req_id}/entscheidung")
def decide(req_id: int, data: DecisionIn, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    if not user.is_partner:
        raise HTTPException(403, "Nur Partner entscheiden über Korrekturanträge.")
    note = (data.note or "").strip() or None
    if not data.approve and (not note or len(note) < 3):
        raise HTTPException(400, "Bitte bei einer Ablehnung kurz begründen.")
    with db.tx() as c:
        req = _get(c, req_id)
        if req["user_id"] == user.id:
            raise HTTPException(403, "Über eigene Anträge entscheidet ein anderer Partner.")
        if req["status"] != "beantragt":
            raise HTTPException(409, "Über diesen Antrag wurde bereits entschieden.")
        if data.approve:
            _apply(c, req, user)
        status = "genehmigt" if data.approve else "abgelehnt"
        c.execute("""UPDATE correction_requests SET status = ?, decided_at = ?, decided_by = ?,
                         decision_note = ? WHERE id = ?""",
                  (status, to_db(now_utc()), user.id, note, req_id))
        new = _get(c, req_id)
        audit.log(c, actor_id=user.id, target_user_id=req["user_id"], entity="korrekturantrag",
                  entity_id=req_id, action=status, old=_audit_row(req), new=_audit_row(new),
                  reason=note)
        resolve(c, f"correction:{req_id}")
        notify(c, [req["user_id"]], kind=f"korrektur_{status}",
               title=f"Korrekturantrag {status} von {user.display_name}: {_summary(req)}",
               body=note, link="#/korrekturen")
        return _public(new, _names(c), user)


@router.post("/korrekturantraege/{req_id}/zurueckziehen")
def withdraw(req_id: int, user: CurrentUser = Depends(current_user),
             db: Database = Depends(get_db)):
    with db.tx() as c:
        req = _get(c, req_id)
        if req["user_id"] != user.id:
            raise HTTPException(403, "Nur eigene Anträge können zurückgezogen werden.")
        if req["status"] != "beantragt":
            raise HTTPException(409, "Über diesen Antrag wurde bereits entschieden.")
        c.execute("UPDATE correction_requests SET status = 'zurueckgezogen', decided_at = ? "
                  "WHERE id = ?", (to_db(now_utc()), req_id))
        new = _get(c, req_id)
        audit.log(c, actor_id=user.id, target_user_id=user.id, entity="korrekturantrag",
                  entity_id=req_id, action="zurueckgezogen", old=_audit_row(req),
                  new=_audit_row(new))
        resolve(c, f"correction:{req_id}")
        return _public(new, _names(c), user)
