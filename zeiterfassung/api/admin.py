"""Verwaltung: Personen, Sollzeiten, Überstunden-Buchungen, Einstellungen.

Sondertage werden von den Partnern unter „Urlaub“ gepflegt (api/special_days.py)."""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator, model_validator

from .. import audit
from ..calc import Calculator, first_entry_date
from ..db import AUDIT_TRIGGERS, DEFAULT_SETTINGS, Database
from ..deps import CurrentUser, admin, get_db, partner
from ..langtag import drop_stale_swaps, group_ids, sync_gaps
from ..notify import notify, partner_ids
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
    # sich daraus (bis − von − Pause). Die Wochenstunden sind dann immer die Summe der Tage
    # (feste Zeiten plus ausdrücklich angegebene Stunden anderer Tage); weekly_minutes darf
    # fehlen und wird bei Abweichung abgelehnt (Wunsch Alexander 30.12.2026).
    fixed_times: dict[str, FixedTime] | None = None
    # Freiwillig: feste Arbeitstage ("mon" … "sun"), auf die sich die Wochenstunden frei
    # verteilen (z. B. Mo/Di/Do, zusammen 18 Std.). Abgerechnet wird weiter je Woche; die
    # Wochenstunden werden rechnerisch gleichmäßig auf diese Tage verteilt, damit Feiertage,
    # Urlaub und Krankheit an einem Arbeitstag das Wochensoll anteilig mindern (an anderen
    # Tagen gar nicht). Nicht zusammen mit einer eigenen Stundenverteilung je Tag.
    workdays: list[str] | None = None

    @model_validator(mode="after")
    def _distribute(self):
        fixed = {k: v for k, v in (self.fixed_times or {}).items()}
        unknown = [k for k in fixed if k not in DAYS]
        if unknown:
            raise ValueError(f"Unbekannter Wochentag: {', '.join(unknown)}")
        self.fixed_times = fixed or None
        given = sum(getattr(self, d) for d in DAYS)
        if self.workdays is not None:
            wd = set(self.workdays)
            unknown = [k for k in wd if k not in DAYS]
            if unknown:
                raise ValueError(f"Unbekannter Wochentag: {', '.join(unknown)}")
            if not wd:
                self.workdays = None
            else:
                if fixed:
                    raise ValueError("Bitte entweder feste Arbeitstage (Stunden frei verteilt) "
                                     "oder feste Arbeitszeiten eintragen – nicht beides.")
                if given:
                    raise ValueError("Bei festen Arbeitstagen werden die Wochenstunden frei "
                                     "verteilt – bitte keine Stunden je Tag eintragen.")
                if self.weekly_minutes is None:
                    raise ValueError("Bitte die wöchentliche Arbeitszeit angeben.")
                self.workdays = [k for k in DAYS if k in wd]
        for d, ft in fixed.items():
            cur = getattr(self, d)
            if cur and cur != ft.minutes:
                raise ValueError(f"{DAY_LABELS[d]}: Die festen Zeiten ergeben {_fmt(ft.minutes)} "
                                 f"Std., eingetragen sind {_fmt(cur)} Std.")
            setattr(self, d, ft.minutes)
        if self.weekly_minutes is None:
            return self
        days = sum(getattr(self, d) for d in DAYS)
        if given or fixed:                     # Stunden je Tag angegeben: Woche = Summe
            if days != self.weekly_minutes:
                raise ValueError(f"Die eingetragenen Tage ergeben {_fmt(days)} Std., angegeben "
                                 f"sind {_fmt(self.weekly_minutes)} Std. pro Woche. Bitte die "
                                 "Seite neu laden; die Wochenstunden werden dann berechnet.")
            return self
        pool = self.workdays or DAYS[:5]
        base, rest = divmod(self.weekly_minutes, len(pool))
        for i, d in enumerate(pool):           # Restminuten auf die ersten Tage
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
    email_extra: str | None = Field(None, max_length=1000)   # weitere Absender für Krankmeldungen
    personnel_number: str | None = None
    role: str = Field("employee", pattern="^(employee|partner)$")
    is_admin: bool = False
    entry_date: date | None = None
    tracking_start: date | None = None
    # Überstundenkonto ab der ersten Zeiteintragung; ohne Angabe: ja, wenn kein Stichtag kommt
    tracking_auto: bool | None = None
    schedule: ScheduleIn | None = None
    # Gruppen (z. B. Empfang). Pflicht für Mitarbeitende, sobald es Gruppen gibt.
    group_ids: list[int] = []

    _normalize_username = field_validator("username", mode="before")(_nfc_strip)


