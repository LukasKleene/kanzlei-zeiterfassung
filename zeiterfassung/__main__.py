"""Start des Servers:  python -m zeiterfassung

Weitere Befehle:
  python -m zeiterfassung sichern            sofortige Datenbanksicherung
  python -m zeiterfassung admin-passwort     setzt ein neues Passwort für 'admin' (Notfall)
"""

from __future__ import annotations

import logging
import sys

import uvicorn

from .backup import backup_now
from .config import load_config


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "start"

    if cmd == "sichern":
        print("Sicherung erstellt:", backup_now(cfg.db_path, cfg.backup_dir, cfg.backup_days))
        return
    if cmd == "admin-passwort":
        from .db import Database
        from .security import generate_initial_password, hash_password
        from . import audit
        db = Database(cfg.db_path)
        pw = generate_initial_password()
        with db.tx() as c:
            row = c.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()
            if row is None:
                sys.exit("Kein Konto 'admin' vorhanden.")
            c.execute("UPDATE users SET password_hash = ?, must_change_password = 1, active = 1, "
                      "is_admin = 1, failed_logins = 0, locked_until = NULL WHERE id = ?",
                      (hash_password(pw), row["id"]))
            audit.log(c, actor_id=None, target_user_id=row["id"], entity="benutzer",
                      entity_id=row["id"], action="passwort_zurueckgesetzt",
                      reason="Notfall-Zurücksetzung am Server")
        print(f"Neues Passwort für 'admin': {pw}")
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
