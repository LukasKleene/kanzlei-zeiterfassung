"""Verfall des Resturlaubs nur nach Hinweis.

Ablauf (Wunsch der Kanzlei, Annahmen 64–67):
  - Ab dem 01.01. sehen die Partner eine Übersicht aller Personen mit Übertrag aus dem Vorjahr
    (Urlaub › Resturlaub) und bekommen dazu einmal im Jahr eine Meldung.
  - Je Person: „hinweisen“ (die Person bekommt eine Meldung im Programm, der Zeitpunkt wird
    gespeichert) oder „nicht melden“. Dazu Sammelknöpfe für alle noch offenen Personen.
  - Nur bei hingewiesenen Personen verfällt der Übertrag am Stichtag (Standard 31.03.).
    Ohne Hinweis – „nicht melden“ oder noch nicht entschieden – verfällt nichts.
  - Ein Hinweis ist nur bis zum Stichtag möglich und kann nicht zurückgenommen werden;
    „nicht melden“ kann bis zum Stichtag noch in „hinweisen“ geändert werden.
"""

from __future__ import annotations

import sqlite3
from datetime import date

from . import audit
from .db import get_setting
from .notify import notify, partner_ids
from .timeutil import from_db, local_today, now_utc, to_db, to_local_str
from .vacation import Person, fmt_days

REMINDER_KEY = "verfall_uebersicht_jahr"


def expiry_date(conn: sqlite3.Connection, year: int) -> date | None:
    s = get_setting(conn, "urlaub_verfall_stichtag") or ""
    if not s:
        return None
    mm, dd = (int(x) for x in s.split("-"))
    return date(year, mm, dd)


def candidates(conn: sqlite3.Connection, year: int, today: date | None = None) -> list[dict]:
    """Alle aktiven Personen mit Übertrag ins Jahr `year` und ihre Entscheidung."""
    today = today or local_today()
    out = []
    users = conn.execute("SELECT id FROM users WHERE active = 1 ORDER BY display_name").fetchall()
    for u in users:
        p = Person(conn, u["id"])
        acc = p.account(year, today=today, assume_notice=True)
        if acc["carried_over"] <= 0:
            continue
        n = conn.execute(
            """SELECT n.*, d.display_name AS decided_by_name FROM vacation_expiry_notices n
               LEFT JOIN users d ON d.id = n.decided_by WHERE n.user_id = ? AND n.year = ?""",
            (u["id"], year)).fetchone()
        out.append({
            "user_id": u["id"], "display_name": p.user["display_name"],
            "carried_over": acc["carried_over"],
            "carryover_used": acc["carryover_used"],
            # offen = würde am Stichtag verfallen (bzw. wäre verfallen), wenn hingewiesen
            "open": acc["carryover_will_expire"] or acc["carryover_expired"],
            "decision": n["decision"] if n else None,
            "decided_by_name": n["decided_by_name"] if n else None,
            "decided_at": to_local_str(from_db(n["decided_at"])) if n else None,
            "notified_at": to_local_str(from_db(n["notified_at"])) if n and n["notified_at"] else None,
            "notice_days": n["days"] if n else None,
        })
    return out


def decide(conn: sqlite3.Connection, *, actor_id: int, year: int, user_id: int,
           decision: str, today: date | None = None) -> dict:
    """Entscheidung für eine Person speichern; bei „hinweisen“ Meldung an die Person."""
    today = today or local_today()
    exp = expiry_date(conn, year)
    if exp is None:
        raise ValueError("Es ist kein Verfall-Stichtag eingestellt – Resturlaub verfällt nicht.")
    if today > exp:
        raise ValueError(f"Der Stichtag {exp:%d.%m.%Y} ist vorbei. Ein Hinweis ist nicht mehr "
                         "möglich; der Resturlaub verfällt nicht.")
    old = conn.execute("SELECT * FROM vacation_expiry_notices WHERE user_id = ? AND year = ?",
                       (user_id, year)).fetchone()
    if old and old["decision"] == "hinweisen":
        if decision == "hinweisen":
            return dict(old)                   # schon hingewiesen – nichts zu tun
        raise ValueError("Die Person wurde bereits hingewiesen; das lässt sich nicht zurücknehmen.")
    if old and old["decision"] == decision:
        return dict(old)
    p = Person(conn, user_id)
    acc = p.account(year, today=today, assume_notice=True)
    days = acc["carryover_will_expire"]
    now = to_db(now_utc())
    notified = now if decision == "hinweisen" else None
    conn.execute(
        """INSERT INTO vacation_expiry_notices (user_id, year, decision, days, decided_by,
               decided_at, notified_at) VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT (user_id, year) DO UPDATE SET decision = excluded.decision,
               days = excluded.days, decided_by = excluded.decided_by,
               decided_at = excluded.decided_at, notified_at = excluded.notified_at""",
        (user_id, year, decision, days, actor_id, now, notified))
    if decision == "hinweisen":
        notify(conn, [user_id], kind="urlaub_verfall",
               title=f"Hinweis: Ihr Resturlaub verfällt am {exp:%d.%m.%Y}",
               body=(f"Sie haben noch {fmt_days(days)} Tag(e) Urlaub aus {year - 1}. Bitte "
                     f"beantragen und nehmen Sie diesen Urlaub bis zum {exp:%d.%m.%Y}. "
                     "Danach verfällt er."),
               link="#/urlaub")
    audit.log(conn, actor_id=actor_id, target_user_id=user_id, entity="urlaubskonto",
              entity_id=None,
              action="verfall_hinweis" if decision == "hinweisen" else "verfall_nicht_melden",
              old={"entscheidung": old["decision"]} if old else None,
              new={"jahr": year, "entscheidung": decision, "offene_tage": days,
                   "stichtag": exp.isoformat()})
    return {"user_id": user_id, "year": year, "decision": decision, "days": days}


def expiry_reminder(conn: sqlite3.Connection, today: date | None = None) -> bool:
    """Einmal im Jahr (ab 01.01.) die Partner auf die Resturlaub-Übersicht hinweisen."""
    today = today or local_today()
    year = today.year
    if (get_setting(conn, REMINDER_KEY) or "") >= str(year):
        return False
    exp = expiry_date(conn, year)
    if exp is None or today > exp:
        return False
    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                 (REMINDER_KEY, str(year)))
    open_ = [c for c in candidates(conn, year, today) if c["decision"] is None and c["open"] > 0]
    if not open_:
        return False
    notify(conn, partner_ids(conn), kind="urlaub_verfall_uebersicht",
           title=f"Resturlaub aus {year - 1}: {len(open_)} Person(en) hinweisen?",
           body=(f"Resturlaub verfällt am {exp:%d.%m.%Y} nur bei Personen, die Sie darauf "
                 "hinweisen. Bitte in der Übersicht entscheiden."),
           link="#/urlaub/resturlaub")
    return True
