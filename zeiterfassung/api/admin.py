"""Verwaltung: Personen, Sollzeiten, Überstunden-Buchungen, Einstellungen.

Sondertage werden von den Partnern unter „Urlaub“ gepflegt (api/special_days.py)."""

from __future__ import annotations

import json
import unicodedata
from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator

from .. import audit
from ..db import DEFAULT_SETTINGS, Database
from ..deps import CurrentUser, admin, get_db
from ..security import generate_initial_password, hash_password
from ..timeutil import local_today, now_utc, to_db

router = APIRouter(prefix="/api/admin", tags=["Verwaltung"])

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


HM = r"^([01]\d|2[0-3]):[0-5]\d$"
DAY_LABELS = dict(zip(DAYS, ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]))


def _hm(s: str) -> int:
    return int(s[:2]) * 60 + int(s[3:])


def _fmt(m: int) -> str:
    return f"{m // 60}:{m % 60:02d}"


class FixedTime(BaseModel):
    """Feste Arbeitszeit an einem Wochentag, z. B. 08:00–16:00 mit 30 Min. Pause."""
    von: str = Field(..., pattern=HM)
    bis: str = Field(..., pattern=HM)
    pause: int = Field(0, ge=0, le=240)

    @model_validator(mode="after")
    def _check(self):
        if _hm(self.bis) <= _hm(self.von):
            raise ValueError("Bei festen Zeiten muss „bis“ nach „von“ liegen.")
        if self.pause >= _hm(self.bis) - _hm(self.von):
            raise ValueError("Die Pause ist länger als die feste Arbeitszeit.")
        return self

    @property
    def minutes(self) -> int:
        return _hm(self.bis) - _hm(self.von) - self.pause


class ScheduleIn(BaseModel):
    valid_from: date
    mon: int = Field(0, ge=0, le=720)
    tue: int = Field(0, ge=0, le=720)
    wed: int = Field(0, ge=0, le=720)
    thu: int = Field(0, ge=0, le=720)
    fri: int = Field(0, ge=0, le=720)
    sat: int = Field(0, ge=0, le=720)
    sun: int = Field(0, ge=0, le=720)
    vacation_days_per_year: float | None = Field(None, ge=0, le=60)
    note: str | None = None
    # Eingabe: Wochenarbeitszeit in Minuten. Abgerechnet wird je Woche (Ist gegen Soll); wann in
    # der Woche gearbeitet wird, ist egal. Die Verteilung auf Tage ist freiwillig; ohne sie wird
    # das Wochensoll rechnerisch auf Mo–Fr verteilt – nur damit Feiertage, Urlaub und Krankheit
    # das Wochensoll anteilig mindern (je Tag 1/5).
    weekly_minutes: int | None = Field(None, ge=0, le=60 * 60)
    # Freiwillig: feste Zeiten je Wochentag ("mon" … "sun"). Die Stunden dieser Tage ergeben
    # sich daraus (bis − von − Pause). Fehlt die Verteilung der übrigen Tage, wird der Rest der
    # Wochenstunden gleichmäßig auf die anderen Tage Mo–Fr verteilt.
    fixed_times: dict[str, FixedTime] | None = None

    @model_validator(mode="after")
    def _distribute(self):
        fixed = {k: v for k, v in (self.fixed_times or {}).items()}
        unknown = [k for k in fixed if k not in DAYS]
        if unknown:
            raise ValueError(f"Unbekannter Wochentag: {', '.join(unknown)}")
        self.fixed_times = fixed or None
        given = sum(getattr(self, d) for d in DAYS)
        for d, ft in fixed.items():
            cur = getattr(self, d)
            if cur and cur != ft.minutes:
                raise ValueError(f"{DAY_LABELS[d]}: Die festen Zeiten ergeben {_fmt(ft.minutes)} "
                                 f"Std., eingetragen sind {_fmt(cur)} Std.")
            setattr(self, d, ft.minutes)
        if self.weekly_minutes is None:
            return self
        days = sum(getattr(self, d) for d in DAYS)
        if given:                              # freiwillige Verteilung angegeben
            if days != self.weekly_minutes:
                raise ValueError("Die Stunden der einzelnen Tage ergeben nicht die "
                                 "Wochenarbeitszeit.")
            return self
        rest_days = [d for d in DAYS[:5] if d not in fixed]
        remaining = self.weekly_minutes - days
        if remaining < 0:
            raise ValueError(f"Die festen Zeiten ergeben {_fmt(days)} Std. – mehr als die "
                             f"Wochenarbeitszeit ({_fmt(self.weekly_minutes)} Std.).")
        if remaining and not rest_days:
            raise ValueError(f"Die festen Zeiten ergeben {_fmt(days)} Std., die Woche hat aber "
                             f"{_fmt(self.weekly_minutes)} Std. Bitte angleichen.")
        if not rest_days:
            return self
        base, rest = divmod(remaining, len(rest_days))
        for i, d in enumerate(rest_days):     # Restminuten auf die ersten Tage
            setattr(self, d, base + (1 if i < rest else 0))
        return self


