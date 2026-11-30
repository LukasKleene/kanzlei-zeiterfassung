"""Änderungsprotokoll (für Partner einsehbar, unveränderlich)."""

from __future__ import annotations

import json
import sqlite3

from .timeutil import now_utc, to_db


def log(conn: sqlite3.Connection, *, actor_id: int | None, target_user_id: int | None,
        entity: str, entity_id: int | None, action: str,
        old: dict | None = None, new: dict | None = None, reason: str | None = None) -> None:
    conn.execute(
        """INSERT INTO audit_log (created_at, actor_id, target_user_id, entity, entity_id,
                                  action, old_json, new_json, reason)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (to_db(now_utc()), actor_id, target_user_id, entity, entity_id, action,
         json.dumps(old, ensure_ascii=False) if old is not None else None,
         json.dumps(new, ensure_ascii=False) if new is not None else None,
         reason),
    )
