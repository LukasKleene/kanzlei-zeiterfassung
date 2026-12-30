"""FastAPI-Anwendung: Schnittstelle (/api/...) und Web-Oberfläche (/)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, audit, schulferien
from .api import absences, admin, ausbildung, backups as backups_api, auth, corrections, \
    krankmail as krankmail_api, lohn, org, partner, partnermail as partnermail_api, \
    sollzeit, special_days, times, tray
from .merge import merge_all
from .backup import BackupManager, BackupThread
from .config import Config, load_config
from .db import Database
from .krankmail import KrankMailThread
from .partnermail import PartnerMailThread
from .security import Throttle, generate_initial_password, hash_password
from .umzug import MAX_FILE
from .timeutil import local_today, now_utc, to_db

log = logging.getLogger("zeiterfassung")
STATIC = Path(__file__).parent / "static"
MAX_BODY = 2 * 1024 * 1024      # größte erlaubte Anfrage in Bytes (einzige Ausnahme: Umzugsdatei)


def ensure_first_admin(db: Database, data_dir: Path, port: int = 8080) -> str | None:
    """Legt beim allerersten Start ein Verwaltungskonto 'admin' an."""
    with db.tx() as c:
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            return None
        pw = generate_initial_password()
        cur = c.execute(
            """INSERT INTO users (username, display_name, role, is_admin, password_hash,
                   must_change_password, tracking_start, tracking_auto, created_at)
               VALUES ('admin', 'Verwaltung', 'employee', 1, ?, 1, ?, 1, ?)""",
            (hash_password(pw), local_today().isoformat(), to_db(now_utc())),
        )
        audit.log(c, actor_id=None, target_user_id=cur.lastrowid, entity="benutzer",
                  entity_id=cur.lastrowid, action="angelegt",
                  new={"username": "admin", "hinweis": "Erstes Verwaltungskonto"})
    pt = "" if port == 80 else f":{port}"
    f = data_dir / "ERSTES-ADMIN-PASSWORT.txt"
    f.write_text(
        "Erste Anmeldung an der Zeiterfassung\r\n"
        "====================================\r\n\r\n"
        "1. Im Browser die Adresse des Servers öffnen:\r\n"
        f"     auf dem Server selbst:   http://localhost{pt}\r\n"
        f"     von anderen Rechnern:    http://<Servername>{pt}   (z. B. http://zeiterfassung)\r\n\r\n"
        f"2. Anmelden mit  Benutzername: admin   Passwort: {pw}\r\n\r\n"
        "3. Das Programm verlangt sofort ein neues, eigenes Passwort.\r\n\r\n"
        "4. Danach diese Datei löschen.\r\n",
        encoding="utf-8-sig",   # mit BOM, damit Windows die Umlaute richtig anzeigt
    )
    log.warning("Erstes Verwaltungskonto angelegt. Zugangsdaten in: %s", f)
    return pw


def create_app(config: Config | None = None, start_backups: bool = True) -> FastAPI:
    config = config or load_config()
    config.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(config.db_path)
    ensure_first_admin(db, config.data_dir, config.port)
    # Bestehende aneinandergrenzende Zeitabschnitte einmalig zusammenführen (ändert nur etwas,
    # wenn es solche Abschnitte gibt; abgeschlossene Monate bleiben unberührt)
    with db.tx() as c:
        merge_all(c)
        schulferien.add_missing(c)      # NRW-Schulferien, jede nur einmal

    backups = BackupManager(config.db_path, config.data_dir, config.backup_days)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        backup = mail = partner_mail = None
        if start_backups:
            backup = BackupThread(backups)
            backup.start()
            mail = KrankMailThread(db)     # tut nichts, solange der Abruf ausgeschaltet ist
            mail.start()
            partner_mail = PartnerMailThread(db)   # nur, wenn Partner E-Mails eingestellt haben
            partner_mail.start()
        yield
        if backup:
            backup.stop_event.set()
        if mail:
            mail.stop_event.set()
        if partner_mail:
            partner_mail.stop_event.set()

    app = FastAPI(title="Kanzlei-Zeiterfassung", version=__version__, lifespan=lifespan,
                  # Keine Schnittstellen-Beschreibung ausliefern: Die Seite lädt Skripte aus dem
                  # Internet nach und zeigt jedem im Netz ohne Anmeldung alle Aufrufe.
                  docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db = db
    app.state.config = config
    app.state.backups = backups
    app.state.login_by_ip = Throttle(limit=50, minutes=auth.LOCK_MINUTES)
    app.state.login_unknown = Throttle(limit=auth.MAX_FAILED, minutes=auth.LOCK_MINUTES)
    app.state.password_change = Throttle(limit=auth.MAX_FAILED, minutes=auth.LOCK_MINUTES)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        # Zu große Anfragen gar nicht erst einlesen (sie belegen sonst den Arbeitsspeicher)
        length = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not length.isdigit():
            response = JSONResponse({"detail": "Anfrage ohne Längenangabe."}, 411)
        elif int(length) > (MAX_FILE if request.url.path == "/api/admin/backups/import" else MAX_BODY):
            response = JSONResponse({"detail": "Die Anfrage ist zu groß."}, 413)
        else:
            response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("X-Frame-Options", "DENY")
        # Nur eigene Dateien – keine externen Quellen (Kanzleinetz, Datenschutz)
        h.setdefault("Content-Security-Policy",
                     "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                     "object-src 'none'; base-uri 'none'; form-action 'self'; "
                     "frame-ancestors 'none'")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        else:
            # Oberfläche: Browser muss bei jedem Laden nachfragen, ob es eine neue Version gibt
            # (sonst zeigt er nach einem Update u. U. tagelang die alte Oberfläche).
            h["Cache-Control"] = "no-cache"
        return response

    for r in (auth.router, times.router, partner.router, admin.router, absences.router,
              org.router, special_days.router, corrections.router, backups_api.router, tray.router,
              krankmail_api.router, lohn.router, ausbildung.router,
              partnermail_api.router, sollzeit.router):
        app.include_router(r)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    # Startseite mit Versionsnummer an app.js/style.css: Nach einem Update ändern sich die
    # Adressen, so dass weder Browser-Cache noch Service Worker eine alte Oberfläche liefern.
    index_html = (STATIC / "index.html").read_text(encoding="utf-8")
    for name in ("app.js", "style.css"):
        index_html = index_html.replace(f'"{name}"', f'"{name}?v={__version__}"')
    index_html = index_html.replace('<html lang="de">',
                                    f'<html lang="de" data-version="{__version__}">')

    @app.get("/", include_in_schema=False)
    @app.get("/index.html", include_in_schema=False)
    def index():
        return HTMLResponse(index_html, headers={"Cache-Control": "no-cache"})

    # Service Worker muss vom Wurzelpfad kommen, damit er die ganze App abdeckt.
    # Cache-Name enthält die Version: Nach einem Update wird der alte Cache gelöscht.
    sw_js = (STATIC / "sw.js").read_text(encoding="utf-8").replace("__VERSION__", __version__)

    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return Response(sw_js, media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app
