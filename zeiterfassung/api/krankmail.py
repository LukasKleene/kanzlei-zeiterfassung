"""Krankmeldung per E-Mail: Einstellungen (Verwaltung) und eingegangene Mails (Partner/Verwaltung)."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import audit
from ..db import Database
from ..deps import CurrentUser, admin, get_db, partner, partner_or_admin
from ..krankmail import MailSettings, confirm, dismiss, edit, poll_once, test_connection, withdraw
from ..timeutil import from_db, now_utc, to_db, to_local_str

router = APIRouter(prefix="/api/krankmail", tags=["Krankmeldung per E-Mail"])

KEYS = {"aktiv": "krankmail_aktiv", "server": "krankmail_server", "port": "krankmail_port",
        "benutzer": "krankmail_benutzer", "ordner": "krankmail_ordner",
        "minuten": "krankmail_minuten"}


class MailSettingsIn(BaseModel):
    aktiv: bool
    server: str = Field("", max_length=200, pattern=r"^[A-Za-z0-9.\-]*$")
    port: int = Field(993, ge=1, le=65535)
    benutzer: str = Field("", max_length=200)
    passwort: str | None = Field(None, max_length=200)   # None = unverändert lassen
    ordner: str = Field("INBOX", min_length=1, max_length=200)
    minuten: int = Field(5, ge=1, le=60)


def _settings(c) -> dict:
    return {r["key"]: r["value"] for r in c.execute(
        "SELECT * FROM settings WHERE key LIKE 'krankmail_%'")}


@router.get("/settings")
def get_settings(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        s = _settings(c)
    last = from_db(s.get("krankmail_letzter_abruf") or None)
    return {"aktiv": s.get("krankmail_aktiv") == "1", "server": s.get("krankmail_server", ""),
            "port": int(s.get("krankmail_port") or 993), "benutzer": s.get("krankmail_benutzer", ""),
            "passwort_gesetzt": bool(s.get("krankmail_passwort")),
            "ordner": s.get("krankmail_ordner") or "INBOX",
            "minuten": int(s.get("krankmail_minuten") or 5),
            "letzter_abruf": to_local_str(last) if last else None,
            "letzter_fehler": s.get("krankmail_letzter_fehler") or None}


@router.put("/settings")
def put_settings(data: MailSettingsIn, user: CurrentUser = Depends(admin),
                 db: Database = Depends(get_db)):
    new = {"krankmail_aktiv": "1" if data.aktiv else "0", "krankmail_server": data.server.strip(),
           "krankmail_port": str(data.port), "krankmail_benutzer": data.benutzer.strip(),
           "krankmail_ordner": data.ordner.strip(), "krankmail_minuten": str(data.minuten)}
    if data.passwort is not None:
        new["krankmail_passwort"] = data.passwort
    with db.tx() as c:
        old = _settings(c)
        if (data.passwort is None and old.get("krankmail_passwort")
                and new["krankmail_server"].lower() != old.get("krankmail_server", "").lower()):
            # Sonst ließe sich das gespeicherte Passwort an einen fremden Server schicken
            raise HTTPException(400, "Bei einem anderen Mailserver bitte auch das Passwort neu "
                                     "eingeben.")
        pw_set = bool(new.get("krankmail_passwort", old.get("krankmail_passwort")))
        if data.aktiv and not (new["krankmail_server"] and new["krankmail_benutzer"] and pw_set):
            raise HTTPException(400, "Zum Einschalten bitte Server, Benutzer und Passwort angeben.")
        if data.aktiv and old.get("krankmail_aktiv") != "1":
            # Nur Mails ab jetzt verarbeiten – ältere im Postfach bleiben unberührt.
            new["krankmail_aktiv_seit"] = to_db(now_utc())
        for k, v in new.items():
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (k, v))
        mask = lambda k, v: "••••" if k == "krankmail_passwort" and v else v   # noqa: E731
        changed = [k for k in new if k != "krankmail_aktiv_seit" and old.get(k) != new[k]]
        if changed:
            audit.log(c, actor_id=user.id, target_user_id=None, entity="einstellungen",
                      entity_id=None, action="geaendert",
                      old={k: mask(k, old.get(k)) for k in changed},
                      new={k: mask(k, new[k]) for k in changed})
    return {"ok": True}


@router.post("/test")
def test(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        s = MailSettings.load(c)
    if not s.complete:
        raise HTTPException(400, "Bitte zuerst Server, Benutzer und Passwort speichern.")
    try:
        return {"ok": True, "message": test_connection(s)}
    except Exception as ex:  # noqa: BLE001 – Fehlertext für die Verwaltung
        raise HTTPException(400, f"Verbindung fehlgeschlagen: {ex}")


@router.post("/abrufen")
def fetch_now(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        s = MailSettings.load(c)
    if not s.active:
        raise HTTPException(400, "Der Abruf ist ausgeschaltet (Verwaltung › Krankmeldung per E-Mail).")
    try:
        res = poll_once(db)
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(400, f"Abruf fehlgeschlagen: {ex}")
    return {"ok": True, "neu": len(res)}


@router.get("/mails")
def mails(user: CurrentUser = Depends(partner_or_admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        rows = c.execute("""SELECT m.*, u.display_name AS user_name, a.start_date, a.end_date,
                                   a.type_code AS absence_type, a.status AS absence_status, su.display_name AS suggested_name
                            FROM sick_mails m LEFT JOIN users u ON u.id = m.user_id
                            LEFT JOIN users su ON su.id = m.suggested_user_id
                            LEFT JOIN absences a ON a.id = m.absence_id
                            ORDER BY m.received_at DESC, m.id DESC LIMIT 200""").fetchall()
    out = []
    for r in rows:
        d = {k: r[k] for k in ("id", "sender", "subject", "body", "status", "user_id",
                               "user_name", "absence_id", "note", "start_date", "end_date",
                               "absence_type", "absence_status", "suggested_user_id", "suggested_name",
                               "period_start", "period_end", "type_code")}
        d["offen"] = (r["status"] == "unklar" and bool(r["suggested_user_id"])
                      and bool(r["period_start"]))
        d["received_at"] = to_local_str(from_db(r["received_at"]))
        out.append(d)
    return out


class ConfirmIn(BaseModel):
    merken: bool = True     # Absender bei der Person hinterlegen


def _actor(c, user: CurrentUser):
    return c.execute("SELECT * FROM users WHERE id = ?", (user.id,)).fetchone()


@router.post("/mails/{mail_id}/bestaetigen")
def confirm_mail(mail_id: int, data: ConfirmIn, user: CurrentUser = Depends(partner),
                 db: Database = Depends(get_db)):
    """Signatur-Vorschlag bestätigen: Krankheit eintragen (nur Partner)."""
    try:
        with db.tx() as c:
            out = confirm(c, mail_id, _actor(c, user), data.merken)
    except LookupError as ex:
        raise HTTPException(404, str(ex))
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return {"ok": True} | out


@router.post("/mails/{mail_id}/erledigt")
def dismiss_mail(mail_id: int, user: CurrentUser = Depends(partner_or_admin),
                 db: Database = Depends(get_db)):
    """Vorschlag/Hinweis verwerfen (z. B. von Hand eingetragen oder keine Krankmeldung)."""
    try:
        with db.tx() as c:
            dismiss(c, mail_id, _actor(c, user))
    except LookupError as ex:
        raise HTTPException(404, str(ex))
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return {"ok": True}


class EditIn(BaseModel):
    user_id: int
    type_code: str = Field("krank", pattern="^(krank|kind_krank)$")
    start_date: date
    end_date: date
    merken: bool = False


@router.post("/mails/{mail_id}/bearbeiten")
def edit_mail(mail_id: int, data: EditIn, user: CurrentUser = Depends(partner_or_admin),
              db: Database = Depends(get_db)):
    """Verarbeitete Krankmeldung korrigieren oder (Partner) nachträglich eintragen."""
    try:
        with db.tx() as c:
            out = edit(c, mail_id, _actor(c, user), user_id=data.user_id,
                       type_code=data.type_code, start=data.start_date, end=data.end_date,
                       remember=data.merken, may_create=user.is_partner)
    except LookupError as ex:
        raise HTTPException(404, str(ex))
    except PermissionError as ex:
        raise HTTPException(403, str(ex))
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return {"ok": True} | out


@router.post("/mails/{mail_id}/zuruecknehmen")
def withdraw_mail(mail_id: int, user: CurrentUser = Depends(partner_or_admin),
                  db: Database = Depends(get_db)):
    try:
        with db.tx() as c:
            out = withdraw(c, mail_id, _actor(c, user))
    except LookupError as ex:
        raise HTTPException(404, str(ex))
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    return {"ok": True} | out