class UserUpdate(BaseModel):
    # Leer/fehlend = Benutzername bleibt unverändert.
    username: str | None = Field(None, min_length=2, max_length=50, pattern=USERNAME_PATTERN)
    display_name: str = Field(..., min_length=2, max_length=100)
    email: str | None = None
    email_extra: str | None = Field(None, max_length=1000)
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


USER_FIELDS = ["id", "username", "display_name", "email", "email_extra", "personnel_number", "role", "is_admin",
               "active", "entry_date", "exit_date", "tracking_start", "tracking_auto", "must_change_password",
               "deleted_at"]


def _user_dict(row) -> dict:
    d = {k: row[k] for k in USER_FIELDS}
    d["is_admin"] = bool(d["is_admin"])
    d["active"] = bool(d["active"])
    d["tracking_auto"] = bool(d["tracking_auto"])
    d["must_change_password"] = bool(d["must_change_password"])
    return d


def _clean_addresses(raw: str | None) -> str | None:
    """Weitere E-Mail-Adressen: eine je Zeile, klein geschrieben, ohne Doppelte."""
    out: list[str] = []
    for a in re.split(r"[\s,;]+", raw or ""):
        a = a.strip().lower()
        if not a:
            continue
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", a):
            raise HTTPException(400, f"„{a}“ ist keine gültige E-Mail-Adresse.")
        if a not in out:
            out.append(a)
    return "\n".join(out) or None


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _insert_schedule(c, user_id: int, s: ScheduleIn, actor: CurrentUser) -> int:
    if c.execute("SELECT 1 FROM work_schedules WHERE user_id = ? AND valid_from = ?",
                 (user_id, s.valid_from.isoformat())).fetchone():
        raise HTTPException(409, "Für dieses Datum gibt es schon ein Sollzeit-Modell.")
    cur = c.execute(
        f"""INSERT INTO work_schedules (user_id, valid_from, {", ".join(DAYS)},
                vacation_days_per_year, note, created_at, created_by, fixed_times, workdays,
                hours_from_days)
            VALUES (?, ?, {", ".join("?" * len(DAYS))}, ?, ?, ?, ?, ?, ?, 1)""",
        (user_id, s.valid_from.isoformat(), *[getattr(s, d) for d in DAYS],
         s.vacation_days_per_year, s.note, to_db(now_utc()), actor.id,
         json.dumps({k: v.model_dump() for k, v in s.fixed_times.items()})
         if s.fixed_times else None,
         json.dumps(s.workdays) if s.workdays else None),
    )
    audit.log(c, actor_id=actor.id, target_user_id=user_id, entity="sollzeit",
              entity_id=cur.lastrowid, action="angelegt", new=s.model_dump(mode="json"))
    return cur.lastrowid


def _check_username_free(c, username: str, except_id: int = 0) -> None:
    row = c.execute("SELECT deleted_at FROM users WHERE username_key(username) = username_key(?) "
                    "AND id <> ?", (username, except_id)).fetchone()
    if row is None:
        return
    if row["deleted_at"]:
        raise HTTPException(409, "Dieser Benutzername gehört einer gelöschten Person. Kommt sie "
                                 "zurück, bitte unter „Gelöschte Personen“ wiederherstellen; "
                                 "sonst einen anderen Benutzernamen wählen.")
    raise HTTPException(409, "Dieser Benutzername ist schon vergeben.")


def _ensure_other_admin(c, user_id: int) -> None:
    n = c.execute("SELECT COUNT(*) FROM users WHERE is_admin = 1 AND active = 1 AND id != ?",
                  (user_id,)).fetchone()[0]
    if n == 0:
        raise HTTPException(409, "Es muss mindestens eine aktive Person mit Verwaltungsrechten "
                                 "geben.")


