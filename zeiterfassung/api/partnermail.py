"""E-Mail an Partner: Einstellungen je Partner und Test-Mail (nur Verwaltung)."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from .. import audit
from ..config import TZ
from ..db import Database, get_setting
from ..deps import CurrentUser, admin, get_db
from ..lohnmail import SendError, SmtpSettings, send, split_addresses
from ..notify import MAIL_CATEGORIES
from ..partnermail import prefs_of, set_error
from ..timeutil import from_db, to_local_str

router = APIRouter(prefix="/api/admin/partnermail", tags=["E-Mail an Partner"])

MODE_TEXT = {"sofort": "sofort", "taeglich": "täglich"}


class PrefsIn(BaseModel):
    email: str = Field("", max_length=200)
    modes: dict[str, Literal["aus", "sofort", "taeglich"]]
    daily_time: str = Field("08:00", pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    with_names: bool = False


def _partner(c, user_id: int):
    row = c.execute("SELECT * FROM users WHERE id = ? AND role = 'partner' AND active = 1 "
                    "AND deleted_at IS NULL", (user_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Diesen Partner gibt es nicht (mehr).")
    return row


def _audit_view(email: str | None, p: dict) -> dict:
    on = [f"{MAIL_CATEGORIES[k][0]} ({MODE_TEXT[m]})" for k, m in p["modes"].items() if m != "aus"]
    return {"email": email, "email_ereignisse": "; ".join(on) or "nichts",
            "email_sammelzeit": p["daily_time"], "email_mit_namen": p["with_names"]}


@router.get("")
def overview(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        s = SmtpSettings.load(c)
        at, _, error = (get_setting(c, "partnermail_fehler") or "").partition(" ")
        partners = [{"user_id": u["id"], "display_name": u["display_name"], "email": u["email"]}
                    | prefs_of(c.execute("SELECT * FROM mail_prefs WHERE user_id = ?",
                                         (u["id"],)).fetchone())
                    for u in c.execute("SELECT * FROM users WHERE role = 'partner' AND active = 1 "
                                       "AND deleted_at IS NULL ORDER BY display_name").fetchall()]
    return {"categories": [{"key": k, "label": v[0]} for k, v in MAIL_CATEGORIES.items()],
            "partners": partners, "smtp_ready": s.complete, "smtp_server": s.server,
            "smtp_sender": s.sender, "last_error": error,
            "last_error_at": to_local_str(from_db(at)) if at else None}


@router.put("/{user_id}")
def save(user_id: int, data: PrefsIn, user: CurrentUser = Depends(admin),
         db: Database = Depends(get_db)):
    if set(data.modes) - set(MAIL_CATEGORIES):
        raise HTTPException(422, "Unbekanntes Ereignis.")
    try:
        addresses = split_addresses(data.email)
    except ValueError as ex:
        raise HTTPException(400, str(ex))
    if len(addresses) > 1:
        raise HTTPException(400, "Bitte nur eine E-Mail-Adresse angeben.")
    email = addresses[0] if addresses else None
    modes = {k: data.modes.get(k, "aus") for k in MAIL_CATEGORIES}
    if email is None and any(m != "aus" for m in modes.values()):
        raise HTTPException(400, "Bitte eine E-Mail-Adresse angeben.")
    now = datetime.now(TZ)
    with db.tx() as c:
        u = _partner(c, user_id)
        row = c.execute("SELECT * FROM mail_prefs WHERE user_id = ?", (user_id,)).fetchone()
        old = prefs_of(row)
        new = {"modes": modes, "daily_time": data.daily_time, "with_names": data.with_names}
        last = row["last_digest"] if row else None
        if row is None or old["daily_time"] != data.daily_time:
            # Uhrzeit heute schon vorbei: erste Sammelmail morgen
            last = now.date().isoformat() if now.strftime("%H:%M") >= data.daily_time else None
        c.execute("INSERT OR REPLACE INTO mail_prefs (user_id, modes, daily_time, with_names, "
                  "last_digest) VALUES (?, ?, ?, ?, ?)",
                  (user_id, json.dumps(modes), data.daily_time, int(data.with_names), last))
        c.execute("UPDATE users SET email = ? WHERE id = ?", (email, user_id))
        a, b = _audit_view(u["email"], old), _audit_view(email, new)
        changed = [k for k in b if a[k] != b[k]]
        if changed:
            audit.log(c, actor_id=user.id, target_user_id=user_id, entity="benutzer",
                      entity_id=user_id, action="geaendert", old={k: a[k] for k in changed},
                      new={k: b[k] for k in changed})
    return {"ok": True}


@router.post("/{user_id}/test")
def test_mail(user_id: int, user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        u = _partner(c, user_id)
        s = SmtpSettings.load(c)
        kanzlei = get_setting(c, "kanzlei_name") or "Kanzlei"
    if not u["email"]:
        raise HTTPException(400, "Bitte zuerst eine E-Mail-Adresse eintragen.")
    try:
        send(s, [u["email"]], [], "Zeiterfassung: Test-Mail",
             "Guten Tag,\n\ndies ist eine Test-Mail der Zeiterfassung. Der Versand funktioniert.\n\n"
             f"{kanzlei} – automatische Nachricht der Zeiterfassung")
    except SendError as ex:
        raise HTTPException(400, str(ex))
    set_error(db, "")
    return {"ok": True, "message": f"Test-Mail an {u['email']} gesendet. Bitte Posteingang und "
                                   "Spam-Ordner prüfen."}
