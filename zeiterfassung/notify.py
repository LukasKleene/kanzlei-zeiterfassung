"""Benachrichtigungen.

Zunächst nur im Programm (Glocke oben rechts). Für den späteren E-Mail-Versand ist alles
vorbereitet: Jede Nachricht steht in der Tabelle notifications; die Spalte emailed_at ist leer,
solange keine E-Mail verschickt wurde, und users.email enthält die Adresse. Ein späterer
Versand-Dienst muss nur Nachrichten mit emailed_at IS NULL abholen, verschicken und
emailed_at setzen – an den Stellen, die Nachrichten erzeugen, ändert sich nichts.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable

from .timeutil import now_utc, to_db


def notify(conn: sqlite3.Connection, user_ids: Iterable[int], *, kind: str, title: str,
           body: str | None = None, link: str | None = None) -> None:
    now = to_db(now_utc())
    for uid in set(user_ids):
        conn.execute(
            "INSERT INTO notifications (user_id, created_at, kind, title, body, link) "
            "VALUES (?, ?, ?, ?, ?, ?)", (uid, now, kind, title, body, link))


def partner_ids(conn: sqlite3.Connection, exclude: int | None = None) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT id FROM users WHERE role = 'partner' AND active = 1 AND id != ?",
        (exclude or -1,))]