def _check_partner_access(c, actor: CurrentUser, target_id: int | None) -> bool:
    """Wer Partnerrechte vergibt oder das Passwort eines Partners zurücksetzt, kann sich damit
    Zugang zum Änderungsprotokoll verschaffen. Das dürfen deshalb nur Partner. Ausnahme: Es gibt
    (noch) keinen anderen aktiven Partner mit Verwaltungsrecht, der es tun könnte, z. B. bei der
    Einrichtung – dann geht es, und alle Partner werden benachrichtigt (Ergebnis True)."""
    if actor.is_partner:
        return False
    if c.execute("SELECT 1 FROM users WHERE role = 'partner' AND is_admin = 1 AND active = 1 "
                 "AND must_change_password = 0 AND id != ?", (target_id or -1,)).fetchone():
        raise HTTPException(403, "Partnerrechte vergeben und Passwörter von Partnern zurücksetzen "
                                 "kann nur ein Partner mit Verwaltungsrecht.")
    return True


def _tell_partners(c, actor: CurrentUser, target_id: int, title: str) -> None:
    notify(c, [p for p in partner_ids(c) if p not in (actor.id, target_id)],
           kind="partnerkonto", title=title, body="Details stehen im Änderungsprotokoll.",
           link="#/protokoll")


# -------------------------------------------------------------------- Personen
@router.get("/users")
def list_users(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    today = local_today().isoformat()
    with db.conn() as c:
        rows = c.execute("SELECT * FROM users ORDER BY active DESC, display_name").fetchall()
        groups: dict[int, list[dict]] = {}
        for g in c.execute("""SELECT m.user_id, g.id, g.name FROM org_group_members m
                              JOIN org_groups g ON g.id = m.group_id ORDER BY g.name"""):
            groups.setdefault(g["user_id"], []).append({"id": g["id"], "name": g["name"]})
        saldo = {r["user_id"]: r["m"] for r in c.execute(
            "SELECT user_id, SUM(minutes) AS m FROM overtime_bookings WHERE kind = 'startsaldo' "
            "GROUP BY user_id")}
        out = []
        for r in rows:
            d = _user_dict(r)
            s = c.execute("SELECT * FROM work_schedules WHERE user_id = ? AND valid_from <= ? "
                          "ORDER BY valid_from DESC LIMIT 1", (r["id"], today)).fetchone()
            d["weekly_minutes"] = sum(s[x] for x in DAYS) if s else None
            d["weekly_check"] = bool(s and rest_auto(s))
            # Auszubildende: Wochenstunden aus dem Ausbildungsplan, solange er gilt
            calc = Calculator(c, r["id"])
            d["ausbildungsplan"] = calc.plan_day(local_today()) is not None
            if d["ausbildungsplan"]:
                plan = calc.schedule_for(local_today())
                d["weekly_minutes"] = sum(plan[x] for x in DAYS)
                d["weekly_check"] = False
            d["groups"] = groups.get(r["id"], [])
            d["startsaldo"] = saldo.get(r["id"])
            d["first_entry"] = _iso(first_entry_date(c, r["id"]))
            out.append(d)
    return out


@router.post("/users")
def create_user(data: UserCreate, user: CurrentUser = Depends(admin),
                db: Database = Depends(get_db)):
    pw = generate_initial_password()
    today = local_today()
    tracking = data.tracking_start or max(data.entry_date or today, today)
    auto = data.tracking_start is None if data.tracking_auto is None else data.tracking_auto
    with db.tx() as c:
        tell = data.role == "partner" and _check_partner_access(c, user, None)
        _check_username_free(c, data.username)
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
                   password_hash, must_change_password, entry_date, tracking_start,
                   tracking_auto, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
            (data.username, data.display_name, data.email, data.personnel_number, data.role,
             int(data.is_admin), hash_password(pw), _iso(data.entry_date), tracking.isoformat(),
             int(auto), to_db(now_utc())),
        )
        uid = cur.lastrowid
        if data.email_extra:
            c.execute("UPDATE users SET email_extra = ? WHERE id = ?",
                      (_clean_addresses(data.email_extra), uid))
        row = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
        for gid in group_ids:
            c.execute("INSERT INTO org_group_members (group_id, user_id) VALUES (?, ?)", (gid, uid))
        audit.log(c, actor_id=user.id, target_user_id=uid, entity="benutzer", entity_id=uid,
                  action="angelegt", new=_user_dict(row) | ({"gruppen": ", ".join(names)} if names else {}))
        if data.schedule:
            _insert_schedule(c, uid, data.schedule, user)
        if tell:
            _tell_partners(c, user, uid, f"{user.display_name} hat ein Partnerkonto angelegt: "
                                         f"{data.display_name}")
    return {"user": _user_dict(row), "initial_password": pw}


