"""Stempeluhr, Zeiteinträge, Korrekturen, Monatsübersicht."""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .. import audit, korrektur, vergessen
from ..calc import Calculator, month_range, month_week_diff, required_break
from ..db import Database, get_setting
from ..deps import CurrentUser, current_user, get_db
from ..holidays import nrw_holidays
from ..merge import merge_adjacent
from ..notify import notify, partner_ids
from ..pdf import month_report_pdf
from ..vacation import Person
from ..timeutil import (day_bounds_utc, from_db, local_today, now_utc, parse_local, to_db,
                        to_local_str)
from ..config import TZ

router = APIRouter(prefix="/api", tags=["Zeiterfassung"])

MAX_ENTRY_HOURS = 24          # Altlast; maßgeblich ist: kein Abschnitt über Mitternacht
FUTURE_TOLERANCE = timedelta(minutes=2)


class ClockIn(BaseModel):
    source: str = Field("web", pattern="^(web|tray)$")
    # Optional: tatsächlicher Arbeitsbeginn heute, z. B. "07:15" (vor dem Rechnerstart)
    start: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class ClockOut(BaseModel):
    # True = Feierabend (Zuschlag fürs Herunterfahren), False = Pause
    feierabend: bool = True
    # Nur bei Feierabend: heute gemachte Pause in Minuten ohne Uhrzeit (Nachfrage, wenn noch
    # keine Pause erfasst ist). Wird zur Pausendauer des Tages addiert. 0 = keine Pause.
    pause: int = Field(0, ge=0, le=600)


def _pc_minutes(c, key: str) -> int:
    try:
        return max(0, int(get_setting(c, key) or "0"))
    except ValueError:
        return 0


class EntryIn(BaseModel):
    start: str                      # Ortszeit, z. B. "2026-11-30T07:30"
    end: str | None = None          # None nur bei laufendem Eintrag
    note: str | None = None
    reason: str | None = Field(None, max_length=500)   # Begründung freiwillig
    user_id: int | None = None      # nur Verwaltung: für andere Person anlegen
    # nur beim Nachtragen: Pause ohne Uhrzeit, wird zur Pausendauer des Tages addiert
    break_minutes: int = Field(0, ge=0, le=600)


class DayBreakIn(BaseModel):
    minutes: int = Field(..., ge=0, le=600)            # 0 = Pausendauer entfernen
    reason: str | None = Field(None, max_length=500)
    user_id: int | None = None                         # nur Verwaltung: andere Person


class ReasonIn(BaseModel):
    reason: str | None = Field(None, max_length=500)   # Begründung freiwillig


def _reason(text: str | None) -> str | None:
    text = (text or "").strip()
    return text or None


def entry_public(row) -> dict:
    missing = row["end_utc"] is not None and row["end_utc"] == row["start_utc"]
    return {
        "id": row["id"], "user_id": row["user_id"],
        "start": to_local_str(from_db(row["start_utc"])),
        "end": None if missing else to_local_str(from_db(row["end_utc"])),
        "running": row["end_utc"] is None,
        "missing_end": missing,
        "source": row["source"], "note": row["note"],
    }


def _audit_view(row) -> dict:
    """Für das Protokoll gut lesbare Fassung eines Eintrags."""
    return {"beginn": to_local_str(from_db(row["start_utc"])),
            "ende": to_local_str(from_db(row["end_utc"])),
            "notiz": row["note"]}


def _check_locked(c: sqlite3.Connection, *dts: datetime | None) -> None:
    for dt in dts:
        if dt is None:
            continue
        month = dt.astimezone(TZ).strftime("%Y-%m")
        if c.execute("SELECT 1 FROM period_locks WHERE month = ?", (month,)).fetchone():
            raise HTTPException(409, f"Der Monat {month} ist abgeschlossen und kann nicht mehr "
                                     "geändert werden.")


