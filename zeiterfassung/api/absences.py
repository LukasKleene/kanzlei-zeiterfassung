"""Urlaub und Abwesenheiten: Antrag, Prüfung, Entscheidung, Urlaubskonto, Übersichten."""

from __future__ import annotations

import json
import sqlite3
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field

from .. import audit, urlaub_start
from ..calc import WEEKDAY_COLS, month_range
from ..checks import (FOR_PARTNERS, can_cover, early_end, fmt_day_gaps, problems_for, public_label,
                      fits, run_checks, slot_key, slot_span, slot_text)
from ..db import Database, get_setting
from ..deps import CurrentUser, current_user, get_db, partner, partner_or_admin
from ..expiry import candidates, decide as expiry_decide_one, expiry_date
from ..holidays import holiday_name
from ..langtag import sync_gaps
from ..notify import notify, partner_ids, resolve
from ..pdf_vacation import absence_request_pdf, vacation_calendar_pdf, vacation_overview_pdf
from ..timeutil import from_db, local_today, now_utc, to_db, to_local_str
from ..vacation import ADJUSTMENT_KINDS, Person, Request, fmt_d, fmt_days, \
    max_two_decimals, iter_dates, user_groups
from ..zeitfenster import (DAY, LUNCH, absence_span, covers, fmt_hm, fmt_span, fmt_spans, hm, intersect,
                          merge, open_parts, overlaps, trim_lunch)

router = APIRouter(prefix="/api", tags=["Urlaub"])


HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"


class SlotChoice(BaseModel):
    """Vertretung für einen Zeitbereich (key aus substitution.slots): eine oder mehrere
    Personen anfragen (ids) oder alle, die können (all). Mit von/bis nur für einen Teil des
    Zeitbereichs; dann mehrere Einträge mit demselben key. Leeres „von“/„bis“ = ab Beginn bzw.
    bis Ende des Zeitbereichs."""
    key: str = Field(..., max_length=40)
    von: str | None = Field(None, pattern=HHMM)
    bis: str | None = Field(None, pattern=HHMM)
    ids: list[int] = Field([], max_length=100)
    all: bool = False


class AbsenceIn(BaseModel):
    type_code: str
    start_date: date
    end_date: date
    start_half: bool = False            # alt: halber Tag ohne Uhrzeit
    end_half: bool = False
    start_time: str | None = Field(None, pattern=HHMM)   # erster Tag erst ab
    end_time: str | None = Field(None, pattern=HHMM)     # letzter Tag nur bis
    comment: str | None = Field(None, max_length=1000)
    user_id: int | None = None          # Partner/Verwaltung: für eine andere Person eintragen
    substitute_id: int | None = None    # Vertretung: bestimmte Person für alle Zeitbereiche …
    substitute_team: bool = False       # … oder offene Anfrage an alle, die infrage kommen
    substitute_slots: list[SlotChoice] = Field([], max_length=1500)   # … oder je Zeitbereich


class SubstituteIn(BaseModel):
    substitute_id: int | None = None
    substitute_team: bool = False
    substitute_slots: list[SlotChoice] = Field([], max_length=1500)


class SubstitutionAnswerIn(BaseModel):
    accept: bool
    note: str | None = Field(None, max_length=500)
    slot_ids: list[int] | None = None   # einzelne Zeitbereiche; ohne = alle an mich gerichteten


class SlotAssignment(BaseModel):
    slot_id: int
    user_id: int


class DecisionIn(BaseModel):
    approve: bool
    note: str | None = Field(None, max_length=1000)
    # Genehmigung trotz offener Vertretungsanfrage: wer übernimmt welchen Zeitbereich? Ohne
    # Angabe gilt die angefragte Person; bei mehreren Angefragten ist die Angabe nötig.
    substitutes: list[SlotAssignment] | None = Field(None, max_length=1500)


class CancelIn(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)


class AbsenceCancelIn(BaseModel):
    reason: str | None = Field(None, max_length=500)   # Pflicht nur bei Einträgen anderer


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

# Anträge, die noch auf eine Vertretung warten. Partner können sie trotzdem genehmigen; offene
# Anfragen gelten dann als zugesagt (_bind_open_slots).
WAITING_SUB = ("offen", "abgelehnt")


# ------------------------------------------------- Vertretung je Zeitbereich
def _slots(c, absence_id: int) -> list:
    return c.execute(
        """SELECT s.*, u.display_name AS user_name, sb.display_name AS set_by_name
           FROM absence_sub_slots s LEFT JOIN users u ON u.id = s.user_id
           LEFT JOIN users sb ON sb.id = s.set_by WHERE s.absence_id = ?
           ORDER BY s.day, COALESCE(s.von, -1), s.id""", (absence_id,)).fetchall()


def _skey(r) -> str:
    return slot_key(r["day"], None if r["von"] is None else (r["von"], r["bis"]))


def _stext(r) -> str:
    return slot_text(r["day"], None if r["von"] is None else (r["von"], r["bis"]))


def _slots_text(rows) -> str:
    """Zeitbereiche kurz: '04.03.–05.03.2027 ganztägig; 08.03.2027 08:00–12:00 Uhr'"""
    by_day: dict[date, list] = {}
    for r in rows:
        by_day.setdefault(date.fromisoformat(r["day"]), []).append(
            DAY if r["von"] is None else (r["von"], r["bis"]))
    return fmt_day_gaps(by_day)


def _names(c, ids) -> dict[int, str]:
    ids = list(ids)
    if not ids:
        return {}
    return {r["id"]: r["display_name"] for r in c.execute(
        f"SELECT id, display_name FROM users WHERE id IN ({','.join('?' * len(ids))})", ids)}


def _sync_sub_status(c, absence_id: int, group: str | None = None) -> str | None:
    """Zusammenfassung der Zeitbereiche in absences.sub_status: offen (noch Anfragen offen),
    abgelehnt (eine Absage, neu anfragen), bestaetigt (alle möglichen bestätigt) oder NULL."""
    rows = _slots(c, absence_id)
    st = {r["status"] for r in rows}
    agg = ("offen" if "offen" in st else "abgelehnt" if "abgelehnt" in st
           else "bestaetigt" if "bestaetigt" in st else None)
    confirmed = {r["user_id"] for r in rows if r["status"] == "bestaetigt"}
    days = sorted({r["day"] for r in rows})
    c.execute("""UPDATE absences SET sub_status = ?, sub_user_id = ?, sub_team = 0, sub_pool = NULL,
                     sub_days = ?, sub_group = COALESCE(?, sub_group) WHERE id = ?""",
              (agg, next(iter(confirmed)) if len(confirmed) == 1 else None,
               json.dumps(days) if rows else None, group, absence_id))
    return agg