@router.put("/users/{user_id}")
def update_user(user_id: int, data: UserUpdate, user: CurrentUser = Depends(admin),
                db: Database = Depends(get_db)):
    with db.tx() as c:
        old = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Unbekannte Person.")
        if old["deleted_at"]:
            raise HTTPException(409, "Diese Person ist gelöscht. Bitte zuerst wiederherstellen.")
        if old["is_admin"] and (not data.is_admin or not data.active):
            _ensure_other_admin(c, user_id)
        tell = (data.role == "partner" and old["role"] != "partner"
                and _check_partner_access(c, user, user_id))
        # Alle Daten hängen an der internen Nummer (id), nicht am Namen: Zeiten,
        # Urlaub, Protokoll und angemeldete Geräte bleiben beim Umbenennen erhalten.
        username = data.username or old["username"]
        _check_username_free(c, username, user_id)
        c.execute(
            """UPDATE users SET username = ?, display_name = ?, email = ?, personnel_number = ?, role = ?,
                   is_admin = ?, active = ?, entry_date = ?, exit_date = ?, tracking_start = ?
               WHERE id = ?""",
            (username, data.display_name, data.email, data.personnel_number, data.role,
             int(data.is_admin),
             int(data.active), _iso(data.entry_date), _iso(data.exit_date),
             data.tracking_start.isoformat(), user_id),
        )
        if "email_extra" in data.model_fields_set:
            c.execute("UPDATE users SET email_extra = ? WHERE id = ?",
                      (_clean_addresses(data.email_extra), user_id))
        if not data.active:
            c.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        new = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if _user_dict(old) != _user_dict(new):
            audit.log(c, actor_id=user.id, target_user_id=user_id, entity="benutzer",
                      entity_id=user_id, action="geaendert", old=_user_dict(old),
                      new=_user_dict(new))
        if tell:
            _tell_partners(c, user, user_id, f"{user.display_name} hat Partnerrechte vergeben an "
                                             f"{data.display_name}")
    return _user_dict(new)


@router.post("/users/{user_id}/password-reset")
def reset_password(user_id: int, user: CurrentUser = Depends(admin),
                   db: Database = Depends(get_db)):
    pw = generate_initial_password()
    with db.tx() as c:
        target = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if target is None:
            raise HTTPException(404, "Unbekannte Person.")
        tell = target["role"] == "partner" and _check_partner_access(c, user, user_id)
        c.execute("UPDATE users SET password_hash = ?, must_change_password = 1, failed_logins = 0,"
                  " locked_until = NULL WHERE id = ?", (hash_password(pw), user_id))
        c.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        audit.log(c, actor_id=user.id, target_user_id=user_id, entity="benutzer",
                  entity_id=user_id, action="passwort_zurueckgesetzt")
        if tell:
            _tell_partners(c, user, user_id, f"{user.display_name} hat das Passwort von "
                                             f"{target['display_name']} zurückgesetzt")
    return {"initial_password": pw}


class ConfirmIn(BaseModel):
    confirm: str


