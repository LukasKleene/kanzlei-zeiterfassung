"""Datensicherung in der Verwaltung: Einstellungen, Liste, „Jetzt sichern“, Wiederherstellung."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import audit
from ..backup import BackupManager, BackupSettings
from ..db import Database
from ..deps import CurrentUser, admin, get_db
from ..notify import notify, partner_ids

router = APIRouter(prefix="/api/admin/backups", tags=["Datensicherung"])


def _mgr(request: Request) -> BackupManager:
    return request.app.state.backups


class BackupSettingsIn(BaseModel):
    folder: str = Field("", max_length=400)
    keep_days: int = Field(30, ge=1, le=3650)


class RestoreIn(BaseModel):
    name: str
    confirm: str     # muss "WIEDERHERSTELLEN" lauten


def _overview(m: BackupManager) -> dict:
    s = m.settings()
    folder = m.folder(s)
    entries = m.list(folder)
    return {
        "folder": s.folder,
        "effective_folder": str(folder),
        "default_folder": str(m.data_dir / "sicherungen"),
        "keep_days": s.keep_days,
        "entries": entries,
        "last_ok": m.status.last_ok,
        "last_error": m.status.last_error,
        "last_error_at": m.status.last_error_at,
        "folder_reachable": folder.is_dir() or not s.folder,   # Standardordner entsteht von selbst
    }


@router.get("")
def get_backups(request: Request, user: CurrentUser = Depends(admin)):
    return _overview(_mgr(request))


@router.put("/settings")
def put_settings(data: BackupSettingsIn, request: Request, user: CurrentUser = Depends(admin),
                 db: Database = Depends(get_db)):
    m = _mgr(request)
    folder = data.folder.strip().strip('"')
    if folder and not Path(folder).is_absolute():
        raise HTTPException(400, "Bitte einen vollständigen Pfad angeben, z. B. D:\\Sicherung "
                                 "oder \\\\NAS\\Sicherung\\Zeiterfassung.")
    target = Path(folder) if folder else m.data_dir / "sicherungen"
    try:
        m.check_folder(target)
    except OSError as ex:
        raise HTTPException(400, f"In diesen Ordner kann der Server nicht schreiben ({ex}). "
                                 "Bei Netzlaufwerken: Laufwerksbuchstaben (z. B. S:) funktionieren "
                                 "nicht, bitte den Netzwerkpfad \\\\Server\\Freigabe angeben – und "
                                 "das Konto, unter dem der Server läuft, braucht dort Schreibrecht.")
    old = m.settings()
    m.save_settings(BackupSettings(folder=folder, keep_days=data.keep_days))
    with db.tx() as c:
        audit.log(c, actor_id=user.id, target_user_id=None, entity="einstellungen", entity_id=None,
                  action="geaendert",
                  old={"sicherung_ordner": old.folder, "sicherung_tage": old.keep_days},
                  new={"sicherung_ordner": folder, "sicherung_tage": data.keep_days})
    return _overview(m)


@router.post("/now")
def backup_now(request: Request, user: CurrentUser = Depends(admin)):
    m = _mgr(request)
    try:
        p = m.backup_now("manuell")
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(500, f"Sicherung fehlgeschlagen: {ex}") from ex
    return {"name": p.name} | _overview(m)


@router.post("/restore")
def restore(data: RestoreIn, request: Request, user: CurrentUser = Depends(admin),
            db: Database = Depends(get_db)):
    if data.confirm.strip().upper() != "WIEDERHERSTELLEN":
        raise HTTPException(400, "Bitte zur Bestätigung WIEDERHERSTELLEN eintippen.")
    m = _mgr(request)

    def after():
        with db.tx() as c:
            existing = {r[0] for r in c.execute("SELECT id FROM users")}
            audit.log(c, actor_id=user.id if user.id in existing else None, target_user_id=None,
                      entity="datensicherung", entity_id=None, action="wiederhergestellt",
                      new={"sicherung": data.name, "durch": user.display_name},
                      reason="Datenbank aus einer Sicherung wiederhergestellt")
            notify(c, partner_ids(c, exclude=user.id), kind="wiederherstellung",
                   title=f"{user.display_name} hat eine Datensicherung wiederhergestellt",
                   body=f"Eingespielt: {data.name}. Änderungen seit dieser Sicherung sind nicht mehr "
                        "enthalten, auch Passwörter und Deaktivierungen. Bitte prüfen, ob "
                        "ausgeschiedene Personen weiterhin inaktiv sind.")

    try:
        before = m.restore(data.name, after_restore=after)
    except ValueError as ex:
        raise HTTPException(400, str(ex)) from ex
    return {"ok": True, "before": before.name}