def _substitute_view(c, row) -> dict | None:
    """Stand der Vertretung je Zeitbereich (für antragstellende Person und Partner)."""
    rows = _slots(c, row["id"])
    if not rows or not row["sub_status"]:
        return None
    asked_ids = {u for r in rows for u in json.loads(r["pool"] or "[]")}
    names = _names(c, asked_ids)
    slots = []
    for r in rows:
        pool = json.loads(r["pool"] or "[]")
        slots.append({"id": r["id"], "key": _skey(r), "day": r["day"], "text": _stext(r),
                      "status": r["status"], "team": bool(r["team"]),
                      "name": r["user_name"] if r["status"] in ("bestaetigt", "abgelehnt")
                      or not r["team"] else None,
                      "asked": [names.get(u, "?") for u in pool],
                      "at": to_local_str(from_db(r["at"])), "note": r["note"],
                      "set_by_name": r["set_by_name"]})
    confirmed = []
    for r in rows:
        if r["status"] == "bestaetigt" and r["user_name"] not in confirmed:
            confirmed.append(r["user_name"])
    declined = [r for r in rows if r["status"] == "abgelehnt"]
    single = {r["user_name"] for r in rows if r["status"] == "offen" and not r["team"]}
    ats = [r["at"] for r in rows if r["at"]]
    return {"status": row["sub_status"], "group": row["sub_group"],
            "team": any(r["team"] for r in rows if r["status"] == "offen"),
            "name": ", ".join(confirmed) if row["sub_status"] == "bestaetigt"
            else (declined[-1]["user_name"] if declined else ", ".join(sorted(single)) or None),
            "user_id": row["sub_user_id"],
            "days_text": _slots_text(rows),
            "at": to_local_str(from_db(max(ats))) if ats else None,
            "note": declined[-1]["note"] if declined else None,
            "slots": slots}


def overtime_minutes(calc, days: dict) -> int:
    """Sollminuten der Abwesenheitstage – je Tag Anteil × Tagessoll laut Modell. Ohne feste
    Tage ist das 1/5 des Wochensolls je Werktag, eine ganze Woche kostet also genau das Wochensoll."""
    return sum(calc.absence_cost(d, f) for d, f in days.items())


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
        # Überstundenabbau u. Ä. (Soll wird nicht gutgeschrieben): so viel geht vom Überstundenkonto ab
        "overtime_minutes": (overtime_minutes(p.calc, days)
                             if "credits_target" in row.keys() and not row["credits_target"] else None),
        "status": row["status"], "comment": row["comment"],
        "problems": problems_for((checks or stored or {}).get("problems", []),
                                 full=viewer.sees_all),
        "created_at": to_local_str(from_db(row["created_at"])),
        "created_by": row["created_by"], "created_by_name": row["created_by_name"],
        "decided_at": to_local_str(from_db(row["decided_at"])),
        "decided_by_name": row["decided_by_name"], "decision_note": row["decision_note"],
        "start_time": row["start_time"], "end_time": row["end_time"],
        "substitute": _substitute_view(people.conn, row),
        "waiting_substitute": row["status"] == "beantragt" and row["sub_status"] in WAITING_SUB,
    }


def _audit_view(row) -> dict:
    return {"art": row["type_code"], "von": row["start_date"], "bis": row["end_date"],
            "halb_beginn": bool(row["start_half"]), "halb_ende": bool(row["end_half"]),
            "ab": row["start_time"], "bis_uhrzeit": row["end_time"],
            "status": row["status"], "kommentar": row["comment"]}


def _period(row) -> str:
    s, e = row["start_date"], row["end_date"]
    st, et = row["start_time"], row["end_time"]
    if s == e:
        if st or et:
            return f"{fmt_d(s)} {fmt_span((hm(st) or 0, hm(et) or DAY[1]))}"
        return fmt_d(s) + (" (halber Tag)" if row["start_half"] or row["end_half"] else "")
    return (f"{fmt_d(s)}{' ab ' + st + ' Uhr' if st else ''}–"
            f"{fmt_d(e)}{' bis ' + et + ' Uhr' if et else ''}")


def _cal_link(row) -> str:
    """Kalender im Monat, in dem die Abwesenheit beginnt (sonst öffnet er den aktuellen Monat)."""
    return f"#/urlaub/kalender?monat={str(row['start_date'])[:7]}"


def _own_link(row) -> str:
    """„Mein Urlaub“ im Jahr der Abwesenheit."""
    return f"#/urlaub?jahr={str(row['start_date'])[:4]}"


def _request(data: AbsenceIn, uid: int, exclude_id: int | None = None) -> Request:
    # Mit Uhrzeit gilt die Uhrzeit, nicht mehr „halber Tag“.
    return Request(user_id=uid, type_code=data.type_code, start_date=data.start_date,
                   end_date=data.end_date, start_half=data.start_half and not data.start_time,
                   end_half=data.end_half and not data.end_time,
                   start_time=data.start_time, end_time=data.end_time, exclude_id=exclude_id)