@router.post("/users/{user_id}/delete")
def delete_user(user_id: int, data: ConfirmIn, user: CurrentUser = Depends(admin),
                db: Database = Depends(get_db)):
    """Person löschen.

    Die Person verschwindet aus allen Listen, Gruppen und Auswertungen und kann sich nicht mehr
    anmelden (auch nicht im Tray-Programm). Ihre Zeiten, Abwesenheiten und Protokolleinträge
    bleiben gespeichert – Arbeitszeit- und Lohnunterlagen unterliegen Aufbewahrungsfristen.
    Offene Anträge werden zurückgenommen. Eine versehentliche Löschung lässt sich unter
    „Gelöschte Personen“ rückgängig machen."""
    if data.confirm.strip().upper() != "LÖSCHEN":
        raise HTTPException(400, "Bitte zur Bestätigung LÖSCHEN eintippen.")
    if user_id == user.id:
        raise HTTPException(409, "Das eigene Konto kann nicht gelöscht werden.")
    now = to_db(now_utc())
    with db.tx() as c:
        old = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Unbekannte Person.")
        if old["deleted_at"]:
            raise HTTPException(409, "Diese Person ist bereits gelöscht.")
        if old["is_admin"] and old["active"]:
            _ensure_other_admin(c, user_id)
        if c.execute("SELECT 1 FROM time_entries WHERE user_id = ? AND end_utc IS NULL "
                     "AND deleted_at IS NULL", (user_id,)).fetchone():
            raise HTTPException(409, f"{old['display_name']} ist gerade eingestempelt. Bitte "
                                     "zuerst das Ende eintragen.")
        groups = [r["name"] for r in c.execute(
            """SELECT g.name FROM org_group_members m JOIN org_groups g ON g.id = m.group_id
               WHERE m.user_id = ? ORDER BY g.name""", (user_id,))]
        c.execute("DELETE FROM org_group_members WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        # Offene eigene Anträge zurücknehmen
        open_abs = c.execute("SELECT id FROM absences WHERE user_id = ? AND status = 'beantragt'",
                             (user_id,)).fetchall()
        c.execute("UPDATE absences SET status = 'storniert', decided_at = ?, decided_by = ?, "
                  "decision_note = 'Person gelöscht' WHERE user_id = ? AND status = 'beantragt'",
                  (now, user.id, user_id))
        open_corr = c.execute("SELECT COUNT(*) FROM correction_requests WHERE user_id = ? "
                              "AND status = 'beantragt'", (user_id,)).fetchone()[0]
        c.execute("UPDATE correction_requests SET status = 'zurueckgezogen', decided_at = ?, "
                  "decided_by = ?, decision_note = 'Person gelöscht' WHERE user_id = ? "
                  "AND status = 'beantragt'", (now, user.id, user_id))
        # Offene Vertretungsanfragen an diese Person: aus der Auswahl nehmen
        c.execute("DELETE FROM org_group_support_users WHERE user_id = ?", (user_id,))
        c.execute("DELETE FROM user_substitutes WHERE user_id = ? OR substitute_id = ?",
                  (user_id, user_id))
        c.execute("UPDATE users SET needs_substitute = 0 WHERE id = ?", (user_id,))
        touched: dict[int, sqlite3.Row] = {}
        for sl in c.execute("""SELECT s.id, s.pool, a.id AS absence_id, a.user_id,
                                      a.start_date, a.end_date
                               FROM absence_sub_slots s JOIN absences a ON a.id = s.absence_id
                               WHERE a.status = 'beantragt' AND s.status = 'offen'""").fetchall():
            pool = json.loads(sl["pool"] or "[]")
            if user_id not in pool:
                continue
            pool = [u for u in pool if u != user_id]
            if pool:
                c.execute("UPDATE absence_sub_slots SET pool = ?, team = ?, user_id = ? WHERE id = ?",
                          (json.dumps(pool), int(len(pool) > 1),
                           pool[0] if len(pool) == 1 else None, sl["id"]))
            else:
                c.execute("UPDATE absence_sub_slots SET status = 'abgelehnt', pool = '[]', "
                          "user_id = NULL, at = ?, note = 'Person gelöscht' WHERE id = ?",
                          (now, sl["id"]))
                touched[sl["absence_id"]] = sl
        for aid, a in touched.items():
            st = {r[0] for r in c.execute("SELECT status FROM absence_sub_slots WHERE absence_id = ?",
                                          (aid,))}
            c.execute("UPDATE absences SET sub_status = ? WHERE id = ?",
                      ("offen" if "offen" in st else "abgelehnt", aid))
            notify(c, [a["user_id"]], kind="vertretung_abgelehnt",
                   title=f"{old['display_name']} kann Sie nicht mehr vertreten "
                         f"({a['start_date']} – {a['end_date']})",
                   body="Die Person wurde gelöscht. Bitte eine andere Vertretung anfragen.",
                   link="#/urlaub")
        c.execute("UPDATE users SET active = 0, deleted_at = ?, deleted_by = ? WHERE id = ?",
                  (now, user.id, user_id))
        # Lange Tage der Person: offene Tauschanfragen schließen
        for gid in group_ids(c):
            drop_stale_swaps(c, gid)
        sync_gaps(c)
        new = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=user_id, entity="benutzer",
                  entity_id=user_id, action="geloescht",
                  old=_user_dict(old) | ({"gruppen": ", ".join(groups)} if groups else {}),
                  new={"offene_antraege_zurueckgenommen": len(open_abs) + open_corr},
                  reason="Person gelöscht; Zeiten und Abwesenheiten bleiben gespeichert")
    return _user_dict(new)


