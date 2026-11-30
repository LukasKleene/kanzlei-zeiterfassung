"""FastAPI-Anwendung: Schnittstelle (/api/...) und Web-Oberfläche (/)."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, audit
from .api import absences, admin, auth, org, partner, times
from .backup import BackupThread
from .config import Config, load_config
from .db import Database
from .security import generate_initial_password, hash_password
from .timeutil import local_today, now_utc, to_db

log = logging.getLogger("zeiterfassung")
STATIC = Path(__file__).parent / "static"


def ensure_first_admin(db: Database, data_dir: Path, port: int = 8080) -> str | None:
    """Legt beim allerersten Start ein Verwaltungskonto 'admin' an."""
    with db.tx() as c:
        if c.execute("SELECT COUNT(*) FROM users").fetchone()[0]:
            return None
        pw = generate_initial_password()
        cur = c.execute(
            """INSERT INTO users (username, display_name, role, is_admin, password_hash,
                   must_change_password, tracking_start, created_at)
               VALUES ('admin', 'Verwaltung', 'employee', 1, ?, 1, ?, ?)""",
            (hash_password(pw), local_today().isoformat(), to_db(now_utc())),
        )
        audit.log(c, actor_id=None, target_user_id=cur.lastrowid, entity="benutzer",
                  entity_id=cur.lastrowid, action="angelegt",
                  new={"username": "admin", "hinweis": "Erstes Verwaltungskonto"})
    f = data_dir / "ERSTES-ADMIN-PASSWORT.txt"
    f.write_text(
        "Erste Anmeldung an der Zeiterfassung\r\n"
        "====================================\r\n\r\n"
        "1. Im Browser die Adresse des Servers öffnen:\r\n"
        f"     auf dem Server selbst:   http://localhost:{port}\r\n"
        f"     von anderen Rechnern:    http://<Servername>:{port}\r\n\r\n"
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

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        backup = None
        if start_backups:
            backup = BackupThread(config.db_path, config.backup_dir, config.backup_days)
            backup.start()
        yield
        if backup:
            backup.stop_event.set()

    app = FastAPI(title="Kanzlei-Zeiterfassung", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    app.state.db = db
    app.state.config = config

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("Referrer-Policy", "no-referrer")
        h.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith("/api/docs"):
            # Nur eigene Dateien – keine externen Quellen (Kanzleinetz, Datenschutz)
            h.setdefault("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "frame-ancestors 'none'")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        else:
            # Oberfläche: Browser muss bei jedem Laden nachfragen, ob es eine neue Version gibt
            # (sonst zeigt er nach einem Update u. U. tagelang die alte Oberfläche).
            h["Cache-Control"] = "no-cache"
        return response

    for r in (auth.router, times.router, partner.router, admin.router, absences.router,
              org.router):
        app.include_router(r)

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": __version__}

    # Service Worker muss vom Wurzelpfad kommen, damit er die ganze App abdeckt
    @app.get("/sw.js", include_in_schema=False)
    def service_worker():
        return FileResponse(STATIC / "sw.js", media_type="application/javascript",
                            headers={"Cache-Control": "no-cache"})

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app
