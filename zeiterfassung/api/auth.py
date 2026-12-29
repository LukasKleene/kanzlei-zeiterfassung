"""Anmeldung, Abmeldung, eigenes Konto."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from .. import __version__, audit, korrektur
from ..db import Database, username_key
from ..deps import (DEVICE_SESSION_DAYS, SESSION_COOKIE, WEB_SESSION_DAYS, CurrentUser,
                    any_user, get_db)
from ..security import DUMMY_HASH, MAX_PASSWORD_LENGTH, hash_password, new_token, password_problem, token_hash, verify_password
from ..timeutil import from_db, now_utc, to_db
from .ausbildung import plan_groups

router = APIRouter(prefix="/api", tags=["Anmeldung"])

MAX_FAILED = 5
LOCK_MINUTES = 10


class LoginIn(BaseModel):
    username: str = Field(..., max_length=200)
    password: str = Field(..., max_length=MAX_PASSWORD_LENGTH)
    device: bool = False          # True = Tray-Client, erhält einen Geräte-Schlüssel
    label: str | None = Field(None, max_length=500)      # z. B. Rechnername


class PasswordIn(BaseModel):
    old_password: str = Field(..., max_length=MAX_PASSWORD_LENGTH)
    new_password: str = Field(..., max_length=1000)


def user_public(row) -> dict:
    return {
        "id": row["id"], "username": row["username"], "display_name": row["display_name"],
        "role": row["role"], "is_admin": bool(row["is_admin"]),
        "must_change_password": bool(row["must_change_password"]),
    }


def _too_many() -> HTTPException:
    return HTTPException(429, f"Zu viele Fehlversuche. Bitte in {LOCK_MINUTES} Minuten "
                              "erneut versuchen.")


@router.post("/auth/login")
def login(data: LoginIn, request: Request, response: Response, db: Database = Depends(get_db)):
    now = now_utc()
    st = request.app.state
    ip = request.client.host if request.client else "?"
    name = username_key(data.username.strip()) or ""
    if st.login_by_ip.blocked(ip):
        raise _too_many()
    find = "SELECT * FROM users WHERE username_key(username) = username_key(?)"
    with db.conn() as c:
        u = c.execute(find, (data.username.strip(),)).fetchone()
    # Unbekannte Namen werden genauso gesperrt wie vorhandene Konten, sonst ließe sich an der
    # Sperre ablesen, welche Benutzernamen es gibt.
    if (st.login_unknown.blocked(name) if u is None else
            u["locked_until"] and from_db(u["locked_until"]) > now):
        raise _too_many()
    # Außerhalb der Schreibtransaktion rechnen: Die Prüfung ist absichtlich langsam und würde
    # sonst bei vielen Versuchen das Stempeln aller anderen aufhalten.
    known = u is not None and bool(u["active"])
    good = verify_password(data.password, u["password_hash"] if known else DUMMY_HASH) and known
    with db.tx() as c:
        if good:
            fresh = c.execute("SELECT * FROM users WHERE id = ?", (u["id"],)).fetchone()
            good = (fresh is not None and bool(fresh["active"])
                    and fresh["password_hash"] == u["password_hash"])
        if not good:
            st.login_by_ip.fail(ip)
            if u is None:
                st.login_unknown.fail(name)
            else:
                until = to_db(now + timedelta(minutes=LOCK_MINUTES))
                c.execute("""UPDATE users SET
                                 locked_until = CASE WHEN failed_logins + 1 >= ? THEN ? ELSE NULL END,
                                 failed_logins = CASE WHEN failed_logins + 1 >= ? THEN 0
                                                      ELSE failed_logins + 1 END
                             WHERE id = ?""", (MAX_FAILED, until, MAX_FAILED, u["id"]))
            # Ohne Ausnahme beenden, damit der Fehlversuchszähler gespeichert wird.
            response.status_code = 401
            return {"detail": "Benutzername oder Passwort falsch."}
        c.execute("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = ?", (u["id"],))
        token = new_token()
        kind = "device" if data.device else "web"
        days = DEVICE_SESSION_DAYS if data.device else WEB_SESSION_DAYS
        c.execute(
            """INSERT INTO sessions (token_hash, user_id, kind, label, created_at, expires_at,
                                     last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (token_hash(token), u["id"], kind, (data.label or "")[:100], to_db(now),
             to_db(now + timedelta(days=days)), to_db(now)),
        )
        # Abgelaufene Sitzungen aufräumen
        c.execute("DELETE FROM sessions WHERE expires_at < ?", (to_db(now),))
    result = {"user": user_public(u)}
    if data.device:
        result["token"] = token
    else:
        response.set_cookie(
            SESSION_COOKIE, token, max_age=WEB_SESSION_DAYS * 86400, httponly=True,
            samesite="strict", secure=request.url.scheme == "https", path="/",
        )
    return result