@router.post("/users/{user_id}/restore")
def restore_user(user_id: int, user: CurrentUser = Depends(admin),
                 db: Database = Depends(get_db)):
    """Gelöschte Person zurückholen. Sie bleibt inaktiv, bis sie wieder auf aktiv gesetzt wird;
    Gruppen müssen neu zugeordnet werden."""
    with db.tx() as c:
        old = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if old is None:
            raise HTTPException(404, "Unbekannte Person.")
        if not old["deleted_at"]:
            raise HTTPException(409, "Diese Person ist nicht gelöscht.")
        c.execute("UPDATE users SET deleted_at = NULL, deleted_by = NULL WHERE id = ?", (user_id,))
        new = c.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        audit.log(c, actor_id=user.id, target_user_id=user_id, entity="benutzer",
                  entity_id=user_id, action="wiederhergestellt", old=_user_dict(old),
                  new=_user_dict(new))
    return _user_dict(new)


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
    d["workdays"] = json.loads(d["workdays"]) if d.get("workdays") else None
    d["rest_auto"] = rest_auto(row)
    d.pop("hours_from_days", None)
    return d


def rest_auto(row) -> int:
    """Minuten pro Woche, die bis 0.2.76 bei festen Zeiten von selbst auf die übrigen Tage
    verteilt wurden, weil die Wochenstunden höher angegeben waren (0 = keine Abweichung). Seit
    0.2.77 sind die Wochenstunden die Summe der Tage; alte Modelle bleiben bis zum nächsten
    Speichern unverändert, damit sich Überstundenkonten nicht unbemerkt ändern."""
    if row["hours_from_days"] or not row["fixed_times"]:
        return 0
    fixed = json.loads(row["fixed_times"])
    pool = [d for d in (json.loads(row["workdays"]) if row["workdays"] else DAYS[:5])
            if d not in fixed]
    rest = sum(row[d] for d in DAYS if d not in fixed)
    if not fixed or not pool or not rest:
        return 0
    base, extra = divmod(rest, len(pool))
    even = {d: base + (1 if i < extra else 0) for i, d in enumerate(pool)}
    return rest if all(row[d] == even.get(d, 0) for d in DAYS if d not in fixed) else 0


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
                    vacation_days_per_year = ?, note = ?, fixed_times = ?, workdays = ?,
                    hours_from_days = 1
                WHERE id = ?""",
            (new_from, *[getattr(data, d) for d in DAYS], data.vacation_days_per_year,
             data.note, json.dumps({k: v.model_dump() for k, v in data.fixed_times.items()})
             if data.fixed_times else None,
             json.dumps(data.workdays) if data.workdays else None, schedule_id))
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


class StartsaldoIn(BaseModel):
    """Überstundenkonto ab Stichtag: Ab diesem Tag rechnet das Programm, der Saldo davor
    (z. B. aus der bisherigen Liste) wird als Startsaldo übernommen. Mit `auto` beginnt das
    Konto stattdessen am Tag der ersten Zeiteintragung."""
    stichtag: date | None = None
    auto: bool = False
    minutes: int = Field(..., ge=-100000, le=100000)
    reason: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def _need_start(self):
        if not self.auto and self.stichtag is None:
            raise ValueError("Bitte einen Stichtag angeben oder „automatisch“ wählen.")
        return self


class StartsaldoRow(StartsaldoIn):
    user_id: int


def _set_startsaldo(c, uid: int, data: StartsaldoIn, actor: CurrentUser) -> bool:
    """Setzt Erfassungsbeginn und Startsaldo. Gibt zurück, ob sich etwas geändert hat."""
    u = c.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if u is None or u["deleted_at"]:
        raise HTTPException(404, "Unbekannte Person.")
    old_rows = c.execute("SELECT * FROM overtime_bookings WHERE user_id = ? AND kind = 'startsaldo'"
                         " ORDER BY date", (uid,)).fetchall()
    first_day = _iso(first_entry_date(c, uid))
    old_auto = bool(u["tracking_auto"])
    # Ohne Eintragung hat ein automatisches Konto noch nicht begonnen: heute als Buchungsdatum
    new_from = (first_day or local_today().isoformat()) if data.auto else data.stichtag.isoformat()
    old_from = (first_day or new_from) if old_auto else u["tracking_start"]
    old_minutes = sum(r["minutes"] for r in old_rows)
    if data.auto and old_auto and old_minutes == data.minutes:
        return False
    if (not data.auto and not old_auto and u["tracking_start"] == new_from and old_minutes == data.minutes
            and all(r["date"] == new_from for r in old_rows) and len(old_rows) <= 1):
        return False
    first = min([old_from, new_from] + [r["date"] for r in old_rows])
    locked = [r["month"] for r in c.execute(
        "SELECT month FROM period_locks WHERE month >= ? ORDER BY month", (first[:7],))]
    if locked:
        raise HTTPException(409, f"{u['display_name']}: Das würde abgeschlossene Monate ändern "
                                 f"({', '.join(locked)}). Bitte stattdessen eine Korrektur buchen.")
    c.execute("DELETE FROM overtime_bookings WHERE user_id = ? AND kind = 'startsaldo'", (uid,))
    reason = (data.reason or "").strip() or "Übernahme Überstundenkonto bei Einführung"
    if data.minutes:
        c.execute("""INSERT INTO overtime_bookings (user_id, date, minutes, kind, reason,
                         created_at, created_by) VALUES (?, ?, ?, 'startsaldo', ?, ?, ?)""",
                  (uid, new_from, data.minutes, reason, to_db(now_utc()), actor.id))
    if data.auto:       # tracking_start bleibt: Beginn der Programmnutzung fürs Urlaubskonto
        c.execute("UPDATE users SET tracking_auto = 1 WHERE id = ?", (uid,))
    else:
        c.execute("UPDATE users SET tracking_start = ?, tracking_auto = 0 WHERE id = ?",
                  (new_from, uid))

    def ab(auto: bool, day: str) -> str:
        if not auto:
            return day
        tag = f"{date.fromisoformat(first_day):%d.%m.%Y}" if first_day else "noch keine"
        return f"automatisch (erste Eintragung: {tag})"
    audit.log(c, actor_id=actor.id, target_user_id=uid, entity="ueberstundenkonto",
              entity_id=uid, action="startsaldo_gesetzt",
              old={"ab": ab(old_auto, old_from), "startsaldo_minuten": old_minutes},
              new={"ab": ab(data.auto, new_from), "startsaldo_minuten": data.minutes}, reason=reason)
    return True


@router.put("/users/{user_id}/startsaldo")
def put_startsaldo(user_id: int, data: StartsaldoIn, user: CurrentUser = Depends(admin),
                   db: Database = Depends(get_db)):
    """Überstundenkonto ab Stichtag mit übernommenem Saldo. Ersetzt einen früheren Startsaldo;
    Tage vor dem Stichtag zählen nicht mehr. Protokolliert mit altem und neuem Stand."""
    with db.tx() as c:
        changed = _set_startsaldo(c, user_id, data, user)
    return {"changed": changed}


@router.put("/startsalden")
def put_startsalden(rows: list[StartsaldoRow], user: CurrentUser = Depends(admin),
                    db: Database = Depends(get_db)):
    """Startsalden für mehrere Personen auf einmal (alles oder nichts)."""
    with db.tx() as c:
        n = sum(_set_startsaldo(c, r.user_id, r, user) for r in rows)
    return {"changed": n}


# --------------------------------------------------------------- Testdaten löschen
# Reihenfolge wegen Fremdschlüsseln: abhängige Tabellen zuerst.
# Werte: Bezeichnung im Änderungsprotokoll.
MOVEMENT_TABLES = {"notifications": "benachrichtigungen", "correction_requests": "korrekturantraege",
                   "absence_sub_slots": "vertretungen",
                   # vor absences: sick_mails verweist auf Abwesenheiten
                   "sick_mails": "krankmeldungs_mails", "payroll_reports": "lohnmeldungen",
                   "absences": "abwesenheiten", "long_day_swaps": "tauschanfragen",
                   "long_day_overrides": "umbesetzte_lange_tage",
                   "long_day_gap_notices": "gemeldete_luecken",
                   "day_breaks": "pausen_ohne_uhrzeit",
                   "time_entries": "zeiteintraege", "vacation_expiry_notices": "resturlaub_hinweise",
                   "export_runs": "exporte", "period_locks": "monatsabschluesse"}
START_TABLES = {"overtime_bookings": "ueberstunden_buchungen",
                "vacation_adjustments": "urlaubskorrekturen"}


class ResetIn(BaseModel):
    confirm: str                       # muss "TESTDATEN LÖSCHEN" lauten
    start: date                        # neuer Beginn des Überstundenkontos für alle
    startwerte_loeschen: bool = True   # auch Überstunden-Buchungen und Urlaubskorrekturen


@router.post("/testdaten-loeschen")
def reset_test_data(data: ResetIn, request: Request, user: CurrentUser = Depends(partner),
                    db: Database = Depends(get_db)):
    """Frischer Start nach der Testphase (nur Partner).

    Bleiben: Personen und Passwörter, Gruppen und Regeln, Sollzeit-Modelle, Sondertage,
    Einstellungen. Gelöscht: alle Zeiten, Pausen, Abwesenheiten und Anträge, Korrekturanträge,
    Benachrichtigungen, Resturlaub-Hinweise, Monatsabschlüsse und das Änderungsprotokoll;
    wahlweise auch Überstunden-Buchungen und Urlaubskorrekturen. Gelöschte Personen werden
    endgültig entfernt. Vorher wird automatisch eine Sicherung angelegt, mit der sich alles
    zurückholen lässt."""
    if data.confirm.strip().upper() != "TESTDATEN LÖSCHEN":
        raise HTTPException(400, "Bitte zur Bestätigung TESTDATEN LÖSCHEN eintippen.")
    try:
        backup = request.app.state.backups.backup_now("vor-neustart")
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(500, f"Die Sicherung vorher ist fehlgeschlagen ({ex}). Es wurde "
                                 "nichts gelöscht.") from ex
    counts: dict[str, int] = {}
    tables = MOVEMENT_TABLES | (START_TABLES if data.startwerte_loeschen else {})
    with db.tx() as c:
        for t, label in tables.items():
            counts[label] = c.execute(f"DELETE FROM {t}").rowcount
        # Gelöschte Personen endgültig entfernen (es hängen keine Zeiten mehr an ihnen)
        gone = [r["id"] for r in c.execute("SELECT id FROM users WHERE deleted_at IS NOT NULL")]
        c.execute("UPDATE users SET deleted_by = NULL")
        for uid in gone:
            for t in ("sessions", "work_schedules", "check_rules", "org_group_members",
                      "org_group_support_users", "overtime_bookings", "vacation_adjustments"):
                c.execute(f"DELETE FROM {t} WHERE user_id = ?", (uid,))
            for t in ("work_schedules", "check_rules", "overtime_bookings", "vacation_adjustments"):
                c.execute(f"UPDATE {t} SET created_by = NULL WHERE created_by = ?", (uid,))
        # Änderungsprotokoll leeren: Schutz kurz aufheben und sofort wieder setzen
        c.execute("DROP TRIGGER audit_log_no_delete")
        c.execute("DROP TRIGGER audit_log_no_update")
        counts["protokolleintraege"] = c.execute("DELETE FROM audit_log").rowcount
        for sql in AUDIT_TRIGGERS:
            c.execute(sql)
        for uid in gone:
            c.execute("DELETE FROM users WHERE id = ?", (uid,))
        counts["entfernte_personen"] = len(gone)
        c.execute("UPDATE users SET tracking_start = ?", (data.start.isoformat(),))
        audit.log(c, actor_id=user.id, target_user_id=None, entity="datenbestand", entity_id=None,
                  action="testdaten_geloescht",
                  new={"ueberstundenkonto_ab": data.start.isoformat(), "sicherung": backup.name,
                       "durch": user.display_name} | counts,
                  reason="Frischer Start nach der Testphase")
    return {"ok": True, "backup": backup.name, "counts": counts}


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
