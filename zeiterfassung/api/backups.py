"""Datensicherung in der Verwaltung: Einstellungen, Liste, „Jetzt sichern“, Wiederherstellung,
Umzug auf einen anderen Rechner (Export/Import des gesamten Stands)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .. import __version__, audit, umzug
from ..backup import BackupManager, BackupSettings
from ..db import Database
from ..deps import CurrentUser, admin, get_db
from ..notify import notify, partner_ids
from ..security import password_problem
from ..timeutil import local_today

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


# -------------------------------------------------------------- Umzug auf einen anderen Rechner
class ExportIn(BaseModel):
    password: str = Field(..., max_length=200)


def _check_move_access(c, user: CurrentUser) -> None:
    """Die Umzugsdatei enthält alles, auch Änderungsprotokoll und Zugangsdaten. Gibt es einen
    Partner mit Verwaltungsrecht, darf deshalb nur ein solcher sie erstellen oder einspielen.
    Auf dem frisch installierten Server gibt es noch keinen, dort genügt das Verwaltungskonto."""
    if user.is_partner:
        return
    if c.execute("SELECT 1 FROM users WHERE role = 'partner' AND is_admin = 1 AND active = 1 "
                 "AND must_change_password = 0").fetchone():
        raise HTTPException(403, "Den gesamten Stand exportieren oder importieren kann nur ein "
                                 "Partner mit Verwaltungsrecht.")


def _is_fresh(c) -> bool:
    """Frisch installiert: nur das erste Verwaltungskonto, noch nichts erfasst."""
    return (c.execute("SELECT COUNT(*) FROM users").fetchone()[0] <= 1
            and not c.execute("SELECT 1 FROM time_entries LIMIT 1").fetchone()
            and not c.execute("SELECT 1 FROM absences LIMIT 1").fetchone())


@router.get("/umzug")
def move_info(user: CurrentUser = Depends(admin), db: Database = Depends(get_db)):
    with db.conn() as c:
        try:
            _check_move_access(c, user)
        except HTTPException:
            return {"allowed": False, "fresh": False}
        return {"allowed": True, "fresh": _is_fresh(c)}


@router.post("/export")
def export_all(data: ExportIn, request: Request, user: CurrentUser = Depends(admin),
               db: Database = Depends(get_db)):
    with db.conn() as c:
        _check_move_access(c, user)
    if problem := password_problem(data.password):
        raise HTTPException(400, problem)
    try:
        blob = _mgr(request).export_all(data.password)
    except Exception as ex:  # noqa: BLE001
        raise HTTPException(500, f"Export fehlgeschlagen: {ex}") from ex
    with db.tx() as c:
        audit.log(c, actor_id=user.id, target_user_id=None, entity="datensicherung", entity_id=None,
                  action="exportiert", new={"version": __version__},
                  reason="Gesamter Stand als verschlüsselte Umzugsdatei heruntergeladen")
        notify(c, partner_ids(c, exclude=user.id), kind="datenexport",
               title=f"{user.display_name} hat den gesamten Datenbestand exportiert",
               body="Verschlüsselte Umzugsdatei, z. B. für den Umzug auf den Server.")
    name = f"Zeiterfassung-Umzug-{local_today():%Y-%m-%d}{umzug.SUFFIX}"
    return Response(blob, media_type="application/octet-stream",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/import")
async def import_all(request: Request, user: CurrentUser = Depends(admin),
                     db: Database = Depends(get_db)):
    """Der Anfrage-Inhalt ist die Umzugsdatei. Passwort und Bestätigung stehen URL-codiert in den
    Kopfzeilen, so wird die Datei erst nach der Rechteprüfung eingelesen."""
    with db.conn() as c:
        _check_move_access(c, user)
        fresh = _is_fresh(c)
    if not fresh and unquote(request.headers.get("x-kz-bestaetigung", "")).strip().upper() != "IMPORTIEREN":
        raise HTTPException(400, "Bitte zur Bestätigung IMPORTIEREN eintippen.")
    password = unquote(request.headers.get("x-kz-passwort", ""))
    blob = await request.body()
    m = _mgr(request)

    def after():
        with db.tx() as c:
            audit.log(c, actor_id=None, target_user_id=None, entity="datensicherung", entity_id=None,
                      action="importiert", new={"durch": user.display_name, "version": __version__},
                      reason="Gesamter Stand aus einer Umzugsdatei übernommen")
            notify(c, partner_ids(c), kind="wiederherstellung",
                   title="Der Datenbestand wurde auf diesen Rechner übernommen",
                   body="Personen, Zeiten, Urlaub und Zugangsdaten stammen aus der Umzugsdatei. "
                        "Bitte die Zeiterfassung auf dem alten Rechner ausschalten.")
            return {"persons": c.execute("SELECT COUNT(*) FROM users WHERE deleted_at IS NULL").fetchone()[0],
                    "entries": c.execute("SELECT COUNT(*) FROM time_entries").fetchone()[0],
                    "absences": c.execute("SELECT COUNT(*) FROM absences").fetchone()[0]}

    counts: dict = {}
    try:
        before = await run_in_threadpool(m.import_all, blob, password, lambda: counts.update(after()))
    except ValueError as ex:
        raise HTTPException(400, str(ex)) from ex
    # Das Passwort des ersten Verwaltungskontos gilt nicht mehr
    (m.data_dir / "ERSTES-ADMIN-PASSWORT.txt").unlink(missing_ok=True)
    return {"ok": True, "before": before.name} | counts