USERNAME_PATTERN = r"^[A-Za-z0-9ÄÖÜäöüß._-]+$"


def _nfc_strip(v):
    # Mac/Handy-Tastaturen liefern „ü“ teils zerlegt (u + Trema): vor der
    # Prüfung auf die zusammengesetzte Form (NFC) bringen.
    if isinstance(v, str):
        return unicodedata.normalize("NFC", v.strip())
    return v


class UserCreate(BaseModel):
    # Buchstaben inkl. Umlaute und ß, Ziffern, Punkt, Unterstrich, Bindestrich.
    username: str = Field(..., min_length=2, max_length=50, pattern=USERNAME_PATTERN)
    display_name: str = Field(..., min_length=2, max_length=100)
    email: str | None = None
    personnel_number: str | None = None
    role: str = Field("employee", pattern="^(employee|partner)$")
    is_admin: bool = False
    entry_date: date | None = None
    tracking_start: date | None = None
    schedule: ScheduleIn | None = None
    # Gruppen (z. B. Empfang). Pflicht für Mitarbeitende, sobald es Gruppen gibt.
    group_ids: list[int] = []

    _normalize_username = field_validator("username", mode="before")(_nfc_strip)


class UserUpdate(BaseModel):
    # Leer/fehlend = Benutzername bleibt unverändert.
    username: str | None = Field(None, min_length=2, max_length=50, pattern=USERNAME_PATTERN)
    display_name: str = Field(..., min_length=2, max_length=100)
    email: str | None = None
    personnel_number: str | None = None
    role: str = Field(..., pattern="^(employee|partner)$")
    is_admin: bool
    active: bool
    entry_date: date | None = None
    exit_date: date | None = None
    tracking_start: date

    _normalize_username = field_validator("username", mode="before")(_nfc_strip)


class BookingIn(BaseModel):
    date: date
    minutes: int = Field(..., ge=-100000, le=100000)
    kind: str = Field(..., pattern="^(startsaldo|auszahlung|verfall|korrektur)$")
    reason: str = Field(..., min_length=3, max_length=500)


