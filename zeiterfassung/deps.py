"""Gemeinsame Bausteine der Schnittstelle: Datenbankzugriff, Anmeldung, Rechte."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import timedelta

from fastapi import Depends, HTTPException, Request

from .db import Database
from .security import token_hash
from .timeutil import from_db, now_utc, to_db

SESSION_COOKIE = "kz_sitzung"
CSRF_HEADER = "x-kz"               # muss bei schreibenden Browser-Anfragen gesetzt sein
WEB_SESSION_DAYS = 14              # Annahme: Browser-Anmeldung hält 14 Tage (verlängert sich bei Nutzung)
DEVICE_SESSION_DAYS = 365          # Tray-Client bleibt ein Jahr angemeldet


@dataclass
class CurrentUser:
    id: int
    username: str
    display_name: str
    role: str
    is_admin: bool
    must_change_password: bool
    session_hash: str
    session_kind: str

    @property
    def is_partner(self) -> bool:
        return self.role == "partner"

    @property
    def sees_all(self) -> bool:
        """Partner (und Verwaltung) sehen Zeiten, Urlaub und Anträge aller Personen."""
        return self.is_partner or self.is_admin

    def can_view(self, user_id: int) -> bool:
        return user_id == self.id or self.sees_all

    def can_edit_times_of(self, user_id: int) -> bool:
        # Annahme: Jede Person korrigiert eigene Zeiten; Verwaltung (Admin) darf bei allen
        # korrigieren. Partner sehen alles, korrigieren aber nicht fremde Zeiten.
        return user_id == self.id or self.is_admin


def get_db(request: Request) -> Database:
    return request.app.state.db


def _extract_token(request: Request) -> tuple[str | None, str]:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip(), "bearer"
    return request.cookies.get(SESSION_COOKIE), "cookie"


def _load_user(request: Request, db: Database) -> CurrentUser:
    token, via = _extract_token(request)
    if not token:
        raise HTTPException(401, "Bitte anmelden.")
    if via == "cookie" and request.method not in ("GET", "HEAD", "OPTIONS"):
        if request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(403, "Anfrage abgelehnt (Sicherheitsprüfung).")
    th = token_hash(token)
    now = now_utc()
    with db.conn() as c:
        row = c.execute(
            """SELECT s.kind, s.expires_at, s.last_seen_at, u.* FROM sessions s
               JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?""", (th,)
        ).fetchone()
        if row is None or from_db(row["expires_at"]) < now or not row["active"]:
            raise HTTPException(401, "Anmeldung abgelaufen. Bitte neu anmelden.")
        # Sitzung höchstens einmal pro Stunde verlängern (spart Schreibzugriffe)
        if now - from_db(row["last_seen_at"]) > timedelta(hours=1):
            days = WEB_SESSION_DAYS if row["kind"] == "web" else DEVICE_SESSION_DAYS
            c.execute("UPDATE sessions SET last_seen_at = ?, expires_at = ? WHERE token_hash = ?",
                      (to_db(now), to_db(now + timedelta(days=days)), th))
    return CurrentUser(
        id=row["id"], username=row["username"], display_name=row["display_name"],
        role=row["role"], is_admin=bool(row["is_admin"]),
        must_change_password=bool(row["must_change_password"]),
        session_hash=th, session_kind=row["kind"],
    )


def any_user(request: Request, db: Database = Depends(get_db)) -> CurrentUser:
    """Angemeldet – auch wenn das Passwort noch geändert werden muss."""
    return _load_user(request, db)


def current_user(user: CurrentUser = Depends(any_user)) -> CurrentUser:
    if user.must_change_password:
        raise HTTPException(403, "Bitte zuerst ein eigenes Passwort festlegen.")
    return user


def partner_or_admin(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not (user.is_partner or user.is_admin):
        raise HTTPException(403, "Nur für Partner.")
    return user


def partner(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    """Nur Partner (nicht die Verwaltung ohne Partnerrolle)."""
    if not user.is_partner:
        raise HTTPException(403, "Nur für Partner.")
    return user


def admin(user: CurrentUser = Depends(current_user)) -> CurrentUser:
    if not user.is_admin:
        raise HTTPException(403, "Nur für die Verwaltung.")
    return user


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None