def _get(c, absence_id: int):
    row = c.execute(ABSENCE_SQL + " WHERE a.id = ?", (absence_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Eintrag nicht gefunden.")
    return row


def _ref(absence_id: int) -> str:
    return f"absence:{absence_id}"


def _prune_sub_requests(c, absence_id: int) -> None:
    """Vertretungsanfragen bei allen löschen, die für diesen Antrag nichts mehr zu tun haben
    (zugesagt, abgelehnt, von jemand anderem übernommen oder nicht mehr angefragt)."""
    still = {u for r in _slots(c, absence_id) if r["status"] == "offen"
             for u in json.loads(r["pool"] or "[]")}
    asked = {r[0] for r in c.execute(
        "SELECT DISTINCT user_id FROM notifications WHERE ref = ? AND kind = 'vertretung_anfrage'",
        (_ref(absence_id),))}
    resolve(c, _ref(absence_id), kinds=["vertretung_anfrage"], user_ids=sorted(asked - still))


def _recheck(c, row) -> dict:
    req = Request(user_id=row["user_id"], type_code=row["type_code"],
                  start_date=date.fromisoformat(row["start_date"]),
                  end_date=date.fromisoformat(row["end_date"]),
                  start_half=bool(row["start_half"]), end_half=bool(row["end_half"]),
                  start_time=row["start_time"], end_time=row["end_time"],
                  exclude_id=row["id"])
    return run_checks(c, req)


def _open_choices(c, row) -> list[dict]:
    """Offene Vertretungsanfragen: Wer von den Angefragten kann (noch) übernehmen?"""
    out = []
    for r in _slots(c, row["id"]):
        if r["status"] != "offen":
            continue
        names = _names(c, json.loads(r["pool"] or "[]"))
        active = {u for u in names if c.execute(
            "SELECT 1 FROM users WHERE id = ? AND active = 1", (u,)).fetchone()}
        people = [{"id": u, "name": n} for u, n in sorted(names.items(), key=lambda x: x[1])
                  if u in active and can_cover(c, u, date.fromisoformat(r["day"]), slot_span(r),
                               absent_id=row["user_id"])]
        out.append({"slot_id": r["id"], "text": _stext(r), "people": people,
                    "asked": sorted(names.values())})
    return out


def _bind_open_slots(c, row, given: list[SlotAssignment] | None, user: CurrentUser, now: str) -> None:
    """Ein Partner genehmigt, obwohl Vertretungen noch nicht geantwortet haben: Die offenen
    Anfragen gelten damit verbindlich als zugesagt. Festgelegt werden kann nur, wer angefragt ist
    und in der Zeit da ist – dieselbe Bedingung wie bei der eigenen Zusage."""
    rows = _slots(c, row["id"])
    declined = [r for r in rows if r["status"] == "abgelehnt"]
    if declined:
        raise HTTPException(409, f"Für {_slots_text(declined)} wurde die Vertretung abgelehnt. "
                                 "Bitte zuerst eine andere Vertretung anfragen.")
    choices = _open_choices(c, row)
    if not choices:
        return
    chosen = None if given is None else {x.slot_id: x.user_id for x in given}
    bound: dict[int, int] = {}
    for ch in choices:
        ids = [p["id"] for p in ch["people"]]
        if not ids:
            raise HTTPException(409, f"{' / '.join(ch['asked']) or 'Die angefragte Person'} kann "
                                     f"nicht vertreten, weil selbst nicht da ({ch['text']}). Bitte "
                                     "zuerst eine andere Vertretung anfragen.")
        if chosen is None:
            if len(ch["asked"]) > 1:
                raise HTTPException(400, f"Für {ch['text']} sind mehrere Personen angefragt. "
                                         "Bitte auswählen, wer die Vertretung übernimmt.")
            bound[ch["slot_id"]] = ids[0]
        elif chosen.get(ch["slot_id"]) in ids:
            bound[ch["slot_id"]] = chosen[ch["slot_id"]]
        else:
            raise HTTPException(409, "Die Vertretungsanfrage hat sich inzwischen geändert. Bitte "
                                     "die Seite neu laden und noch einmal entscheiden.")
    old_audit = _sub_audit(c, row)
    for sid, uid in bound.items():
        c.execute("UPDATE absence_sub_slots SET status = 'bestaetigt', user_id = ?, at = ?, "
                  "note = NULL, set_by = ? WHERE id = ?", (uid, now, user.id, sid))
    _sync_sub_status(c, row["id"])
    audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
              entity_id=row["id"], action="vertretung_festgelegt",
              old=old_audit, new=_sub_audit(c, _get(c, row["id"])))
    # Mehrere waren angefragt: Die übrigen erfahren, wer übernimmt.
    taken: dict[tuple[int, str], list] = {}
    for r in rows:
        if r["id"] in bound:
            for u in json.loads(r["pool"] or "[]"):
                if u != bound[r["id"]]:
                    taken.setdefault((u, _names(c, [bound[r["id"]]])[bound[r["id"]]]), []).append(r)
    for (u, name), rs in taken.items():
        notify(c, [u], kind="vertretung_vergeben",
               title=f"Vertretung für {row['user_name']} ({_slots_text(rs)}) übernimmt {name}",
               link="#/urlaub/vertretung")


def _substitute_problem(c, row, need: dict | None) -> list[dict]:
    """Problempunkte für die Partner: Vertretung je Zeitbereich – wer hat bestätigt, passt
    das noch, wo fehlt noch eine Zusage?"""
    rows = _slots(c, row["id"])
    confirmed = [r for r in rows if r["status"] == "bestaetigt"]
    waiting = [r for r in rows if r["status"] == "offen"]
    if not need and not confirmed and not waiting:
        return []
    out = []
    group = (need or {}).get("group") or row["sub_group"] or "Gruppe"
    if confirmed:
        by_person: dict[str, list] = {}
        missing: dict[str, list] = {}
        early: dict[str, list[str]] = {}
        for r in confirmed:
            by_person.setdefault(r["user_name"], []).append(r)
            span = None if r["von"] is None else (r["von"], r["bis"])
            if not can_cover(c, r["user_id"], date.fromisoformat(r["day"]), span,
                             absent_id=row["user_id"]):
                missing.setdefault(r["user_name"], []).append(r)
            elif end := early_end(c, r["user_id"], date.fromisoformat(r["day"]), slot_span(r),
                                  row["user_id"]):
                early.setdefault(r["user_name"], []).append(f"{fmt_d(r['day'])} bis {end} Uhr")
        ats = [r["at"] for r in confirmed if r["at"]]
        txt = (f"Vertretung ({group}): "
               + "; ".join(f"{n} für {_slots_text(rs)}" for n, rs in by_person.items())
               + (f" – bestätigt (zuletzt am {fmt_d(to_local_str(from_db(max(ats)))[:10])})."
                  if ats else " – bestätigt."))
        level = "info"
        if setters := sorted({r["set_by_name"] for r in confirmed if r["set_by_name"]}):
            txt += f" Ohne eigene Zusage festgelegt von {', '.join(setters)}."
        if early:
            txt += " Reguläre Arbeitszeit endet früher: " + "; ".join(
                f"{n} {', '.join(ts)}" for n, ts in early.items()) + "."
        if missing:
            txt += " Achtung: " + "; ".join(
                f"{n} ist inzwischen selbst nicht da: {_slots_text(rs)}" for n, rs in missing.items()) + "."
            level = "problem"
        out.append({"code": "vertretung_bestaetigt", "level": level, "text": txt,
                    "audience": FOR_PARTNERS})
    if waiting:
        names = _names(c, {u for r in waiting for u in json.loads(r["pool"] or "[]")})
        by_asked: dict[str, list] = {}
        for r in waiting:
            who = " oder ".join(names.get(u, "?") for u in json.loads(r["pool"] or "[]"))
            by_asked.setdefault(who, []).append(r)
        gone = [ch["text"] for ch in _open_choices(c, row) if not ch["people"]]
        txt = (f"Vertretung ({group}) angefragt, noch keine Antwort: "
               + "; ".join(f"{n} für {_slots_text(rs)}" for n, rs in by_asked.items()) + ".")
        if gone:
            txt += f" Achtung: inzwischen selbst nicht da: {'; '.join(gone)}."
        out.append({"code": "vertretung_offen", "level": "problem" if gone else "info",
                    "text": txt, "audience": FOR_PARTNERS})
    if need:
        by_day: dict[date, list] = {}
        nobody: dict[date, list] = {}
        for sl in need["slots"]:
            d = date.fromisoformat(sl["day"])
            done = [slot_span(r) for r in confirmed + waiting if r["day"] == sl["day"]]
            for part in open_parts(_need_span(sl), done, tuple(sl["work"])):
                by_day.setdefault(d, []).append(part)
                if not _cands(sl, part, regular=True):
                    nobody.setdefault(d, []).append(part)
        if by_day:
            txt = f"Vertretung ({group}) nötig für {fmt_day_gaps(by_day)}, aber nicht bestätigt"
            txt += (f" – niemand aus der Gruppe ist da: {fmt_day_gaps(nobody)}." if nobody else ".")
            out.append({"code": "vertretung_fehlt", "level": "problem", "text": txt,
                        "audience": FOR_PARTNERS})
    return out


def _need_span(sl: dict) -> tuple[int, int]:
    return DAY if sl["von"] is None else (hm(sl["von"]), hm(sl["bis"]))


def _part_span(sl: dict, ch: SlotChoice) -> tuple[int, int]:
    """Gewählter Teil eines Zeitbereichs; ohne Uhrzeit der ganze Zeitbereich."""
    s, e = _need_span(sl)
    part = (s if ch.von is None else hm(ch.von), e if ch.bis is None else hm(ch.bis))
    if part[1] <= part[0]:
        raise HTTPException(400, f"Vertretung für {sl['text']}: „bis“ muss nach „von“ liegen.")
    part = intersect(part, (s, e))
    if part is None:
        raise HTTPException(400, f"Vertretung für {sl['text']}: Die gewählte Uhrzeit liegt "
                                 "außerhalb dieser Zeit.")
    trimmed = trim_lunch([part])
    if not trimmed:
        raise HTTPException(400, f"Für die Mittagspause ({fmt_span(LUNCH)}) ist keine Vertretung "
                                 "nötig.")
    return trimmed[0]


def _cands(sl: dict, part: tuple[int, int], *, regular: bool = False) -> list[int]:
    """Wer darf diesen Teil vertreten? regular=True: nur, wer laut Arbeitszeit durchgehend da ist."""
    return [p["id"] for p in sl["people"] if fits(p["windows"], part, regular=regular)]


def _splittable(sl: dict, part: tuple[int, int]) -> bool:
    """Niemand kann den ganzen Zeitraum – aber mehrere zusammen?"""
    ws = [(0 if w["from_start"] else w["von"], DAY[1] if w["to_end"] else w["bis"])
          for p in sl["people"] for w in p["windows"]]
    return covers(merge(ws), part)


def _assign_slots(c, row, need: dict, choices: list[SlotChoice], sub_id: int | None,
                  team: bool) -> bool:
    """Vertretung je Zeitbereich anfragen.

    choices: Auswahl je Zeitbereich (eine Person, mehrere oder alle, die können) – für den
    ganzen Zeitbereich oder aufgeteilt nach Uhrzeit. Lücken (auch ausdrücklich: ids leer) sind
    nur erlaubt, wenn dann laut Arbeitszeit niemand durchgehend da ist; die Mittagspause muss
    nicht abgedeckt sein.
    sub_id/team: gilt für alle übrigen noch nicht bestätigten Zeitbereiche.
    Bestätigte Zeitbereiche bleiben, solange die Person dann noch da ist; offene bleiben, wenn
    nichts Neues gewählt wurde. Zeitbereiche, für die niemand infrage kommt, gehen mit
    Problempunkt an die Partner. Ergebnis: wartet der Antrag noch auf eine Vertretung?"""
    existing = _slots(c, row["id"])
    by_key: dict[str, list[SlotChoice]] = {}
    for ch in choices:
        by_key.setdefault(ch.key, []).append(ch)
    if set(by_key) - {sl["key"] for sl in need["slots"]}:
        raise HTTPException(400, "Die Zeitbereiche haben sich geändert. Bitte die Vertretung "
                                 "neu auswählen.")
    keep_ids: set[int] = set()
    new: list[tuple] = []                # (Zeitbereich, Teil, angefragte Personen, mehrere?)
    for sl in need["slots"]:
        day, span = sl["day"], _need_span(sl)
        chosen: list[tuple[tuple[int, int], SlotChoice]] = []
        for ch in by_key.get(sl["key"], []):
            part = _part_span(sl, ch)
            if any(overlaps(part, x) for x, _ in chosen):
                raise HTTPException(400, f"Die Vertretungen für {sl['text']} überschneiden sich "
                                         f"({fmt_span(part)}).")
            chosen.append((part, ch))
        covered = [part for part, _ in chosen]
        for old in existing:
            sp = slot_span(old)
            if old["day"] != day or not overlaps(sp, span):
                continue
            clash = any(overlaps(sp, x) for x, _ in chosen)
            if old["status"] == "bestaetigt" and can_cover(
                    c, old["user_id"], date.fromisoformat(day), sp, absent_id=row["user_id"],
                    exclude_id=row["id"]):
                if clash:
                    raise HTTPException(400, f"{old['user_name']} hat für {_stext(old)} schon "
                                             "zugesagt. Bitte nur die übrigen Zeiten vergeben.")
            elif old["status"] != "offen" or clash or sub_id is not None or team:
                continue
            keep_ids.add(old["id"])
            covered.append(sp)
        for part, ch in chosen:
            cands = _cands(sl, part)
            ids = cands if ch.all else list(dict.fromkeys(ch.ids))
            if not ids and not _cands(sl, part, regular=True) and not _splittable(sl, part):
                new.append((sl, part, [], False))      # bewusst ohne Vertretung an die Partner
                continue
            if not ids or set(ids) - set(cands):
                raise HTTPException(400, f"Für {slot_text(day, part)} kommt die gewählte Person "
                                         "nicht infrage (nicht vertretungsberechtigt oder selbst nicht da).")
            new.append((sl, part, ids, ch.all or len(ids) > 1))
        for part in open_parts(span, covered, tuple(sl["work"])):
            cands, text = _cands(sl, part), slot_text(day, part)
            if not cands or not (team or sub_id in cands or _cands(sl, part, regular=True)):
                if _splittable(sl, part):
                    raise HTTPException(400, f"Für {text} ist niemand durchgehend da. Bitte die "
                                             "Zeit auf mehrere Personen aufteilen.")
                new.append((sl, part, [], False))
            elif team:
                new.append((sl, part, cands, True))
            elif sub_id is not None:
                if sub_id not in cands:
                    raise HTTPException(400, "Die gewählte Person darf nicht vertreten oder ist "
                                             f"nicht da ({text}).")
                new.append((sl, part, [sub_id], False))
            else:
                raise HTTPException(400, f"Für „{need['group']}“ muss eine Vertretung bestätigen. "
                                         f"Bitte für {text} eine Person auswählen oder offen "
                                         "anfragen.")
    for old in existing:
        if old["id"] not in keep_ids:
            c.execute("DELETE FROM absence_sub_slots WHERE id = ?", (old["id"],))
    asked: dict[int, list[str]] = {}
    for sl, part, pool, multi in new:
        whole = part == DAY
        c.execute(
            """INSERT INTO absence_sub_slots (absence_id, day, von, bis, group_name, status,
                   user_id, pool, team) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (row["id"], sl["day"], None if whole else part[0], None if whole else part[1],
             need["group"], "offen" if pool else None,
             pool[0] if pool and not multi else None, json.dumps(pool), int(multi)))
        for u in pool:
            asked.setdefault(u, []).append(slot_text(sl["day"], part))
    agg = _sync_sub_status(c, row["id"], need["group"])
    _prune_sub_requests(c, row["id"])
    # Erneut Angefragte bekommen eine neue Nachricht statt einer zweiten daneben.
    resolve(c, _ref(row["id"]), kinds=["vertretung_anfrage"], user_ids=sorted(asked))
    for u, texts in asked.items():
        notify(c, [u], kind="vertretung_anfrage", ref=_ref(row["id"]),
               title=f"{row['user_name']} bittet um Vertretung: {_period(row)}",
               body="Vertretung nötig: " + "; ".join(texts) + ". Bitte bestätigen oder ablehnen.",
               link="#/urlaub/vertretung")
    return agg in WAITING_SUB


def _notify_partners_new(c, row, problems: list[dict], days: float) -> None:
    n_prob = sum(1 for p in problems_for(problems, full=True) if p["level"] == "problem")
    resolve(c, _ref(row["id"]), kinds=["antrag_neu"])
    notify(c, partner_ids(c, exclude=row["user_id"]), kind="antrag_neu", ref=_ref(row["id"]),
           title=f"Neuer Antrag: {row['user_name']} – {row['type_label']} {_period(row)}",
           body=f"{fmt_days(days)} Arbeitstag(e). "
                + (f"{n_prob} Problempunkt(e)." if n_prob else "Keine Problempunkte."),
           link="#/urlaub/antraege")


def _sub_audit(c, row) -> dict:
    """Vertretung fürs Änderungsprotokoll: je Zeitbereich wer (bzw. „offene Anfrage“) und Stand."""
    parts = []
    for r in _slots(c, row["id"]):
        who = r["user_name"] or ("offene Anfrage" if r["team"] else "niemand verfügbar")
        by = f", festgelegt von {r['set_by_name']}" if r["set_by_name"] else ""
        parts.append(f"{_stext(r)}: {who} ({r['status'] or '–'}{by})")
    return {"vertretung": "; ".join(parts) or None, "vertretung_status": row["sub_status"]}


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
        rq = _request(data, uid)
        res = run_checks(c, rq)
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
                   start_time, end_time,
                   status, comment, check_result, created_at, created_by, decided_at, decided_by)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (uid, data.type_code, data.start_date.isoformat(), data.end_date.isoformat(),
             int(rq.start_half), int(rq.end_half), data.start_time, data.end_time,
             status, (data.comment or "").strip() or None,
             json.dumps({"problems": res["problems"]}, ensure_ascii=False), now, user.id,
             decided_at, decided_by))
        row = _get(c, cur.lastrowid)
        need = res.get("substitution") if status == "beantragt" else None
        waiting = False
        if need:
            waiting = _assign_slots(c, row, need, data.substitute_slots, data.substitute_id,
                                    data.substitute_team)
            row = _get(c, row["id"])
            res["problems"] += _substitute_problem(c, row, need)
            _store_checks(c, row["id"], res["problems"])
        audit.log(c, actor_id=user.id, target_user_id=uid, entity="abwesenheit",
                  entity_id=row["id"], action="beantragt" if status == "beantragt" else "eingetragen",
                  new=_audit_view(row) | (_sub_audit(c, row) if need else {}))
        if status == "beantragt" and not waiting:
            _notify_partners_new(c, row, res["problems"], res["days"])
        elif data.type_code == "krank" and not for_other:
            notify(c, partner_ids(c, exclude=uid), kind="krankmeldung",
                   title=f"Krankmeldung: {target['display_name']} {_period(row)}",
                   body="Bitte an die Lohnbuchhaltung melden.",
                   link="#/urlaub/lohn", ref=f"lohn:{row['id']}")
        if for_other:
            notify(c, [uid], kind="abwesenheit_eingetragen",
                   title=f"{user.display_name} hat für Sie eingetragen: {t['label']} {_period(row)}",
                   body=None if status != "beantragt" else
                   "Der Antrag wartet auf die Bestätigung der Vertretung." if waiting else
                   "Der Antrag liegt den Partnern vor.",
                   link=_cal_link(row) if status == "genehmigt" else _own_link(row))
        sync_gaps(c)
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

    Anträge, die noch auf eine Vertretung warten, sind mit waiting_substitute gekennzeichnet.
    Partner können auch sie entscheiden; open_substitutes nennt je offenem Zeitbereich, wen
    die Genehmigung verbindlich als Vertretung festlegen kann. Nach einer Absage muss erst
    neu angefragt werden (can_approve).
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
            d["can_decide"] = user.is_partner and r["user_id"] != user.id
            d["can_approve"] = d["can_decide"] and not any(
                x["status"] == "abgelehnt" for x in (d["substitute"] or {}).get("slots", []))
            d["open_substitutes"] = _open_choices(c, r)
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
        _check_locked(c, date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"]))
        if data.approve:
            _bind_open_slots(c, row, data.substitutes, user, now)
            row = _get(c, absence_id)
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
        # Erledigt: die Bitte verschwindet bei allen Partnern und Vertretungen.
        resolve(c, _ref(absence_id))
        fixed: dict[str, list] = {}
        if data.approve:
            for r in _slots(c, absence_id):
                if r["set_by"]:
                    fixed.setdefault(r["user_name"], []).append(r)
        body = " – ".join(x for x in (note, "Vertretung: " + "; ".join(
            f"{n} für {_slots_text(rs)}" for n, rs in fixed.items()) if fixed else None) if x)
        notify(c, [row["user_id"]], kind=f"antrag_{status}",
               title=f"{row['type_label']} {_period(row)} {status} von {user.display_name}",
               body=body or None, link=_cal_link(row) if data.approve else _own_link(row))
        # Die Vertretungen erfahren nur, ob es dabei bleibt – nicht die Begründung.
        # Bei einer Ablehnung auch die, deren Antwort noch ausstand.
        mine: dict[int, list] = {}
        for r in _slots(c, absence_id):
            if r["status"] == "bestaetigt":
                mine.setdefault(r["user_id"], []).append(r)
            elif r["status"] == "offen":
                for u in json.loads(r["pool"] or "[]"):
                    mine.setdefault(u, []).append(r)
        for uid, rs in mine.items():
            when = _slots_text(rs)
            notify(c, [uid], kind="vertretung_steht" if data.approve else "vertretung_entfaellt",
                   title=(f"Vertretung steht fest: Sie vertreten {row['user_name']}, {when}"
                          if data.approve else
                          f"Vertretung entfällt: {row['user_name']}, {when}"),
                   body=(f"{user.display_name} hat Sie mit der Genehmigung verbindlich als "
                         "Vertretung festgelegt."
                         if data.approve and any(r["set_by"] for r in rs) else None),
                   link="#/urlaub/vertretung")
        sync_gaps(c)
        out = _public(new, _People(c), user)
    return out


@router.post("/absences/{absence_id}/cancel")
def cancel(absence_id: int, data: AbsenceCancelIn, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    """Zurückziehen bzw. stornieren.

    Annahme: Die Person selbst kann offene Anträge jederzeit zurückziehen, selbst erfasste
    Krankheit korrigieren und genehmigte Abwesenheiten stornieren, solange sie noch nicht
    begonnen haben (die Partner werden informiert). Partner und Verwaltung dürfen alles
    stornieren. Eine Begründung ist bei eigenen Einträgen freiwillig; wer den Eintrag einer
    anderen Person storniert, muss ihn begründen.
    """
    today = local_today().isoformat()
    reason = (data.reason or "").strip() or None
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
        if not own and len(reason or "") < 3:
            raise HTTPException(422, "Bitte kurz begründen.")
        _check_locked(c, date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"]))
        c.execute("UPDATE absences SET status = 'storniert' WHERE id = ?", (absence_id,))
        new = _get(c, absence_id)
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
                  entity_id=absence_id, action="storniert", old=_audit_view(row),
                  new=_audit_view(new), reason=reason)
        resolve(c, _ref(absence_id))
        title = f"{row['type_label']} {_period(row)} von {row['user_name']} storniert"
        if own:
            if row["status"] == "genehmigt" and row["needs_approval"] or row["status"] == "beantragt":
                notify(c, partner_ids(c, exclude=user.id), kind="storniert", title=title,
                       body=reason, link=_cal_link(row))
        else:
            notify(c, [row["user_id"]], kind="storniert",
                   title=f"{user.display_name} hat storniert: {row['type_label']} {_period(row)}",
                   body=reason, link=_own_link(row))
        whom: set[int] = set()
        for r in _slots(c, absence_id):
            if r["status"] == "bestaetigt":
                whom.add(r["user_id"])
            elif r["status"] == "offen":
                whom.update(json.loads(r["pool"] or "[]"))
        whom.discard(user.id)
        if whom:
            notify(c, sorted(whom), kind="vertretung_entfaellt",
                   title=f"Vertretung entfällt: {row['user_name']} {_period(row)}",
                   link="#/urlaub/vertretung")
        sync_gaps(c)
    return {"ok": True}


# ------------------------------------------------------------- Vertretung
def _sub_request_view(row, slots: list, viewer_id: int) -> dict:
    """Was die (angefragte) Vertretung sehen darf: Person, Zeitraum, Zeitbereiche – keine
    Begründung, keine Art außer „Urlaub“."""
    return {"id": row["id"], "user_name": row["user_name"],
            "type_label": public_label(row["type_code"], row["type_label"]),
            "start_date": row["start_date"], "end_date": row["end_date"],
            "start_half": bool(row["start_half"]), "end_half": bool(row["end_half"]),
            "start_time": row["start_time"], "end_time": row["end_time"],
            "group": row["sub_group"], "days_text": _slots_text(slots),
            "team": any(r["team"] for r in slots),
            "slots": [{"id": r["id"], "text": _stext(r), "team": bool(r["team"]),
                       "status": r["status"], "set_by_name": r["set_by_name"]} for r in slots],
            "sub_status": row["sub_status"],
            "status": row["status"] if any(r["user_id"] == viewer_id and r["status"] == "bestaetigt"
                                           for r in slots) else None,
            "mine": any(r["user_id"] == viewer_id for r in slots)}


@router.get("/substitutions")
def substitutions(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Vertretungsanfragen an mich (offen) und meine Zusagen (laufend/künftig), je Antrag mit
    den betroffenen Zeitbereichen."""
    today = local_today().isoformat()
    with db.conn() as c:
        rows = c.execute(ABSENCE_SQL + """ WHERE a.status = 'beantragt' AND a.user_id != ?
                         AND EXISTS (SELECT 1 FROM absence_sub_slots s WHERE s.absence_id = a.id
                                     AND s.status = 'offen')
                         ORDER BY a.start_date""", (user.id,)).fetchall()
        open_ = []
        for r in rows:
            mine = [x for x in _slots(c, r["id"]) if x["status"] == "offen"
                    and user.id in json.loads(x["pool"] or "[]")]
            if mine:
                open_.append(_sub_request_view(r, mine, user.id))
        rows = c.execute(ABSENCE_SQL + """ WHERE a.status IN ('beantragt','genehmigt')
                         AND a.end_date >= ? AND EXISTS (SELECT 1 FROM absence_sub_slots s
                             WHERE s.absence_id = a.id AND s.status = 'bestaetigt' AND s.user_id = ?)
                         ORDER BY a.start_date""", (today, user.id)).fetchall()
        confirmed = []
        for r in rows:
            mine = [x for x in _slots(c, r["id"]) if x["status"] == "bestaetigt"
                    and x["user_id"] == user.id]
            confirmed.append(_sub_request_view(r, mine, user.id))
    return {"open": open_, "confirmed": confirmed}


def _ready_for_partners(c, absence_id: int) -> None:
    """Alle Zeitbereiche erledigt: Antrag neu prüfen und den Partnern vorlegen."""
    new = _get(c, absence_id)
    res = _recheck(c, new)
    res["problems"] += _substitute_problem(c, new, res.get("substitution"))
    _store_checks(c, absence_id, res["problems"])
    _notify_partners_new(c, new, res["problems"], res["days"])


@router.post("/absences/{absence_id}/substitution")
def answer_substitution(absence_id: int, data: SubstitutionAnswerIn,
                        user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Die angefragte Person bestätigt oder lehnt ab – für alle an sie gerichteten
    Zeitbereiche oder nur für einzelne (slot_ids). Statt ihrer kann nur ein Partner die
    Vertretung festlegen, indem er den Antrag genehmigt (decide)."""
    note = (data.note or "").strip() or None
    now = to_db(now_utc())
    with db.tx() as c:
        row = _get(c, absence_id)
        if row["status"] != "beantragt":
            raise HTTPException(409, "Diese Anfrage ist nicht mehr offen.")
        if row["user_id"] == user.id:
            raise HTTPException(403, "Diese Anfrage richtet sich nicht an Sie.")
        all_slots = _slots(c, absence_id)
        mine = [r for r in all_slots if user.id in json.loads(r["pool"] or "[]")]
        if not mine:
            raise HTTPException(403, "Diese Anfrage richtet sich nicht an Sie.")
        mine = [r for r in mine if r["status"] == "offen"]
        if data.slot_ids is not None:
            mine = [r for r in mine if r["id"] in set(data.slot_ids)]
        if not mine:
            raise HTTPException(409, "Diese Anfrage ist nicht mehr offen.")
        was_waiting = row["sub_status"] in WAITING_SUB
        old_audit = _sub_audit(c, row)
        if data.accept:
            missing = [r for r in mine if not can_cover(
                c, user.id, date.fromisoformat(r["day"]),
                slot_span(r), absent_id=row["user_id"])]
            if missing:
                raise HTTPException(409, f"Sie sind selbst nicht da ({_slots_text(missing)}) und "
                                         "können deshalb nicht vertreten.")
            for r in mine:
                c.execute("UPDATE absence_sub_slots SET status = 'bestaetigt', user_id = ?, at = ?, "
                          "note = NULL WHERE id = ?", (user.id, now, r["id"]))
        else:
            for r in mine:
                pool = [u for u in json.loads(r["pool"] or "[]") if u != user.id]
                if r["team"] and pool:
                    # Mehrere angefragt: wer nicht kann, wird nur aus der Liste genommen.
                    c.execute("UPDATE absence_sub_slots SET pool = ?, team = ?, user_id = ? "
                              "WHERE id = ?", (json.dumps(pool), int(len(pool) > 1),
                                               pool[0] if len(pool) == 1 else None, r["id"]))
                else:
                    c.execute("UPDATE absence_sub_slots SET status = 'abgelehnt', user_id = ?, "
                              "at = ?, note = ? WHERE id = ?", (user.id, now, note, r["id"]))
        agg = _sync_sub_status(c, absence_id)
        _prune_sub_requests(c, absence_id)
        new = _get(c, absence_id)
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
                  entity_id=absence_id,
                  action="vertretung_bestaetigt" if data.accept else "vertretung_abgelehnt",
                  old=old_audit, new=_sub_audit(c, new), reason=note)
        when = _slots_text(mine)
        if data.accept:
            still = agg in WAITING_SUB
            notify(c, [row["user_id"]], kind="vertretung_bestaetigt",
                   title=f"{user.display_name} vertritt Sie: {when}",
                   body="Weitere Zeitbereiche warten noch auf eine Zusage." if still
                   else "Ihr Antrag liegt jetzt den Partnern vor.", link=_own_link(row))
            others = {u for r in mine if r["team"] for u in json.loads(r["pool"] or "[]")}
            others.discard(user.id)
            if others:
                notify(c, sorted(others), kind="vertretung_vergeben",
                       title=f"Vertretung für {row['user_name']} ({when}) übernimmt "
                             f"{user.display_name}", link="#/urlaub/vertretung")
        else:
            declined = [r for r in _slots(c, absence_id)
                        if r["id"] in {m["id"] for m in mine} and r["status"] == "abgelehnt"]
            if declined:
                who = ("Niemand hat die offene Anfrage übernommen" if any(r["team"] for r in mine)
                       else f"{user.display_name} kann Sie nicht vertreten")
                notify(c, [row["user_id"]], kind="vertretung_abgelehnt",
                       title=f"{who}: {_slots_text(declined)}",
                       body=(note + " – " if note else "") + "Bitte eine andere Vertretung anfragen.",
                       link=_own_link(row))
        if was_waiting and agg not in WAITING_SUB:
            _ready_for_partners(c, absence_id)
    return {"ok": True}


@router.get("/absences/{absence_id}/substitute-options")
def substitute_options(absence_id: int, user: CurrentUser = Depends(current_user),
                       db: Database = Depends(get_db)):
    """Wer kommt (jetzt) je Zeitbereich als Vertretung für diesen Antrag infrage?"""
    with db.conn() as c:
        row = _get(c, absence_id)
        if row["user_id"] != user.id and not _can_enter_for_others(user):
            raise HTTPException(403, "Keine Berechtigung.")
        need = _recheck(c, row).get("substitution")
        if need:
            rows = _slots(c, absence_id)
            names = _names(c, {u for r in rows for u in json.loads(r["pool"] or "[]")})
            for sl in need["slots"]:
                span = _need_span(sl)
                mine = [r for r in rows if r["day"] == sl["day"] and overlaps(slot_span(r), span)]
                state = [{"von": None if slot_span(r)[0] <= span[0] else fmt_hm(r["von"]),
                          "bis": None if slot_span(r)[1] >= span[1] else fmt_hm(r["bis"]),
                          "text": _stext(r), "status": r["status"], "name": r["user_name"],
                          "asked": [names.get(u, "?") for u in json.loads(r["pool"] or "[]")],
                          "team": bool(r["team"])} for r in mine]
                whole = state[0] if len(state) == 1 and not state[0]["von"] \
                    and not state[0]["bis"] else None
                for k in ("status", "name", "asked", "team"):
                    sl[k] = whole[k] if whole else None
                sl["parts"] = [] if whole else state
        return {"substitution": need}


@router.post("/absences/{absence_id}/substitute")
def choose_substitute(absence_id: int, data: SubstituteIn,
                      user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Antragsteller (oder Partner/Verwaltung) fragt (andere) Vertretungen an – für alle
    offenen Zeitbereiche oder je Zeitbereich."""
    with db.tx() as c:
        row = _get(c, absence_id)
        if row["user_id"] != user.id and not _can_enter_for_others(user):
            raise HTTPException(403, "Keine Berechtigung.")
        if row["status"] != "beantragt" or row["sub_status"] not in WAITING_SUB:
            raise HTTPException(409, "Für diesen Antrag kann keine Vertretung mehr angefragt werden.")
        old_audit = _sub_audit(c, row)
        res = _recheck(c, row)
        need = res.get("substitution")
        if not need:
            # Inzwischen keine Vertretung mehr nötig (z. B. Gruppe umgestellt).
            c.execute("DELETE FROM absence_sub_slots WHERE absence_id = ? AND status IS NOT 'bestaetigt'",
                      (absence_id,))
            waiting = _sync_sub_status(c, absence_id) in WAITING_SUB
            _prune_sub_requests(c, absence_id)
        else:
            waiting = _assign_slots(c, row, need, data.substitute_slots, data.substitute_id,
                                    data.substitute_team)
        new = _get(c, absence_id)
        res["problems"] += _substitute_problem(c, new, need)
        _store_checks(c, absence_id, res["problems"])
        audit.log(c, actor_id=user.id, target_user_id=row["user_id"], entity="abwesenheit",
                  entity_id=absence_id, action="vertretung_angefragt",
                  old=old_audit, new=_sub_audit(c, new))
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
    if not max_two_decimals(data.days):
        raise HTTPException(400, "Bitte höchstens zwei Nachkommastellen angeben (z. B. 2,33).")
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


def _calendar_hidden(c) -> tuple[list[str], set[int]]:
    """Im Kalender der Mitarbeitenden ausgeblendete Gruppen: Namen und betroffene Personen.

    Es zählt die Person, nicht der Block: Wer auch nur einer ausgeblendeten Gruppe angehört,
    fehlt in allen Blöcken – sonst wäre der Urlaub über eine andere Gruppe doch zu sehen.
    """
    names, ids = [], set()
    if get_setting(c, "kalender_partner_ausblenden") == "1":
        names.append("Partner")
        ids |= {r["id"] for r in c.execute("SELECT id FROM users WHERE role = 'partner'")}
    for g in c.execute("SELECT id, name FROM org_groups WHERE hide_in_calendar = 1 "
                       "ORDER BY name COLLATE NOCASE").fetchall():
        names.append(g["name"])
        ids |= {r["user_id"] for r in c.execute(
            "SELECT user_id FROM org_group_members WHERE group_id = ?", (g["id"],))}
    return names, ids


def _calendar_groups(c, user: CurrentUser, visible_ids: list[int]) -> list[dict]:
    """Blöcke des Kalenders: eigene Gruppe(n), Partner, übrige Gruppen, ohne Gruppe.

    Wer in mehreren Gruppen ist, steht in jeder davon – sonst wäre die Übersicht einer Gruppe
    unvollständig. Aus demselben Grund stehen Partner auch in den Gruppen, denen sie angehören.
    """
    members: dict[int, set[int]] = {}
    for r in c.execute("SELECT group_id, user_id FROM org_group_members"):
        members.setdefault(r["group_id"], set()).add(r["user_id"])
    partners = {r["id"] for r in c.execute("SELECT id FROM users WHERE role = 'partner'")}
    blocks = [("Partner", partners, user.id in partners)]
    for g in c.execute("SELECT id, name FROM org_groups ORDER BY name COLLATE NOCASE"):
        ids = members.get(g["id"], set())
        blocks.append((g["name"], ids, user.id in ids))
    blocks.sort(key=lambda b: not b[2])   # stabil: eigene zuerst, sonst Reihenfolge wie oben
    grouped = partners.union(*members.values())
    blocks.append(("Ohne Gruppe", set(visible_ids) - grouped, False))
    out = [{"name": name, "own": own, "user_ids": [i for i in visible_ids if i in ids]}
           for name, ids, own in blocks]
    return [b for b in out if b["user_ids"]]


def _calendar_substitutions(c, user: CurrentUser, ids: list[int], first: date,
                            last: date) -> list[dict]:
    """Zugesagte bzw. festgelegte Vertretungen eines Monats, je Vertretung und vertretener Person.

    Es gelten die Sichtrechte des Kalenders: Mitarbeitende sehen eine Vertretung, wenn beide
    Personen im Kalender stehen und die Abwesenheit genehmigt ist; Vertretungen, an denen sie
    selbst beteiligt sind, immer. Ist die Vertretung in der Zeit selbst abwesend (z. B. krank
    geworden), findet sie nicht statt und fehlt hier.
    """
    period = (first.isoformat(), last.isoformat())
    rows = c.execute(
        """SELECT s.day, s.von, s.bis, s.user_id, a.user_id AS absent_id, a.status,
                  u.display_name AS name, ab.display_name AS absent_name
           FROM absence_sub_slots s JOIN absences a ON a.id = s.absence_id
           JOIN users u ON u.id = s.user_id JOIN users ab ON ab.id = a.user_id
           WHERE s.status = 'bestaetigt' AND a.status IN ('beantragt','genehmigt')
             AND u.active = 1 AND ab.active = 1 AND s.day BETWEEN ? AND ?
             AND s.day BETWEEN a.start_date AND a.end_date
           ORDER BY s.day, COALESCE(s.von, -1), s.id""", period).fetchall()
    away: dict[int, list] = {}
    for a in c.execute("SELECT * FROM absences WHERE status = 'genehmigt' AND start_date <= ? "
                       "AND end_date >= ?", (period[1], period[0])):
        away.setdefault(a["user_id"], []).append(a)
    visible = set(ids)
    out: dict[tuple, dict] = {}
    for r in rows:
        pair = {r["user_id"], r["absent_id"]}
        if user.id not in pair and not (pair <= visible
                                        and (user.sees_all or r["status"] == "genehmigt")):
            continue
        d, span = date.fromisoformat(r["day"]), DAY if r["von"] is None else (r["von"], r["bis"])
        gone = [w for a in away.get(r["user_id"], []) if (w := absence_span(a, d))]
        if covers(merge(gone), span):
            continue
        x = out.setdefault((r["user_id"], r["absent_id"], r["status"]), {
            "user_id": r["user_id"], "name": r["name"], "absent_id": r["absent_id"],
            "absent_name": r["absent_name"], "s": r["status"], "days": {}})
        x["days"].setdefault(d, []).append(span)
    return list(out.values())


@router.get("/vacation/calendar")
def calendar(monat: str = Query(..., pattern=r"^\d{4}-\d{2}$"),
             user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Abwesenheitskalender eines Monats.

    Partner/Verwaltung sehen alle Personen mit Art und offenen Anträgen. Mitarbeitende sehen
    alle Personen, bei anderen aber nur, wer wann nicht da ist: nur Genehmigtes und nur als
    „Urlaub“ oder „abwesend“ (Krankheit, Sonderurlaub usw. neutral). Urlaubsanspruch und
    Resturlaub anderer stehen hier nie (Alexanders Wunsch, 04.12.2026; ersetzt die
    Beschränkung auf Gruppen mit Untergrenze vom 03.12.2026).
    Wer jemanden vertritt, hat an dem Tag zusätzlich einen Eintrag in „subs“; „substitutions“
    listet die Vertretungen des Monats (Wunsch vom 28.12.2026).
    „groups“ gliedert die Personen nach Gruppen, die eigene zuerst (Wunsch vom 23.12.2026).
    Personen ausgeblendeter Gruppen fehlen für Mitarbeitende ganz (eine leere Zeile sähe nach
    „anwesend“ aus); „hidden_groups“ nennt diese Gruppen. Die eigene Zeile bleibt immer.
    """
    first, last = month_range(monat)
    boss = user.sees_all
    with db.conn() as c:
        users = c.execute("SELECT id, display_name FROM users WHERE active = 1 "
                          "ORDER BY display_name").fetchall()
        hidden_groups, hidden_ids = _calendar_hidden(c)
        if not boss:
            users = [u for u in users if u["id"] == user.id or u["id"] not in hidden_ids]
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
        substitutions = _calendar_substitutions(c, user, ids, first, last)
        people = _People(c)
        out_users = []
        for u in users:
            p = people(u["id"])
            subs: dict[str, list[dict]] = {}            # diese Person vertritt …
            covered_by: dict[str, list[str]] = {}       # diese Person wird vertreten von …
            for x in substitutions:
                for d, spans in x["days"].items():
                    text = "" if DAY in spans else fmt_spans(spans)
                    if x["user_id"] == u["id"]:
                        subs.setdefault(d.isoformat(), []).append(
                            {"name": x["absent_name"], "z": text, "s": x["s"]})
                    if x["absent_id"] == u["id"]:
                        covered_by.setdefault(d.isoformat(), []).append(
                            x["name"] + (f" ({text})" if text else ""))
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
                        "s": a["status"], "h": p.fraction(a, d) < 1,
                    }
                    if mine:   # eigene Einträge lassen sich im Kalender anklicken (Stornieren)
                        cells[d.isoformat()]["id"] = a["id"]
                    span = absence_span(a, d)
                    if span and span != DAY:
                        cells[d.isoformat()]["z"] = fmt_span(span)
            for ds, names in covered_by.items():
                if ds in cells:
                    cells[ds]["v"] = ", ".join(names)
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
            if not (boss or mine or workdays or cells or subs):
                continue
            out_users.append({"id": u["id"], "display_name": u["display_name"], "cells": cells,
                              "subs": subs, "workdays": workdays, "specials": special_cells})
        groups = _calendar_groups(c, user, [u["id"] for u in out_users])
    days = [{"date": d.isoformat(), "weekday": d.weekday(), "holiday": holiday_name(d),
             "special": (specials.get(d.isoformat()) or {}).get("name"),
             "special_factor": (specials.get(d.isoformat()) or {}).get("target_factor")}
            for d in iter_dates(first, last)]
    return {"month": monat, "days": days, "users": out_users, "groups": groups,
            "substitutions": [{"name": x["name"], "absent_name": x["absent_name"], "s": x["s"],
                               "when": fmt_day_gaps(x["days"])} for x in substitutions],
            "full": boss, "hidden_groups": hidden_groups}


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