class SettingsIn(BaseModel):
    kanzlei_name: str = Field(..., min_length=1, max_length=100)
    standard_arbeitsbeginn: str = Field("08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    rechner_minuten_start: int = Field(1, ge=0, le=15)
    rechner_minuten_ende: int = Field(1, ge=0, le=15)
    pausen_automatisch_abziehen: bool
    # Verfall des Resturlaubs aus dem Vorjahr, "MM-TT" (z. B. "03-31"); leer = kein Verfall
    urlaub_verfall_stichtag: str = Field("03-31", pattern=r"^(\d{2}-\d{2})?$")
    # Mitarbeitende korrigieren eigene Zeiten nur so viele Werktage rückwirkend (0 = unbegrenzt)
    korrektur_werktage: int = Field(3, ge=0, le=60)


USER_FIELDS = ["id", "username", "display_name", "email", "personnel_number", "role", "is_admin",
               "active", "entry_date", "exit_date", "tracking_start", "must_change_password"]


def _user_dict(row) -> dict:
    d = {k: row[k] for k in USER_FIELDS}
    d["is_admin"] = bool(d["is_admin"])
    d["active"] = bool(d["active"])
    d["must_change_password"] = bool(d["must_change_password"])
    return d


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _insert_schedule(c, user_id: int, s: ScheduleIn, actor: CurrentUser) -> int:
    if c.execute("SELECT 1 FROM work_schedules WHERE user_id = ? AND valid_from = ?",
                 (user_id, s.valid_from.isoformat())).fetchone():
        raise HTTPException(409, "Für dieses Datum gibt es schon ein Sollzeit-Modell.")
    cur = c.execute(
        f"""INSERT INTO work_schedules (user_id, valid_from, {", ".join(DAYS)},
                vacation_days_per_year, note, created_at, created_by, fixed_times)
            VALUES (?, ?, {", ".join("?" * len(DAYS))}, ?, ?, ?, ?, ?)""",
        (user_id, s.valid_from.isoformat(), *[getattr(s, d) for d in DAYS],
         s.vacation_days_per_year, s.note, to_db(now_utc()), actor.id,
         json.dumps({k: v.model_dump() for k, v in s.fixed_times.items()})
         if s.fixed_times else None),
    )
    audit.log(c, actor_id=actor.id, target_user_id=user_id, entity="sollzeit",
              entity_id=cur.lastrowid, action="angelegt", new=s.model_dump(mode="json"))
    return cur.lastrowid


def _ensure_other_admin(c, user_id: int) -> None:
    n = c.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1 AND active = 1 AND id != ?",
                  (user_id,)).fetchone()[0]
    if n == 0:
        raise HTTPException(409, "Es muss mindestens eine aktive Person mit Verwaltungsrechten "
                                 "geben.")