def _validate(c: sqlite3.Connection, user_id: int, start: datetime, end: datetime | None,
              exclude_id: int | None) -> None:
    now = now_utc()
    if start > now + FUTURE_TOLERANCE or (end is not None and end > now + FUTURE_TOLERANCE):
        raise HTTPException(400, "Zeiten in der Zukunft können nicht erfasst werden.")
    if end is not None:
        if end <= start:
            raise HTTPException(400, "Das Ende muss nach dem Beginn liegen.")
        # Niemand arbeitet über Mitternacht: Ein Abschnitt endet spätestens um 24:00 Uhr
        # seines Tages (über Mitternacht = zwei Abschnitte).
        _, day_end = day_bounds_utc(start.astimezone(TZ).date())
        if end > day_end:
            raise HTTPException(400, "Ein Abschnitt darf nicht über Mitternacht gehen. Bitte "
                                     "für jeden Tag einen eigenen Abschnitt eintragen.")
    # Keine Überschneidung mit anderen Abschnitten derselben Person.
    # Verglichen wird minutengenau, so wie die Zeiten angezeigt und eingegeben werden:
    # Ein per Stempeluhr beendeter Abschnitt endet z. B. um 17:00:37 (angezeigt 17:00).
    # Beginnt der nächste um 17:00, grenzen beide aneinander – das ist keine Überschneidung.
    # Gleiches gilt, wenn das Ende genau dem Beginn des anderen Abschnitts entspricht.
    far_future = "9999-12-31T00:00:00+00:00"
    s_min = _minute(start)
    e_min = _minute(end) if end is not None else None
    candidates = c.execute(
        """SELECT start_utc, end_utc FROM time_entries
           WHERE user_id = ? AND deleted_at IS NULL AND id != ?
             AND start_utc < ? AND COALESCE(end_utc, ?) > ?
           ORDER BY start_utc""",
        (user_id, exclude_id or -1, to_db(end + timedelta(minutes=1)) if end else far_future,
         far_future, to_db(start)),
    ).fetchall()
    for other in candidates:
        o_start = _minute(from_db(other["start_utc"]))
        o_end = _minute(from_db(other["end_utc"])) if other["end_utc"] else None
        # Halboffene Intervalle [Beginn, Ende): Berühren ist erlaubt
        if (e_min is None or o_start < e_min) and (o_end is None or o_end > s_min):
            s = to_local_str(from_db(other["start_utc"])).replace("T", " ")
            e = to_local_str(from_db(other["end_utc"]))
            e = e.replace("T", " ") if e else "läuft noch"
            raise HTTPException(409, f"Überschneidung mit einem anderen Abschnitt ({s} bis {e}).")


def _minute(dt: datetime) -> datetime:
    """Auf die volle Minute abrunden (Sekunden aus der Stempeluhr spielen keine Rolle)."""
    return dt.replace(second=0, microsecond=0)


