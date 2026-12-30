"""Benachrichtigungen.

Jede Nachricht steht in der Tabelle notifications und erscheint im Programm (Glocke oben
rechts). Partner können sie zusätzlich per E-Mail bekommen: MAIL_CATEGORIES fasst die Arten (kind)
zu Ereignissen zusammen, die je Partner einstellbar sind. notify() merkt nur vor (mail_pending),
verschickt wird im Hintergrund (partnermail.py) – ein Mailserver-Ausfall hält also nichts auf.

Nachrichten, die um eine Bearbeitung bitten (neuer Antrag, Vertretungsanfrage,
Korrekturantrag), tragen in ref, worauf sie sich beziehen. Sobald das erledigt ist – egal
von wem –, löscht resolve() sie bei allen Empfängern. Das Ergebnis (z. B. „genehmigt“ an
die antragstellende Person) ist eine eigene Nachricht ohne ref und bleibt stehen.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Iterable

from .timeutil import now_utc, to_db

# Ereignisse für die E-Mail an Partner: Schlüssel -> (Bezeichnung, Text in der Mail, Arten).
# Was in keiner Zeile steht, zählt zu „eigene“ (Entscheidungen und Vertretungen, die den Partner
# selbst betreffen).
MAIL_CATEGORIES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "antrag": ("Neuer Urlaubs- oder Abwesenheitsantrag", "Neuer Antrag wartet auf Entscheidung",
               ("antrag_neu",)),
    "korrektur": ("Neuer Korrekturantrag zur Arbeitszeit",
                  "Neuer Korrekturantrag wartet auf Entscheidung", ("korrektur_neu",)),
    "storno": ("Urlaub oder Antrag storniert", "Abwesenheit oder Antrag storniert",
               ("storniert",)),
    "krank": ("Neue Krankmeldung", "Neue Krankmeldung", ("krankmeldung",)),
    "krank_pruefen": ("Krankmeldung per E-Mail muss geprüft werden",
                      "Krankmeldung per E-Mail bitte prüfen", ("krankmeldung_pruefen",)),
    "vergessen": ("Vergessenes Ausstempeln nachgetragen", "Vergessenes Ausstempeln nachgetragen",
                  ("vergessen",)),
    "ausbildung": ("Langer Tag der Auszubildenden unbesetzt oder getauscht",
                   "Langer Tag der Auszubildenden: Neuigkeit",
                   ("langer_tag_offen", "tausch_info")),
    "resturlaub": ("Übersicht Resturlaub zum Jahresbeginn", "Übersicht Resturlaub liegt vor",
                   ("urlaub_verfall_uebersicht",)),
    "sicherheit": ("Partnerkonten und Wiederherstellung einer Datensicherung",
                   "Hinweis zu Partnerkonten oder Datensicherung",
                   ("partnerkonto", "wiederherstellung", "datenexport")),
    "eigene": ("Eigene Anträge und Vertretungsanfragen an den Partner",
               "Nachricht zu eigenem Antrag oder Vertretung", ()),
}
_CATEGORY = {k: cat for cat, (_, _, kinds) in MAIL_CATEGORIES.items() for k in kinds}


def mail_category(kind: str) -> str:
    return _CATEGORY.get(kind, "eigene")


def notify(conn: sqlite3.Connection, user_ids: Iterable[int], *, kind: str, title: str,
           body: str | None = None, link: str | None = None, ref: str | None = None) -> None:
    now = to_db(now_utc())
    for uid in set(user_ids):
        conn.execute(
            "INSERT INTO notifications (user_id, created_at, kind, title, body, link, ref, "
            "mail_pending) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (uid, now, kind, title, body, link, ref, int(_wants_mail(conn, uid, kind))))


def _wants_mail(conn: sqlite3.Connection, user_id: int, kind: str) -> bool:
    row = conn.execute("SELECT p.modes FROM mail_prefs p JOIN users u ON u.id = p.user_id "
                       "WHERE p.user_id = ? AND u.role = 'partner' AND u.active = 1",
                       (user_id,)).fetchone()
    return row is not None and json.loads(row[0]).get(mail_category(kind), "aus") != "aus"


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