# -------------------------------------------------------------------- Personen
@router.get("/users")
def list_users(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    today = local_today().isoformat()
    with db.conn() as c:
        rows = c.execute("SELECT * FROM users ORDER BY active DESC, display_name").fetchall()
        out = []
        for r in rows:
            d = _user_dict(r)
            s = c.execute("SELECT * FROM work_schedules WHERE user_id = ? AND valid_from <= ? "
                          "ORDER BY valid_from DESC LIMIT 1", (r["id"], today)).fetchone()
            d["weekly_minutes"] = sum(s[x] for x in DAYS) if s else None
            out.append(d)
    return out


@router.post("/users")
def create_user(data: UserCreate, user: CurrentUser = Depends(admin),
                db: Database = Depends(get_db)):
    pw = generate_initial_password()
    today = local_today()
    tracking = data.tracking_start or max(data.entry_date or today, today)
    with db.tx() as c:
        if c.execute("SELECT 1 FROM users WHERE username_key(username) = username_key(?)",
                     (data.username,)).fetchone():
            raise HTTPException(409, "Dieser Benutzername ist schon vergeben.")
        group_ids = sorted(set(data.group_ids))
        names = [r["name"] for r in c.execute(
            f"SELECT name FROM org_groups WHERE id IN ({','.join('?' * len(group_ids))}) ORDER BY name",
            group_ids)] if group_ids else []
        if len(names) != len(group_ids):
            raise HTTPException(400, "Unbekannte Gruppe.")
        # Annahme: Mitarbeitende müssen beim Anlegen mindestens einer Gruppe angehören
        # (sofern schon Gruppen angelegt sind); Partner nicht.
        if (data.role != "partner" and not group_ids
                and c.execute("SELECT 1 FROM org_groups").fetchone()):
            raise HTTPException(400, "Bitte mindestens eine Gruppe (Team) auswählen.")
        cur = c.execute(
            """INSERT INTO users (username, display_name, email, personnel_number, role, is_admin,
                   password_hash, must_change_password, entry_date, tracking_start, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)""",
            (data.username, data.display_name, data.email, data.personnel_number, data.role,
             int(data.is_admin), hash_password(pw), _iso(data.entry_date), tracking.isoformat(),
             to_db(now_utc())),
        )
        uid = cur.lastrowid
        row = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        for gid in group_ids:
            c.execute("INSERT INTO org_group_members (group_id, user_id) VALUES (?, ?)", (gid, uid))
        audit.log(c, actor_id=user.id, target_user_id=uid, entity="benutzer", entity_id=uid,
                  action="angelegt", new=_user_dict(row) | ({"gruppen": ", ".join(names)} if names else {}))
        if data.schedule:
            _insert_schedule(c, uid, data.schedule, user)
    return {"user": _user_dict(row), "initial_password": pw}


@router.put("/users/{user_id}")
def update_user(user_id: int, data: UserUpdate, user: CurrentUser = Depends(admin),
                db: Database = Depends(get_db)):
    with db.tx() as c:
        old = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Unbekannte Person.")
        if old["is_admin"] and (not data.is_admin or not data.active):
            _ensure_other_admin(c, user_id)
        # Alle Daten hängen an der internen Nummer (id), nicht am Namen: Zeiten,
        # Urlaub, Protokoll und angemeldete Geräte bleiben beim Umbenennen erhalten.
        username = data.username or old["username"]
        if c.execute("SELECT 1 FROM users WHERE username_key(username) = username_key(?) "
                     "AND id <> ?", (username, user_id)).fetchone():
            raise HTTPException(409, "Dieser Benutzername ist schon vergeben.")
        c.execute(
            """UPDATE users SET username = ?, display_name = ?, email = ?, personnel_number = ?, role = ?,
                   is_admin = ?, active = ?, entry_date = ?, exit_date = ?, tracking_start = ?
               WHERE id = ?""",
            (username, data.display_name, data.email, data.personnel_number, data.role,
             int(data.is_admin),
             int(data.active), _iso(data.entry_date), _iso(data.exit_date),
             data.tracking_start.isoformat(), user_id),
        )
        if not data.active:
            c.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        new = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if _user_dict(old) != _user_dict(new):
            audit.log(c, actor_id=user.id, target_user_id=user_id, entity="benutzer",
                      entity_id=user_id, action="geaendert", old=_user_dict(old),
                      new=_user_dict(new))
    return _user_dict(new)


@router.post("/users/{user_id}/password-reset")
def reset_password(user_id: int, user: CurrentUser = Depends(admin),
                   db: Database = Depends(get_db)):
    pw = generate_initial_password()
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        c.execute("UPDATE users SET password_hash = ?, must_change_password = 1, failed_logins = 0,"
                  " locked_until = NULL WHERE id = ?", (hash_password(pw), user_id))
        c.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        audit.log(c, actor_id=user.id, target_user_id=user_id, entity="benutzer",
                  entity_id=user_id, action="passwort_zurueckgesetzt")
    return {"initial_password": pw}


# ------------------------------------------------------------------- Sollzeiten
@router.get("/users/{user_id}/schedules")
def list_schedules(user_id: int, user: CurrentUser = Depends(admin),
                   db: Database = Depends(get_db)):
    with db.conn() as c:
        rows = c.execute("SELECT * FROM work_schedules WHERE user_id = ? ORDER BY valid_from DESC",
                         (user_id,)).fetchall()
    return [schedule_dict(r) for r in rows]


def schedule_dict(row) -> dict:
    d = dict(row)
    d["fixed_times"] = json.loads(d["fixed_times"]) if d.get("fixed_times") else None
    return d


@router.post("/users/{user_id}/schedules")
def add_schedule(user_id: int, data: ScheduleIn, user: CurrentUser = Depends(admin),
                 db: Database = Depends(get_db)):
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        sid = _insert_schedule(c, user_id, data, user)
    return {"id": sid}


def _locked_months(c, user_id: int, start: str, exclude_id: int) -> list[str]:
    """Abgeschlossene Monate, deren Sollzeit sich ändern würde: ab `start` bis zum nächsten
    Sollzeit-Modell der Person (ohne das bearbeitete)."""
    nxt = c.execute("SELECT MIN(valid_from) FROM work_schedules WHERE user_id = ? "
                    "AND valid_from > ? AND id != ?", (user_id, start, exclude_id)).fetchone()[0]
    return [r["month"] for r in c.execute(
        "SELECT month FROM period_locks WHERE month >= ? ORDER BY month", (start[:7],))
        if nxt is None or r["month"] + "-01" < nxt]


@router.put("/schedules/{schedule_id}")
def update_schedule(schedule_id: int, data: ScheduleIn, user: CurrentUser = Depends(admin),
                    db: Database = Depends(get_db)):
    """Sollzeit-Modell ändern (z. B. Tippfehler, andere Stunden, feste Zeiten).

    Die Änderung gilt für alle Tage ab „gültig ab“ bis zum nächsten Modell – auch für
    vergangene Tage; Überstundenkonto und Urlaubsanspruch werden neu berechnet. Wer erst ab
    einem späteren Datum anders arbeitet, legt stattdessen ein neues Modell an. Betrifft die
    Änderung einen abgeschlossenen Monat, wird sie abgelehnt. Protokolliert wird immer."""
    with db.tx() as c:
        old = c.execute("SELECT * FROM work_schedules WHERE id = ?", (schedule_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Nicht gefunden.")
        uid = old["user_id"]
        new_from = data.valid_from.isoformat()
        if c.execute("SELECT 1 FROM work_schedules WHERE user_id = ? AND valid_from = ? "
                     "AND id != ?", (uid, new_from, schedule_id)).fetchone():
            raise HTTPException(409, "Für dieses Datum gibt es schon ein Sollzeit-Modell.")
        locked = _locked_months(c, uid, min(old["valid_from"], new_from), schedule_id)
        if locked:
            raise HTTPException(409, "Die Änderung würde abgeschlossene Monate betreffen "
                                     f"({', '.join(locked)}). Bitte stattdessen ein neues Modell "
                                     "ab einem späteren Datum anlegen.")
        c.execute(
            f"""UPDATE work_schedules SET valid_from = ?, {", ".join(f"{d} = ?" for d in DAYS)},
                    vacation_days_per_year = ?, note = ?, fixed_times = ? WHERE id = ?""",
            (new_from, *[getattr(data, d) for d in DAYS], data.vacation_days_per_year,
             data.note, json.dumps({k: v.model_dump() for k, v in data.fixed_times.items()})
             if data.fixed_times else None, schedule_id))
        new = c.execute("SELECT * FROM work_schedules WHERE id = ?", (schedule_id,)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=uid, entity="sollzeit",
                  entity_id=schedule_id, action="geaendert", old=schedule_dict(old),
                  new=schedule_dict(new))
    return schedule_dict(new)


@router.delete("/schedules/{schedule_id}")
def delete_schedule(schedule_id: int, user: CurrentUser = Depends(admin),
                    db: Database = Depends(get_db)):
    with db.tx() as c:
        old = c.execute("SELECT * FROM work_schedules WHERE id = ?", (schedule_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Nicht gefunden.")
        locked = _locked_months(c, old["user_id"], old["valid_from"], schedule_id)
        if locked:
            raise HTTPException(409, "Das Modell gilt für abgeschlossene Monate "
                                     f"({', '.join(locked)}) und kann nicht entfernt werden.")
        c.execute("DELETE FROM work_schedules WHERE id = ?", (schedule_id,))
        audit.log(c, actor_id=user.id, target_user_id=old["user_id"], entity="sollzeit",
                  entity_id=schedule_id, action="geloescht", old=dict(old))
    return {"ok": True}


# ------------------------------------------------------------ Überstundenkonto
@router.get("/users/{user_id}/bookings")
def list_bookings(user_id: int, user: CurrentUser = Depends(admin),
                  db: Database = Depends(get_db)):
    with db.conn() as c:
        rows = c.execute("SELECT * FROM overtime_bookings WHERE user_id = ? ORDER BY date DESC",
                         (user_id,)).fetchall()
    return [dict(r) for r in rows]


@router.post("/users/{user_id}/bookings")
def add_booking(user_id: int, data: BookingIn, user: CurrentUser = Depends(admin),
                db: Database = Depends(get_db)):
    with db.tx() as c:
        if not c.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
            raise HTTPException(404, "Unbekannte Person.")
        cur = c.execute(
            """INSERT INTO overtime_bookings (user_id, date, minutes, kind, reason, created_at,
                                              created_by) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (user_id, data.date.isoformat(), data.minutes, data.kind, data.reason,
             to_db(now_utc()), user.id),
        )
        audit.log(c, actor_id=user.id, target_user_id=user_id, entity="ueberstundenbuchung",
                  entity_id=cur.lastrowid, action="angelegt", new=data.model_dump(mode="json"),
                  reason=data.reason)
    return {"id": cur.lastrowid}


# ---------------------------------------------------------------- Einstellungen
@router.get("/settings")
def get_settings(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        s = {r["key"]: r["value"] for r in c.execute("SELECT * FROM settings")}
    return {"kanzlei_name": s.get("kanzlei_name", DEFAULT_SETTINGS["kanzlei_name"]),
            "standard_arbeitsbeginn": s.get("standard_arbeitsbeginn", "08:00"),
            "rechner_minuten_start": int(s.get("rechner_minuten_start", "1")),
            "rechner_minuten_ende": int(s.get("rechner_minuten_ende", "1")),
            "pausen_automatisch_abziehen": s.get("pausen_automatisch_abziehen") == "1",
            "urlaub_verfall_stichtag": s.get("urlaub_verfall_stichtag",
                                             DEFAULT_SETTINGS["urlaub_verfall_stichtag"]),
            "korrektur_werktage": int(s.get("korrektur_werktage",
                                            DEFAULT_SETTINGS["korrektur_werktage"]))}


@router.put("/settings")
def put_settings(data: SettingsIn, user: CurrentUser = Depends(admin),
                 db: Database = Depends(get_db)):
    if data.urlaub_verfall_stichtag:
        try:
            date.fromisoformat(f"2024-{data.urlaub_verfall_stichtag}")   # Schaltjahr: 29.02. erlaubt
        except ValueError:
            raise HTTPException(400, "Bitte den Stichtag als gültiges Datum (MM-TT) angeben.")
        if data.urlaub_verfall_stichtag == "02-29":
            raise HTTPException(400, "Der 29.02. ist als Stichtag nicht möglich.")
    new = {"kanzlei_name": data.kanzlei_name,
           "standard_arbeitsbeginn": data.standard_arbeitsbeginn,
           "rechner_minuten_start": str(data.rechner_minuten_start),
           "rechner_minuten_ende": str(data.rechner_minuten_ende),
           "pausen_automatisch_abziehen": "1" if data.pausen_automatisch_abziehen else "0",
           "urlaub_verfall_stichtag": data.urlaub_verfall_stichtag,
           "korrektur_werktage": str(data.korrektur_werktage)}
    with db.tx() as c:
        old = {r["key"]: r["value"] for r in c.execute("SELECT * FROM settings")}
        for k, v in new.items():
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
        changed_old = {k: old.get(k) for k in new if old.get(k) != new[k]}
        if changed_old:
            audit.log(c, actor_id=user.id, target_user_id=None, entity="einstellungen",
                      entity_id=None, action="geaendert", old=changed_old,
                      new={k: new[k] for k in changed_old})
    return {"ok": True}