# ---------------------------------------------------------------- Stempeluhr
@router.get("/clock/status")
def clock_status(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    with db.conn() as c:
        st = _status(c, user.id)
    st["user"] = {"id": user.id, "display_name": user.display_name}
    return st


def _status(c: sqlite3.Connection, uid: int) -> dict:
    # Ein Abschnitt vom Vortag zählt nicht weiter (Ausstempeln vergessen, siehe vergessen.py).
    return vergessen.status_extras(c, uid, Calculator(c, uid).status())


@router.post("/clock/start")
def clock_start(data: ClockIn = Body(default_factory=ClockIn),
                user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    with db.tx() as c:
        _start(c, user, data.source, data.start)
    with db.conn() as c:
        return _status(c, user.id)


def _start(c: sqlite3.Connection, user: CurrentUser, source: str, start_hm: str | None) -> None:
    now = now_utc()
    # Läuft noch ein Abschnitt vom Vortag (Ausstempeln vergessen), beginnt der neue Tag
    # trotzdem frisch; beim alten Abschnitt fehlt dann nur noch das Ende.
    vergessen.close_open_from_earlier_day(c, user.id, user.id, now)
    if c.execute("SELECT 1 FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
                 "AND deleted_at IS NULL", (user.id,)).fetchone():
        raise HTTPException(409, "Die Zeiterfassung läuft bereits.")
    start = now
    backdated = False
    if start_hm:
        # Beginn heute um die angegebene Uhrzeit – ohne Bezug auf frühere Tage
        start = parse_local(f"{local_today().isoformat()}T{start_hm}")
        if start > now + FUTURE_TOLERANCE:
            raise HTTPException(400, "Der Beginn darf nicht in der Zukunft liegen.")
        start = min(start, now)
        backdated = now - start > FUTURE_TOLERANCE
    else:
        # Annahme: Beim ersten Einstempeln des Tages wird die Zeit fürs Hochfahren des
        # Rechners dazugerechnet (Einstellung, Standard 1 Minute) – nicht nach einer Pause
        # und nicht, wenn der Beginn von Hand eingegeben wurde.
        lo, _ = day_bounds_utc(local_today())
        first_today = not c.execute(
            "SELECT 1 FROM time_entries WHERE user_id = ? AND deleted_at IS NULL "
            "AND COALESCE(end_utc, start_utc) > ?", (user.id, to_db(lo))).fetchone()
        extra = _pc_minutes(c, "rechner_minuten_start")
        if first_today and extra:
            start = max(now - timedelta(minutes=extra), lo)
    # nie in einen vorherigen Abschnitt hinein
    last = c.execute("SELECT MAX(end_utc) FROM time_entries WHERE user_id = ? "
                     "AND deleted_at IS NULL", (user.id,)).fetchone()[0]
    if last and from_db(last) > start and not start_hm:
        start = from_db(last)
    _check_locked(c, start)
    _validate(c, user.id, start, None, None)
    cur = c.execute(
        """INSERT INTO time_entries (user_id, start_utc, end_utc, source, created_at, updated_at)
           VALUES (?, ?, NULL, ?, ?, ?)""",
        (user.id, to_db(start), source, to_db(now), to_db(now)),
    )
    if backdated:
        row = c.execute("SELECT * FROM time_entries WHERE id = ?", (cur.lastrowid,)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=user.id, entity="zeiteintrag",
                  entity_id=cur.lastrowid, action="nachgetragen", new=_audit_view(row),
                  reason="Arbeitsbeginn beim Einstempeln geändert")
    merge_adjacent(c, cur.lastrowid, actor_id=user.id)


@router.post("/clock/stop")
def clock_stop(data: ClockOut = Body(default_factory=ClockOut),
               user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Stopp für "Pause" und "Feierabend". Bei Feierabend wird die Zeit fürs Herunterfahren
    des Rechners dazugerechnet (Einstellung, Standard 1 Minute)."""
    now = now_utc()
    with db.tx() as c:
        row = c.execute("SELECT * FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
                        "AND deleted_at IS NULL", (user.id,)).fetchone()
        if row is None:
            raise HTTPException(409, "Die Zeiterfassung läuft gerade nicht.")
        start = from_db(row["start_utc"])
        start_day = start.astimezone(TZ).date()
        if start_day < now.astimezone(TZ).date():
            raise HTTPException(409, f"Die Zeiterfassung läuft noch vom "
                                     f"{start_day.strftime('%d.%m.%Y')} (Ausstempeln vergessen). "
                                     "Bitte die Zeiterfassung im Browser öffnen und das Ende "
                                     "für diesen Tag nachtragen.")
        # mindestens eine Sekunde: Ende = Beginn bedeutet „Ende fehlt“ (siehe vergessen.py)
        end = max(now, start + timedelta(seconds=1))
        if data.feierabend:
            end += timedelta(minutes=_pc_minutes(c, "rechner_minuten_ende"))
        end = min(end, day_bounds_utc(start_day)[1])      # nie über Mitternacht
        c.execute("UPDATE time_entries SET end_utc = ?, updated_at = ? WHERE id = ?",
                  (to_db(end), to_db(now), row["id"]))
        merge_adjacent(c, row["id"], actor_id=user.id)
        if data.feierabend and data.pause:
            d = Calculator(c, user.id, now=end).days(start_day, start_day)[0]
            if data.pause >= d.worked:
                raise HTTPException(400, "Die Pause ist länger als die heutige Arbeitszeit.")
            old_min = _get_day_break(c, user.id, start_day)
            _set_day_break(c, actor=user.id, uid=user.id, day=start_day,
                           minutes=old_min + data.pause, old_min=old_min,
                           reason="Pause beim Feierabend angegeben")
    with db.conn() as c:
        return _status(c, user.id)


class Forgotten(BaseModel):
    entry_id: int
    ende: str = Field(..., pattern=r"^([01]\d|2[0-3]):[0-5]\d$")     # am Tag des Abschnitts
    pause: int = Field(0, ge=0, le=600)                                 # Minuten ohne Uhrzeit
    beginn_heute: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    begruendung: str | None = Field(None, max_length=500)
    source: str = Field("web", pattern="^(web|tray)$")


@router.post("/clock/vergessen")
def clock_forgotten(data: Forgotten, user: CurrentUser = Depends(current_user),
                    db: Database = Depends(get_db)):
    """Ausstempeln vergessen: Ende (und ggf. Pause) für den früheren Tag nachtragen und – falls
    heute noch nicht eingestempelt ist – auf Wunsch gleich für heute einstempeln.

    Annahme: Das gilt nicht als Korrektur alter Zeiten, sondern ergänzt einen fehlenden Wert.
    Es ist daher auch außerhalb der Korrekturfrist möglich (sonst könnte die Person nicht
    weiterstempeln); die Partner bekommen dann einen Hinweis. Protokolliert wird immer."""
    now = now_utc()
    with db.tx() as c:
        row = vergessen.forgotten_entry(c, user.id, now)
        if row is None or row["id"] != data.entry_id:
            raise HTTPException(409, "Es gibt keinen vergessenen Abschnitt (mehr). Bitte die "
                                     "Seite neu laden.")
        start = from_db(row["start_utc"])
        day = start.astimezone(TZ).date()
        end = parse_local(f"{day.isoformat()}T{data.ende}")
        if _minute(end) <= _minute(start):
            raise HTTPException(400, f"Das Ende muss nach dem Beginn "
                                     f"({to_local_str(start)[11:]} Uhr) liegen.")
        if data.pause and data.pause >= minutes_between_local(start, end):
            raise HTTPException(400, "Die Pause ist länger als der ganze Zeitraum.")
        _check_locked(c, start, end)
        _validate(c, user.id, start, end, row["id"])
        outside = vergessen.suggestion(c, user.id, row, now)["ausserhalb_frist"] \
            and not (user.is_partner or user.is_admin)
        c.execute("UPDATE time_entries SET end_utc = ?, updated_at = ? WHERE id = ?",
                  (to_db(end), to_db(now), row["id"]))
        new = c.execute("SELECT * FROM time_entries WHERE id = ?", (row["id"],)).fetchone()
        reason = "Ausstempeln vergessen – Ende nachgetragen"
        if _reason(data.begruendung):
            reason += f": {_reason(data.begruendung)}"
        audit.log(c, actor_id=user.id, target_user_id=user.id, entity="zeiteintrag",
                  entity_id=row["id"], action="geaendert", old=_audit_view(row),
                  new=_audit_view(new), reason=reason)
        if data.pause:
            old_min = _get_day_break(c, user.id, day)
            _set_day_break(c, actor=user.id, uid=user.id, day=day, minutes=old_min + data.pause,
                           old_min=old_min, reason=reason)
        merge_adjacent(c, row["id"], actor_id=user.id)
        if outside:
            notify(c, partner_ids(c, exclude=user.id), kind="vergessen",
                   title=f"{user.display_name}: Ende für den {day.strftime('%d.%m.%Y')} "
                         "nachgetragen",
                   body=f"Ausstempeln vergessen, Ende {data.ende} Uhr außerhalb der "
                        "Korrekturfrist nachgetragen. Details im Änderungsprotokoll.",
                   link="#/protokoll")
        running = c.execute("SELECT 1 FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
                            "AND deleted_at IS NULL", (user.id,)).fetchone()
        if data.beginn_heute and not running:
            _start(c, user, data.source, data.beginn_heute)
    with db.conn() as c:
        return _status(c, user.id)


def minutes_between_local(start: datetime, end: datetime) -> int:
    return int((_minute(end) - _minute(start)).total_seconds() // 60)


# ------------------------------------------------------- Einträge/Korrekturen
@router.get("/entries")
def list_entries(von: date = Query(...), bis: date = Query(...), user_id: int | None = None,
                 user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    uid = user_id or user.id
    if not user.can_view(uid):
        raise HTTPException(403, "Keine Berechtigung.")
    lo, _ = day_bounds_utc(von)
    _, hi = day_bounds_utc(bis)
    with db.conn() as c:
        rows = c.execute(
            """SELECT * FROM time_entries WHERE user_id = ? AND deleted_at IS NULL
               AND start_utc < ? AND (end_utc IS NULL OR end_utc > ?) ORDER BY start_utc""",
            (uid, to_db(hi), to_db(lo)),
        ).fetchall()
    return [entry_public(r) for r in rows]


@router.get("/entries/vorschlag")
def entry_suggestion(datum: date = Query(...), user_id: int | None = None,
                     user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Vorbelegung für das Nachtragen: üblicher Arbeitsbeginn der Kanzlei und
    Ende = Beginn + Sollzeit des Tages + Mindestpause. Bei festen Arbeitszeiten der Person
    an diesem Wochentag werden diese vorgeschlagen."""
    uid = user_id or user.id
    if not user.can_view(uid):
        raise HTTPException(403, "Keine Berechtigung.")
    with db.conn() as c:
        begin = get_setting(c, "standard_arbeitsbeginn") or "08:00"
        try:
            target = Calculator(c, uid).days(datum, datum)[0].target
        except ValueError:
            raise HTTPException(404, "Unbekannte Person.")
        fixed = Person(c, uid).fixed_time(datum)
    if fixed and target:
        return {"start": f"{datum.isoformat()}T{fixed['von']}",
                "end": f"{datum.isoformat()}T{fixed['bis']}",
                "target": target, "pause": fixed.get("pause", 0), "feste_zeiten": True}
    start = datetime.combine(datum, time.fromisoformat(begin))
    end = start + timedelta(minutes=target + required_break(target)) if target else None
    return {"start": start.isoformat(timespec="minutes"),
            "end": end.isoformat(timespec="minutes") if end else None,
            "target": target, "pause": required_break(target) if target else 0}


@router.post("/entries")
def create_entry(data: EntryIn, user: CurrentUser = Depends(current_user),
                 db: Database = Depends(get_db)):
    uid = data.user_id or user.id
    if not user.can_edit_times_of(uid):
        raise HTTPException(403, "Sie können nur Ihre eigenen Zeiten korrigieren.")
    start = parse_local(data.start)
    end = parse_local(data.end) if data.end else None
    now = now_utc()
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        if end is None:
            # Nur Beginn angegeben (z. B. Arbeit vor dem Rechnerstart):
            # Läuft die Erfassung schon, wird die Lücke bis zu deren Beginn gefüllt,
            # sonst startet die Erfassung ab dem angegebenen Beginn.
            running = c.execute("SELECT start_utc FROM time_entries WHERE user_id = ? AND "
                                "end_utc IS NULL AND deleted_at IS NULL", (uid,)).fetchone()
            if running is not None:
                if start >= from_db(running["start_utc"]):
                    raise HTTPException(409, "Die Zeiterfassung läuft bereits seit "
                                        f"{to_local_str(from_db(running['start_utc']))[11:]} Uhr.")
                end = from_db(running["start_utc"])
            elif start.astimezone(TZ).date() < now.astimezone(TZ).date():
                raise HTTPException(400, "Für zurückliegende Tage bitte auch das Ende angeben.")
        _check_locked(c, start, end)
        korrektur.check(c, user, start, end)
        _validate(c, uid, start, end, None)
        # Pause: wird ohne Uhrzeit als Pausendauer des Tages gespeichert (zur schon
        # eingetragenen Dauer addiert) und von der Arbeitszeit abgezogen.
        if data.break_minutes and end is not None:
            if data.break_minutes >= int((end - start).total_seconds() // 60):
                raise HTTPException(400, "Die Pause ist länger als der ganze Zeitraum.")
        cur = c.execute(
            """INSERT INTO time_entries (user_id, start_utc, end_utc, source, note, created_at,
                                         updated_at) VALUES (?, ?, ?, 'manuell', ?, ?, ?)""",
            (uid, to_db(start), to_db(end) if end else None, data.note, to_db(now), to_db(now)),
        )
        row = c.execute("SELECT * FROM time_entries WHERE id = ?", (cur.lastrowid,)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=uid, entity="zeiteintrag",
                  entity_id=row["id"], action="nachgetragen", new=_audit_view(row),
                  reason=_reason(data.reason))
        if data.break_minutes:
            day = start.astimezone(TZ).date()
            old_min = _get_day_break(c, uid, day)
            _set_day_break(c, actor=user.id, uid=uid, day=day,
                           minutes=old_min + data.break_minutes, old_min=old_min,
                           reason=_reason(data.reason))
        row = merge_adjacent(c, row["id"], actor_id=user.id)
    return entry_public(row)


def _get_day_break(c: sqlite3.Connection, uid: int, day: date) -> int:
    r = c.execute("SELECT minutes FROM day_breaks WHERE user_id = ? AND date = ?",
                  (uid, day.isoformat())).fetchone()
    return r["minutes"] if r else 0


def _set_day_break(c: sqlite3.Connection, *, actor: int, uid: int, day: date, minutes: int,
                   old_min: int, reason: str | None) -> None:
    if minutes > 600:
        raise HTTPException(400, "Die Pause eines Tages darf höchstens 10 Stunden betragen.")
    if minutes == old_min:
        return
    now = to_db(now_utc())
    if minutes:
        c.execute("""INSERT INTO day_breaks (user_id, date, minutes, updated_at, updated_by)
                     VALUES (?, ?, ?, ?, ?)
                     ON CONFLICT (user_id, date) DO UPDATE SET minutes = excluded.minutes,
                         updated_at = excluded.updated_at, updated_by = excluded.updated_by""",
                  (uid, day.isoformat(), minutes, now, actor))
    else:
        c.execute("DELETE FROM day_breaks WHERE user_id = ? AND date = ?", (uid, day.isoformat()))
    action = "nachgetragen" if not old_min else "geloescht" if not minutes else "geaendert"
    audit.log(c, actor_id=actor, target_user_id=uid, entity="pause", entity_id=None,
              action=action,
              old={"datum": day.isoformat(), "pause_min": old_min} if old_min else None,
              new={"datum": day.isoformat(), "pause_min": minutes} if minutes else None,
              reason=reason)


@router.get("/days/{datum}/pausen")
def recorded_breaks(datum: date, user_id: int | None = None, ohne: int | None = None,
                    von: str | None = Query(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$"),
                    bis: str | None = Query(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$"),
                    user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Schon erfasste Pausen eines Tages, damit vor dem Eintragen einer Pausendauer nachgefragt
    werden kann (sonst zählt dieselbe Pause doppelt).

    Mit von/bis wird der gerade eingegebene Abschnitt mitgerechnet: Durch ihn kann eine Lücke
    entstehen, die ebenfalls als Pause zählt. ohne = Nummer des Abschnitts, der dabei ersetzt
    wird. Gespeichert wird hier nichts."""
    uid = user_id or user.id
    if not user.can_view(uid):
        raise HTTPException(403, "Keine Berechtigung.")
    with db.conn() as c:
        try:
            day = Calculator(c, uid).days(datum, datum)[0]
        except ValueError:
            raise HTTPException(404, "Unbekannte Person.")
        duration = _get_day_break(c, uid, datum)
    # Ortszeit als "HH:MM"; ein laufender Abschnitt ist nach hinten offen
    spans = [(e["start"][11:16], "24:00" if e["running"] else e["end"][11:16])
             for e in day.entries if not e["missing_end"] and e["id"] != ohne]
    if von:
        spans.append((von, bis or "24:00"))
    pauses, last = [], None
    for s, e in sorted(spans):
        if last is not None and s > last:
            pauses.append({"von": last, "bis": s, "minuten": _hm_minutes(s) - _hm_minutes(last)})
        last = e if last is None else max(last, e)
    return {"date": datum.isoformat(), "pauses": pauses, "break_duration": duration}


def _hm_minutes(hm: str) -> int:
    return int(hm[:2]) * 60 + int(hm[3:5])


@router.put("/days/{datum}/pause")
def set_day_break(datum: date, data: DayBreakIn, user: CurrentUser = Depends(current_user),
                  db: Database = Depends(get_db)):
    """Pausendauer eines Tages ohne Uhrzeit setzen (0 = entfernen)."""
    uid = data.user_id or user.id
    if not user.can_edit_times_of(uid):
        raise HTTPException(403, "Sie können nur Ihre eigenen Zeiten korrigieren.")
    if datum > local_today():
        raise HTTPException(400, "Für künftige Tage kann keine Pause eingetragen werden.")
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        if c.execute("SELECT 1 FROM period_locks WHERE month = ?",
                     (datum.strftime("%Y-%m"),)).fetchone():
            raise HTTPException(409, f"Der Monat {datum.strftime('%Y-%m')} ist abgeschlossen und "
                                     "kann nicht mehr geändert werden.")
        korrektur.check(c, user, datum)
        _set_day_break(c, actor=user.id, uid=uid, day=datum, minutes=data.minutes,
                       old_min=_get_day_break(c, uid, datum), reason=_reason(data.reason))
    return {"date": datum.isoformat(), "minutes": data.minutes}


@router.put("/entries/{entry_id}")
def update_entry(entry_id: int, data: EntryIn, user: CurrentUser = Depends(current_user),
                 db: Database = Depends(get_db)):
    now = now_utc()
    with db.tx() as c:
        old = c.execute("SELECT * FROM time_entries WHERE id = ? AND deleted_at IS NULL",
                        (entry_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Eintrag nicht gefunden.")
        if not user.can_edit_times_of(old["user_id"]):
            raise HTTPException(403, "Sie können nur Ihre eigenen Zeiten korrigieren.")
        start = parse_local(data.start)
        end = parse_local(data.end) if data.end else None
        if end is None and old["end_utc"] is not None:
            raise HTTPException(400, "Bitte ein Ende angeben.")
        _check_locked(c, from_db(old["start_utc"]), from_db(old["end_utc"]), start, end)
        korrektur.check(c, user, from_db(old["start_utc"]), start, end)
        _validate(c, old["user_id"], start, end, entry_id)
        c.execute("UPDATE time_entries SET start_utc = ?, end_utc = ?, note = ?, updated_at = ? "
                  "WHERE id = ?",
                  (to_db(start), to_db(end) if end else None, data.note, to_db(now), entry_id))
        new = c.execute("SELECT * FROM time_entries WHERE id = ?", (entry_id,)).fetchone()
        if _audit_view(old) != _audit_view(new):
            audit.log(c, actor_id=user.id, target_user_id=old["user_id"], entity="zeiteintrag",
                      entity_id=entry_id, action="geaendert", old=_audit_view(old),
                      new=_audit_view(new), reason=_reason(data.reason))
        new = merge_adjacent(c, entry_id, actor_id=user.id)
    return entry_public(new)


@router.delete("/entries/{entry_id}")
def delete_entry(entry_id: int, data: ReasonIn = Body(default_factory=ReasonIn),
                 user: CurrentUser = Depends(current_user),
                 db: Database = Depends(get_db)):
    now = now_utc()
    with db.tx() as c:
        old = c.execute("SELECT * FROM time_entries WHERE id = ? AND deleted_at IS NULL",
                        (entry_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Eintrag nicht gefunden.")
        if not user.can_edit_times_of(old["user_id"]):
            raise HTTPException(403, "Sie können nur Ihre eigenen Zeiten korrigieren.")
        _check_locked(c, from_db(old["start_utc"]), from_db(old["end_utc"]))
        korrektur.check(c, user, from_db(old["start_utc"]))
        c.execute("UPDATE time_entries SET deleted_at = ?, updated_at = ? WHERE id = ?",
                  (to_db(now), to_db(now), entry_id))
        audit.log(c, actor_id=user.id, target_user_id=old["user_id"], entity="zeiteintrag",
                  entity_id=entry_id, action="geloescht", old=_audit_view(old),
                  reason=_reason(data.reason))
    return {"ok": True}


# ------------------------------------------------------------ Auswertungen
@router.get("/report/month")
def month_report(monat: str = Query(..., pattern=r"^\d{4}-\d{2}$"), user_id: int | None = None,
                 user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    uid = user_id or user.id
    if not user.can_view(uid):
        raise HTTPException(403, "Keine Berechtigung.")
    first, last = month_range(monat)
    today = local_today()
    with db.conn() as c:
        try:
            calc = Calculator(c, uid)
        except ValueError:
            raise HTTPException(404, "Unbekannte Person.")
        days = calc.days_with_diffs(first, last, today)
        weeks = calc.weeks(first, last, today, with_balance=True)
        # Zukünftige Tage zählen noch nicht zur Monatsdifferenz
        past = [d for d in days if d.date <= today]
        # Überstundenkonto: Stand Ende der letzten abgeschlossenen Woche (So) im Monat
        cut = min(last, today - timedelta(days=1))
        cut -= timedelta(days=(cut.weekday() + 1) % 7)
        balance_end = calc.balance(cut) if cut >= first - timedelta(days=6) else None
        locked = bool(c.execute("SELECT 1 FROM period_locks WHERE month = ?", (monat,)).fetchone())
        u = calc.user
    return {
        "month": monat,
        "user": {"id": u["id"], "display_name": u["display_name"]},
        "locked": locked,
        "days": [d.to_dict() for d in days],
        "weeks": weeks,
        "totals": {
            # Soll/Ist über den ganzen Beschäftigungszeitraum (auch vor Start des
            # Überstundenkontos); "diff" bleibt der Beitrag zum Überstundenkonto.
            # Urlaub/Krankheit u. Ä. und Überstundenabbau mindern das Soll, sie zählen nicht als Arbeitszeit
            "target": sum(d.due for d in past if d.employed),
            "worked": sum(d.net for d in past if d.employed),
            "credited": sum(d.credited for d in past if d.employed),
            "diff": month_week_diff(weeks, first, last),
            "target_full_month": sum(d.due for d in days if d.employed),
            "credited_full_month": sum(d.credited for d in days if d.employed),
            "reduced_full_month": sum(d.reduced for d in days if d.employed),
        },
        "balance": balance_end,
    }


@router.get("/report/month.pdf")
def month_report_download(monat: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
                          user_id: int | None = None,
                          user: CurrentUser = Depends(current_user),
                          db: Database = Depends(get_db)):
    """Monatsnachweis als einseitiges PDF zum Herunterladen."""
    rep = month_report(monat=monat, user_id=user_id, user=user, db=db)
    with db.conn() as c:
        kanzlei = get_setting(c, "kanzlei_name") or "Kanzlei"
    name = re.sub(r"[^A-Za-z0-9]+", "_", rep["user"]["display_name"]
                  .translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae",
                                            "Ö": "Oe", "Ü": "Ue", "ß": "ss"}))).strip("_")
    return Response(month_report_pdf(rep, kanzlei), media_type="application/pdf",
                    headers={"Content-Disposition":
                             f'attachment; filename="Arbeitszeit_{monat}_{name}.pdf"'})


@router.get("/holidays")
def holidays(jahr: int = Query(..., ge=2000, le=2100), user: CurrentUser = Depends(current_user),
             db: Database = Depends(get_db)):
    with db.conn() as c:
        specials = c.execute("SELECT * FROM special_days WHERE date LIKE ? ORDER BY date",
                             (f"{jahr}-%",)).fetchall()
    return {
        "holidays": [{"date": d.isoformat(), "name": n} for d, n in nrw_holidays(jahr).items()],
        "special_days": [dict(r) for r in specials],
    }
