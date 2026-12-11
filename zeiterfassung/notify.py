"""Benachrichtigungen.

Zunächst nur im Programm (Glocke oben rechts). Für den späteren E-Mail-Versand ist alles
vorbereitet: Jede Nachricht steht in der Tabelle notifications; die Spalte emailed_at ist leer,
solange keine E-Mail verschickt wurde, und users.email enthält die Adresse. Ein späterer
Versand-Dienst muss nur Nachrichten mit emailed_at IS NULL abholen, verschicken und
emailed_at setzen – an den Stellen, die Nachrichten erzeugen, ändert sich nichts.

Nachrichten, die um eine Bearbeitung bitten (neuer Antrag, Vertretungsanfrage,
Korrekturantrag), tragen in ref, worauf sie sich beziehen. Sobald das erledigt ist – egal
von wem –, löscht resolve() sie bei allen Empfängern. Das Ergebnis (z. B. „genehmigt“ an
die antragstellende Person) ist eine eigene Nachricht ohne ref und bleibt stehen.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable

from .timeutil import now_utc, to_db


def notify(conn: sqlite3.Connection, user_ids: Iterable[int], *, kind: str, title: str,
           body: str | None = None, link: str | None = None, ref: str | None = None) -> None:
    now = to_db(now_utc())
    for uid in set(user_ids):
        conn.execute(
            "INSERT INTO notifications (user_id, created_at, kind, title, body, link, ref) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)", (uid, now, kind, title, body, link, ref))


def resolve(conn: sqlite3.Connection, ref: str, *, kinds: Iterable[str] | None = None,
            user_ids: Iterable[int] | None = None) -> None:
    """Erledigte Bitten (Nachrichten mit diesem ref) löschen – bei allen oder bei user_ids."""
    sql, params = "DELETE FROM notifications WHERE ref = ?", [ref]
    if kinds is not None:
        kinds = list(kinds)
        sql += f" AND kind IN ({', '.join('?' * len(kinds))})"
        params += kinds
    if user_ids is not None:
        user_ids = list(user_ids)
        if not user_ids:
            return
        sql += f" AND user_id IN ({', '.join('?' * len(user_ids))})"
        params += user_ids
    conn.execute(sql, params)


def partner_ids(conn: sqlite3.Connection, exclude: int | None = None) -> list[int]:
    return [r[0] for r in conn.execute(
        "SELECT id FROM users WHERE role = 'partner' AND active = 1 AND id != ?",
        (exclude or -1,))]
