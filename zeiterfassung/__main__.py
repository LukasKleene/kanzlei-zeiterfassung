"""Start des Servers:  python -m zeiterfassung

Weitere Befehle:
  python -m zeiterfassung sichern            sofortige Datenbanksicherung
  python -m zeiterfassung sicherungen        vorhandene Sicherungen auflisten
  python -m zeiterfassung wiederherstellen <Dateiname>   Sicherung einspielen (auch bei laufendem Server)
  python -m zeiterfassung admin-passwort [name]   neues Passwort für 'admin' bzw. [name] (Notfall)
"""

from __future__ import annotations

import logging
import sys

import uvicorn

from .backup import BackupManager
from .config import load_config


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "start"

    backups = BackupManager(cfg.db_path, cfg.data_dir, cfg.backup_days)
    if cmd == "sichern":
        print("Sicherung erstellt:", backups.backup_now("manuell"))
        return
    if cmd == "sicherungen":
        print("Ordner:", backups.folder())
        for e in backups.list():
            print(f"  {e['name']:<62} {e['created'][:16].replace('T', ' ')}  {e['size'] // 1024} KB")
        return
    if cmd == "wiederherstellen":
        if len(sys.argv) < 3:
            sys.exit("Bitte den Dateinamen der Sicherung angeben (siehe: sicherungen).")
        try:
            before = backups.restore(sys.argv[2].strip())
        except ValueError as ex:
            sys.exit(str(ex))
        print("Wiederhergestellt aus", sys.argv[2], "– vorheriger Stand gesichert als", before.name)
        return
    if cmd == "admin-passwort":
        from .db import Database
        from .security import generate_initial_password, hash_password
        from . import audit
        db = Database(cfg.db_path)
        pw = generate_initial_password()
        with db.tx() as c:
            name = sys.argv[2] if len(sys.argv) > 2 else "admin"
            row = c.execute("SELECT id, username FROM users WHERE username_key(username) = "
                            "username_key(?)", (name,)).fetchone()
            if row is None and len(sys.argv) <= 2:
                # 'admin' wurde umbenannt: ältestes Verwaltungskonto nehmen
                row = c.execute("SELECT id, username FROM users WHERE is_admin = 1 "
                                "ORDER BY id LIMIT 1").fetchone()
            if row is None:
                sys.exit(f"Kein Konto '{name}' vorhanden.")
            c.execute("UPDATE users SET password_hash = ?, must_change_password = 1, active = 1, "
                      "is_admin = 1, failed_logins = 0, locked_until = NULL WHERE id = ?",
                      (hash_password(pw), row["id"]))
            audit.log(c, actor_id=None, target_user_id=row["id"], entity="benutzer",
                      entity_id=row["id"], action="passwort_zurueckgesetzt",
                      reason="Notfall-Zurücksetzung am Server")
        print(f"Neues Passwort für '{row['username']}': {pw}")
        return
    if cmd != "start":
        sys.exit(__doc__)

    from .app import create_app
    app = create_app(cfg)
    ssl = {}
    if cfg.ssl_cert and cfg.ssl_key:
        ssl = {"ssl_certfile": cfg.ssl_cert, "ssl_keyfile": cfg.ssl_key}
    scheme = "https" if ssl else "http"
    logging.getLogger("zeiterfassung").info("Zeiterfassung läuft auf %s://%s:%s (Daten: %s)",
                                            scheme, cfg.host, cfg.port, cfg.data_dir)
    uvicorn.run(app, host=cfg.host, port=cfg.port, proxy_headers=False, **ssl)


if __name__ == "__main__":
    main()