@router.post("/auth/logout")
def logout(response: Response, user: CurrentUser = Depends(any_user),
           db: Database = Depends(get_db)):
    with db.tx() as c:
        c.execute("DELETE FROM sessions WHERE token_hash = ?", (user.session_hash,))
    response.delete_cookie(SESSION_COOKIE, path="/")
    return {"ok": True}


@router.get("/me")
def me(user: CurrentUser = Depends(any_user), db: Database = Depends(get_db)):
    with db.conn() as c:
        u = c.execute("SELECT * FROM users WHERE id = ?", (user.id,)).fetchone()
        name = c.execute("SELECT value FROM settings WHERE key = 'kanzlei_name'").fetchone()
        first = korrektur.earliest_for(c, user)
        days = korrektur.workdays_setting(c)
        training = bool(plan_groups(c, user.id))
    data = user_public(u)
    # Frühester Tag, den die Person selbst korrigieren darf (None = unbegrenzt)
    data["korrektur_ab"] = first.isoformat() if first else None
    data["korrektur_werktage"] = days
    data["ausbildungsplan"] = training       # Mitglieder sehen den Wochenplan ihrer Gruppe
    return {"user": data, "kanzlei_name": name[0] if name else "Kanzlei",
            "version": __version__}


@router.post("/me/password")
def change_password(data: PasswordIn, request: Request, user: CurrentUser = Depends(any_user),
                    db: Database = Depends(get_db)):
    problem = password_problem(data.new_password, user.username)
    if problem:
        raise HTTPException(400, problem)
    guard = request.app.state.password_change
    if guard.blocked(str(user.id)):
        raise _too_many()
    with db.tx() as c:
        u = c.execute("SELECT * FROM users WHERE id = ?", (user.id,)).fetchone()
        if not verify_password(data.old_password, u["password_hash"]):
            guard.fail(str(user.id))
            raise HTTPException(400, "Das bisherige Passwort stimmt nicht.")
        if data.old_password == data.new_password:
            raise HTTPException(400, "Bitte ein neues Passwort wählen.")
        c.execute("UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
                  (hash_password(data.new_password), user.id))
        # Alle anderen Anmeldungen beenden
        c.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                  (user.id, user.session_hash))
        audit.log(c, actor_id=user.id, target_user_id=user.id, entity="benutzer",
                  entity_id=user.id, action="passwort_geaendert")
    guard.reset(str(user.id))
    _remove_first_password_file(request.app.state.config.data_dir, data.old_password)
    return {"ok": True}


def _remove_first_password_file(data_dir: Path, old_password: str) -> None:
    """Die Datei mit dem Erst-Passwort wird überflüssig, sobald es geändert ist."""
    f = data_dir / "ERSTES-ADMIN-PASSWORT.txt"
    try:
        if f.is_file() and f"Passwort: {old_password}" in f.read_text(encoding="utf-8-sig"):
            f.unlink()
    except (OSError, UnicodeError):
        pass
