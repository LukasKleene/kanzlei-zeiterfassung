"""Krankmeldung per E-Mail.

Die Kanzlei richtet ein eigenes Postfach ein (z. B. krank@kanzlei.de). Der Server ruft es
regelmäßig per IMAP ab – nur ausgehend, von außen bleibt der Server unerreichbar – und
verarbeitet jede neue Mail genau einmal:

1. Absender einer Person zuordnen: dienstliche Adresse (users.email) oder eine der weiteren
   Adressen (users.email_extra). Unbekannte Absender werden nie eingetragen.
2. Zeitraum aus Betreff und Text lesen („heute“, „bis Freitag“, „vom 14.12. bis 18.12.“ …).
3. Krankheit (oder „Kind krank“) eintragen bzw. eine bestehende Krankmeldung verlängern,
   Partner und die Person im Programm benachrichtigen.

Was sich nicht sicher erkennen lässt, wird nicht eingetragen; die Partner bekommen dann einen
Hinweis mit dem Mailtext und tragen von Hand ein. Jede Mail steht mit Ergebnis in sick_mails.
Das Postfach selbst bleibt unverändert (Mails werden nur gelesen, nicht gelöscht oder als
gelesen markiert).
"""

from __future__ import annotations

import email
import email.policy
import hashlib
import html
import imaplib
import json
import logging
import re
import sqlite3
import ssl
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import getaddresses, parsedate_to_datetime

from . import audit
from .checks import run_checks
from .config import TZ
from .db import Database, get_setting
from .langtag import sync_gaps
from .notify import notify, partner_ids, resolve
from .timeutil import from_db, now_utc, to_db
from .vacation import Request, fmt_d

log = logging.getLogger("zeiterfassung.krankmail")

SOURCE = "E-Mail"                         # erscheint im Protokoll als Herkunft
MAX_PAST_DAYS = 14                        # Beginn höchstens so weit zurück
MAX_FUTURE_DAYS = 14                      # Beginn höchstens so weit voraus
MAX_LENGTH_DAYS = 70                      # längerer Zeitraum = unplausibel, Partner prüfen
TEXT_MAX = 20_000                         # mehr Mailtext wird nicht ausgewertet
BODY_KEEP = 2000                          # so viel Mailtext wird gespeichert

KEYWORDS = re.compile(r"krank|arbeitsunf[äa]hig|\bau\b|\baub\b|krankschreib|krankgeschrieben|"
                      r"attest|fieber|grippe|erk[äa]ltet|unwohl", re.I)
CHILD = re.compile(r"\bkind(es)?\b|\bkinder\b|tochter|sohn|kinderkrank", re.I)

MONTHS = {"januar": 1, "jan": 1, "jänner": 1, "februar": 2, "feb": 2, "märz": 3, "maerz": 3,
          "mär": 3, "april": 4, "apr": 4, "mai": 5, "juni": 6, "jun": 6, "juli": 7, "jul": 7,
          "august": 8, "aug": 8, "september": 9, "sep": 9, "sept": 9, "oktober": 10, "okt": 10,
          "november": 11, "nov": 11, "dezember": 12, "dez": 12}
WEEKDAYS = {"montag": 0, "mo": 0, "dienstag": 1, "di": 1, "mittwoch": 2, "mi": 2,
            "donnerstag": 3, "do": 3, "freitag": 4, "fr": 4, "samstag": 5, "sa": 5,
            "sonntag": 6, "so": 6}

_MONTH_RE = "|".join(sorted(MONTHS, key=len, reverse=True))
_WD_LONG = "montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
TOKEN = re.compile(
    rf"(?P<num>\b(?P<d>\d{{1,2}})\.\s?(?P<m>\d{{1,2}})\.(?:\s?(?P<y>\d{{4}}|\d{{2}})\b)?)"
    rf"|(?P<named>\b(?P<d2>\d{{1,2}})\.\s?(?P<mn>{_MONTH_RE})\.?(?:\s(?P<y2>\d{{4}}))?\b)"
    rf"|(?P<rel>\bübermorgen\b|\buebermorgen\b|\bmorgen\b|\bheute\b)"
    rf"|(?P<wd>\b(?:nächsten?|naechsten?|kommenden?)?\s?(?:{_WD_LONG})\b)"
    rf"|(?P<ende>\bende\s+(?:der|dieser|nächster|naechster)\s+woche\b|\bwochenende\b)",
    re.I)
UNTIL = re.compile(r"(?:\b(?:bis|einschließlich|einschl\.|inkl\.)|[\s.][-–]|^[-–])\s*$", re.I)


# ----------------------------------------------------------------- Mailtext
_BLOCK = re.compile(r"<(script|style)", re.I)
_BLOCK_END = {t: re.compile(rf"</{t}>", re.I) for t in ("script", "style")}


def _without_blocks(text: str) -> str:
    """Entfernt <script>/<style>-Blöcke in einem Durchgang. Ein einzelner regulärer Ausdruck
    bräuchte bei einer böswillig gebauten Mail Stunden und hielte so lange den Server auf."""
    out, pos = [], 0
    while m := _BLOCK.search(text, pos):
        out.append(text[pos:m.start()])
        end = _BLOCK_END[m.group(1).lower()].search(text, m.end())
        if end is None:                      # nie geschlossen: Rest gehört zum Block
            return " ".join(out)
        pos = end.end()
    return " ".join(out + [text[pos:]])


def mail_text(msg: EmailMessage, with_signature: bool = False) -> str:
    """Nur der neue Text der Mail: ohne zitierte Vorgänger und (Standard) ohne Signatur-Anhang."""
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        text = part.get_content()
    except (LookupError, UnicodeError):
        text = part.get_payload(decode=True).decode("latin-1", "replace")
    if part.get_content_type() == "text/html":
        text = _without_blocks(text)
        text = re.sub(r"(?i)<br\s*/?>|</p>|</div>", "\n", text)
        text = html.unescape(re.sub(r"<[^<>]+>", " ", text))
    text = text[:TEXT_MAX]
    lines = []
    for line in text.replace("\r", "").split("\n"):
        s = line.strip()
        if re.match(r"^(-{2,}\s*(original|ursprüngliche)|von:|from:|gesendet:|sent:)", s, re.I) \
                or re.match(r"^(am|on)\s.+(schrieb|wrote).*:$", s, re.I) \
                or (s == "--" and not with_signature):
            break
        if s.startswith(">"):
            continue
        lines.append(line.rstrip())
    return "\n".join(lines).strip()


# ----------------------------------------------------------------- Zeitraum
@dataclass
class _Tok:
    start: int
    end: int
    value: date
    kind: str


def _year_for(d: int, m: int, ref: date) -> date | None:
    """Datum ohne Jahr: das Jahr, in dem es am nächsten an der Mail liegt (Dezember → Januar)."""
    best = None
    for y in (ref.year - 1, ref.year, ref.year + 1):
        try:
            x = date(y, m, d)
        except ValueError:
            continue
        if best is None or abs((x - ref).days) < abs((best - ref).days):
            best = x
    return best


def _tokens(text: str, ref: date) -> list[_Tok]:
    out = []
    for mt in TOKEN.finditer(text):
        g = mt.groupdict()
        val = None
        try:
            if g["num"]:
                d, m = int(g["d"]), int(g["m"])
                if g["y"]:
                    y = int(g["y"])
                    val = date(y + 2000 if y < 100 else y, m, d)
                else:
                    val = _year_for(d, m, ref)
            elif g["named"]:
                d, m = int(g["d2"]), MONTHS[g["mn"].lower()]
                val = date(int(g["y2"]), m, d) if g["y2"] else _year_for(d, m, ref)
            elif g["rel"]:
                w = g["rel"].lower()
                # „Guten Morgen“, „heute Morgen“, „am Morgen“ meinen nicht den nächsten Tag
                if w == "morgen" and re.search(r"\b(guten|heute|am|diesen|jeden|einen)\s+$",
                                               text[max(0, mt.start() - 10):mt.start()], re.I):
                    continue
                val = ref + timedelta(days=2 if w.startswith(("über", "ueber")) else
                                      1 if w == "morgen" else 0)
            elif g["wd"]:
                words = g["wd"].lower().split()
                wd = WEEKDAYS[words[-1]]
                ahead = (wd - ref.weekday()) % 7
                if len(words) > 1:               # „nächsten Montag“: nie heute
                    ahead = ahead or 7
                val = ref + timedelta(days=ahead)
            elif g["ende"]:
                w = g["ende"].lower()
                val = ref + timedelta(days=(4 - ref.weekday()) % 7)
                if "nächst" in w or "naechst" in w:
                    val += timedelta(days=7)
        except ValueError:
            continue
        if val:
            out.append(_Tok(mt.start(), mt.end(), val, next(k for k in ("num", "named", "rel", "wd", "ende") if g[k])))
    return out


def _contiguous(values: list[date]) -> bool:
    """„heute und morgen“, „Freitag und Montag“: lückenlos (Wochenende zählt nicht als Lücke)."""
    for a, b in zip(values, values[1:]):
        d = a + timedelta(days=1)
        while d < b and d.weekday() >= 5:
            d += timedelta(days=1)
        if d != b:
            return False
    return True


def parse_period(text: str, ref: date) -> tuple[date, date] | str:
    """Zeitraum der Krankmeldung. ref = Tag, an dem die Mail geschrieben wurde.

    Gibt (Beginn, Ende) zurück oder einen Text, warum es nicht eindeutig ist.
    """
    toks = _tokens(text, ref)
    start = end = None
    # „bis …“: das erste Datum direkt nach „bis“ ist das Ende
    for i, t in enumerate(toks):
        if UNTIL.search(text[max(0, t.start - 25):t.start]):
            end = t.value
            before = [x for x in toks[:i] if x.start > t.start - 60]
            start = before[-1].value if before else None
            if start is None:
                # „ab 14.12. … bis …“ weiter vorne?
                ab = [x for x in toks[:i] if re.search(r"\b(ab|vom|von|seit)\s*$",
                                                        text[max(0, x.start - 8):x.start], re.I)]
                start = ab[-1].value if ab else ref
            break
    if end is None:
        if toks:
            values = sorted({t.value for t in toks})
            if len(values) > 1 and not _contiguous(values):
                return ("Mehrere Daten ohne „bis“ gefunden (" +
                        ", ".join(fmt_d(v) for v in values[:4]) + ").")
            start, end = values[0], values[-1]
        else:
            start = end = ref
    if start > end:
        return f"Das Ende ({fmt_d(end)}) liegt vor dem Beginn ({fmt_d(start)})."
    if (ref - start).days > MAX_PAST_DAYS:
        return f"Beginn {fmt_d(start)} liegt mehr als {MAX_PAST_DAYS} Tage zurück."
    if (start - ref).days > MAX_FUTURE_DAYS:
        return f"Beginn {fmt_d(start)} liegt mehr als {MAX_FUTURE_DAYS} Tage in der Zukunft."
    if (end - start).days >= MAX_LENGTH_DAYS:
        return f"Zeitraum {fmt_d(start)}–{fmt_d(end)} ist ungewöhnlich lang."
    return start, end


# ----------------------------------------------------------------- Absender
def addresses_of(row) -> set[str]:
    out = set()
    for raw in [row["email"] or "", row["email_extra"] or ""]:
        for a in re.split(r"[\s,;]+", raw):
            if "@" in a:
                out.add(a.strip().lower())
    return out


def find_user(conn: sqlite3.Connection, address: str) -> tuple[sqlite3.Row | None, str | None]:
    address = address.strip().lower()
    hits = [r for r in conn.execute(
        "SELECT * FROM users WHERE deleted_at IS NULL AND "
        "(email IS NOT NULL OR email_extra IS NOT NULL)") if address in addresses_of(r)]
    if len(hits) > 1:
        return None, ("Die Adresse ist bei mehreren Personen hinterlegt: "
                      + ", ".join(r["display_name"] for r in hits) + ".")
    return (hits[0], None) if hits else (None, None)


def sender_check_failed(msg: EmailMessage) -> bool:
    """Hat der Mailanbieter die Absenderprüfung (DMARC/SPF) als fehlgeschlagen vermerkt?

    Maßgeblich ist der oberste Authentication-Results-Kopf – den setzt der eigene Anbieter.
    Fehlt er, wird nichts geprüft (nicht jeder Anbieter setzt ihn)."""
    ar = msg.get_all("Authentication-Results") or []
    if not ar:
        return False
    top = str(ar[0]).lower()
    if "dmarc=pass" in top:
        return False
    return "dmarc=fail" in top or ("spf=fail" in top and "dkim=pass" not in top)


# ----------------------------------------------------------------- Signatur
GREETING = re.compile(r"^\W*(viele\s+|beste\s+|liebe\s+|herzliche\s+|freundliche\s+|schöne\s+)?"
                      r"(grü(ß|ss)e?|gruss|lg|vg|mfg|bg|danke|beste|ciao|tschüss)\b", re.I)


def signature_area(full_text: str) -> str:
    """Grußformel und alles danach (Name, Signatur). Ohne Grußformel: die letzten 8 Zeilen."""
    lines = [l.strip() for l in full_text.split("\n") if l.strip()]
    for i, l in enumerate(lines):
        if GREETING.match(l) or l == "--":
            return "\n".join(lines[i:i + 15])
    return "\n".join(lines[-8:])


def _words(name: str) -> list[str]:
    return [w for w in re.split(r"[\s,]+", name.strip()) if len(w) >= 2]


def _has_word(text: str, word: str) -> bool:
    return re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.I) is not None


def find_by_signature(conn: sqlite3.Connection, area: str,
                      from_name: str = "") -> tuple[sqlite3.Row | None, str]:
    """Person anhand des Namens in Signatur/Grußformel oder im Absendernamen.

    Voller Name (alle Namensteile, Reihenfolge egal) zählt überall in diesem Bereich; der
    Vorname allein nur in einer kurzen Zeile („LG Mia“) und nur, wenn er in der Kanzlei
    eindeutig ist. Gibt (Person, Erklärung) zurück; Person None, wenn nichts eindeutig ist.
    """
    people = conn.execute("SELECT * FROM users WHERE deleted_at IS NULL AND active = 1").fetchall()
    hay = f"{from_name}\n{area}"
    full = [p for p in people if len(_words(p["display_name"])) >= 2
            and all(_has_word(hay, w) for w in _words(p["display_name"]))]
    if len(full) == 1:
        return full[0], "voller Name"
    if len(full) > 1:
        return None, "mehrere Namen gefunden: " + ", ".join(p["display_name"] for p in full)
    short = "\n".join(l for l in hay.split("\n") if 0 < len(l.split()) <= 3)
    firsts: dict[str, list] = {}
    for p in people:
        w = _words(p["display_name"])
        if w:
            firsts.setdefault(w[0].lower(), []).append(p)
    hits = [(f, ps) for f, ps in firsts.items() if _has_word(short, f)]
    if len(hits) == 1 and len(hits[0][1]) == 1:
        p = hits[0][1][0]
        return p, "nur Vorname, in der Kanzlei eindeutig"
    return None, ""


# ----------------------------------------------------------------- Verarbeitung
def message_key(msg: EmailMessage, raw: bytes) -> str:
    mid = (msg.get("Message-ID") or "").strip()
    return mid or "sha256:" + hashlib.sha256(raw).hexdigest()


def _received(msg: EmailMessage) -> datetime:
    try:
        dt = parsedate_to_datetime(msg.get("Date"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TZ)
        # Zukunftsdatum (falsche Uhr beim Absender) nicht übernehmen
        return min(dt, now_utc())
    except (TypeError, ValueError, IndexError):
        return now_utc()


def _period_text(s: date, e: date) -> str:
    return fmt_d(s) if s == e else f"{fmt_d(s)}–{fmt_d(e)}"


def _snippet(text: str, n: int = 300) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    return t if len(t) <= n else t[:n - 1] + "…"


def process_message(conn: sqlite3.Connection, raw: bytes) -> dict:
    """Verarbeitet eine Mail (innerhalb einer Transaktion). Gibt den sick_mails-Eintrag zurück
    oder {"status": "doppelt"}, wenn die Mail schon verarbeitet wurde."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    key = message_key(msg, raw)
    if conn.execute("SELECT 1 FROM sick_mails WHERE message_key = ?", (key,)).fetchone():
        return {"status": "doppelt"}
    received = _received(msg)
    since = from_db(get_setting(conn, "krankmail_aktiv_seit") or None)
    if since and received < since - timedelta(minutes=5):
        return {"status": "doppelt"}          # lag schon vor dem Einschalten im Postfach
    ref = received.astimezone(TZ).date()
    subject = str(msg.get("Subject") or "").strip()[:1000]
    body = mail_text(msg)
    text = f"{subject}\n{body}"
    addrs = [a for _, a in getaddresses([str(msg.get("From") or "")]) if "@" in a]
    sender = addrs[0].lower() if addrs else ""
    rec = {"message_key": key, "received_at": to_db(received), "fetched_at": to_db(now_utc()),
           "sender": sender, "subject": subject[:300],
           "body": mail_text(msg, with_signature=True)[:BODY_KEEP],   # mit Signatur zum Prüfen
           "status": "unklar", "user_id": None, "absence_id": None, "note": None}

    user, why = find_user(conn, sender) if sender else (None, None)
    partners = partner_ids(conn)
    mail_info = f"Mail von {sender or 'unbekannt'} am {received.astimezone(TZ):%d.%m.%Y %H:%M}"

    def unclear(note: str, *, tell: bool = True) -> dict:
        rec["note"] = note
        out = _store(conn, rec)
        if tell:
            who = user["display_name"] if user else sender or "unbekannt"
            notify(conn, partners, kind="krankmeldung_pruefen",
                   title=f"Krankmeldung per E-Mail bitte prüfen: {who}",
                   body=f"Nicht eingetragen: {note} {mail_info}: „{_snippet(text)}“",
                   link="#/urlaub/krankmeldungen", ref=mail_ref(out["id"]))
        return out

    if sender and user is None and not why:
        names = [n for n, a in getaddresses([str(msg.get("From") or "")]) if n]
        cand, how = find_by_signature(conn, signature_area(mail_text(msg, with_signature=True)),
                                      names[0] if names else "")
        if cand is not None:
            return _suggest(conn, rec, cand, how, text, ref, partners, mail_info,
                            sender_check_failed(msg))
    if not sender or user is None:
        rec["status"] = "unbekannt"
        # Werbung/Spam an die Adresse soll die Partner nicht stören: nur melden, wenn es
        # nach einer Krankmeldung aussieht.
        return unclear(why or f"Absender {sender or '(ohne Adresse)'} ist keiner Person "
                       "zugeordnet. Adresse ggf. unter Verwaltung › Person hinterlegen.",
                       tell=bool(why or KEYWORDS.search(text)))
    rec["user_id"] = user["id"]
    if sender_check_failed(msg):
        rec["status"] = "unbekannt"
        return unclear("Der Mailanbieter hat die Absenderprüfung als fehlgeschlagen vermerkt "
                       "(möglicherweise gefälschter Absender).")
    if not user["active"]:
        return unclear(f"{user['display_name']} ist nicht aktiv.")
    if not KEYWORDS.search(text):
        rec["status"] = "ignoriert"
        return unclear("Kein Hinweis auf eine Krankmeldung im Text (z. B. „krank“).")
    period = parse_period(text, ref)
    if isinstance(period, str):
        return unclear(period)
    start, end = period
    type_code = "kind_krank" if CHILD.search(text) else "krank"
    out = _enter(conn, user, partners, start, end, type_code, sender, mail_info, text)
    if isinstance(out, str):
        return unclear(out)
    rec.update(out)
    return _store(conn, rec)


def _suggest(conn, rec: dict, cand, how: str, text: str, ref: date, partners, mail_info: str,
             failed_check: bool) -> dict:
    """Absender unbekannt, aber Signatur passt zu einer Person: nichts eintragen, sondern den
    Partnern zur Bestätigung vorlegen (Entscheidung Alexander 14.12.2026)."""
    rec["status"] = "unklar"
    rec["suggested_user_id"] = cand["id"]
    who = cand["display_name"]
    if not KEYWORDS.search(text):
        rec["status"] = "ignoriert"
        rec["note"] = f"Kein Hinweis auf eine Krankmeldung im Text (Signatur: {who})."
        return _store(conn, rec)
    period = parse_period(text, ref)
    warn = (" Achtung: Der Mailanbieter hat die Absenderprüfung als fehlgeschlagen vermerkt."
            if failed_check else "")
    if isinstance(period, str):
        rec["note"] = (f"Absender unbekannt, laut Signatur {who} ({how}). Zeitraum unklar: "
                       f"{period} Bitte von Hand eintragen.{warn}")
        title = f"Krankmeldung per E-Mail bitte prüfen: {who}?"
    else:
        start, end = period
        rec["type_code"] = "kind_krank" if CHILD.search(text) else "krank"
        rec["period_start"], rec["period_end"] = start.isoformat(), end.isoformat()
        rec["note"] = (f"Absender {rec['sender']} unbekannt, laut Signatur {who} ({how}). "
                       f"Vorschlag: {_period_text(start, end)} – bitte bestätigen.{warn}")
        title = f"Krankmeldung bestätigen: {who} {_period_text(start, end)}"
    out = _store(conn, rec)
    notify(conn, partners, kind="krankmeldung_pruefen", title=title,
           body=f"{rec['note']} {mail_info}: „{_snippet(text)}“", link="#/urlaub/krankmeldungen",
           ref=mail_ref(out["id"]))
    return out


def confirm(conn: sqlite3.Connection, mail_id: int, actor: sqlite3.Row, remember: bool) -> dict:
    """Partner bestätigt einen Signatur-Vorschlag: eintragen, optional Absender merken."""
    m = conn.execute("SELECT * FROM sick_mails WHERE id = ?", (mail_id,)).fetchone()
    if m is None:
        raise LookupError("Mail nicht gefunden.")
    if m["status"] != "unklar" or not m["suggested_user_id"] or not m["period_start"]:
        raise ValueError("Für diese Mail gibt es keinen offenen Vorschlag.")
    user = conn.execute("SELECT * FROM users WHERE id = ?", (m["suggested_user_id"],)).fetchone()
    received = from_db(m["received_at"])
    mail_info = f"Mail von {m['sender']} am {received.astimezone(TZ):%d.%m.%Y %H:%M}"
    text = f"{m['subject'] or ''}\n{m['body'] or ''}"
    out = _enter(conn, user, partner_ids(conn), date.fromisoformat(m["period_start"]),
                 date.fromisoformat(m["period_end"]), m["type_code"] or "krank", m["sender"],
                 mail_info, text, actor=actor)
    if isinstance(out, str):
        raise ValueError(out)
    if remember and m["sender"] and m["sender"] not in addresses_of(user):
        extra = "\n".join(x for x in [user["email_extra"] or "", m["sender"]] if x)
        conn.execute("UPDATE users SET email_extra = ? WHERE id = ?", (extra, user["id"]))
        audit.log(conn, actor_id=actor["id"], target_user_id=user["id"], entity="benutzer",
                  entity_id=user["id"], action="geaendert",
                  old={"email_extra": user["email_extra"]}, new={"email_extra": extra},
                  reason="Absender aus Krankmeldung gemerkt")
        out["note"] += f" Absender {m['sender']} bei {user['display_name']} hinterlegt."
    conn.execute("UPDATE sick_mails SET status = ?, absence_id = ?, user_id = ?, note = ? "
                 "WHERE id = ?", (out["status"], out["absence_id"], user["id"], out["note"],
                                  mail_id))
    resolve(conn, mail_ref(mail_id))
    return out


def dismiss(conn: sqlite3.Connection, mail_id: int, actor: sqlite3.Row) -> None:
    m = conn.execute("SELECT * FROM sick_mails WHERE id = ?", (mail_id,)).fetchone()
    if m is None:
        raise LookupError("Mail nicht gefunden.")
    if m["status"] not in ("unklar", "unbekannt"):
        raise ValueError("Diese Mail ist schon erledigt.")
    conn.execute("UPDATE sick_mails SET status = 'ignoriert', note = ? WHERE id = ?",
                 (f"{m['note'] or ''} Erledigt von {actor['display_name']}.".strip(), mail_id))
    resolve(conn, mail_ref(mail_id))


def _enter(conn, user, partners, start: date, end: date, type_code: str, sender: str,
           mail_info: str, text: str, actor: sqlite3.Row | None = None) -> dict | str:
    """Krankheit eintragen oder anschließende verlängern. Gibt die Felder für sick_mails
    zurück (status, absence_id, note) oder einen Text, warum es nicht geht."""
    actor_id = actor["id"] if actor else None
    by = f" (bestätigt von {actor['display_name']})" if actor else ""
    for month in sorted({start.strftime("%Y-%m"), end.strftime("%Y-%m")}):
        if conn.execute("SELECT 1 FROM period_locks WHERE month = ?", (month,)).fetchone():
            return f"Der Monat {month} ist bereits abgeschlossen."

    # Verlängerung: schon eingetragene Krankheit gleicher Art, die sich überschneidet oder
    # direkt anschließt (auch über ein Wochenende) → Ende/Beginn erweitern statt neu anlegen.
    existing = conn.execute(
        """SELECT * FROM absences WHERE user_id = ? AND type_code = ? AND status = 'genehmigt'
             AND start_date <= ? AND end_date >= ? ORDER BY start_date""",
        (user["id"], type_code, (end + timedelta(days=3)).isoformat(),
         (start - timedelta(days=3)).isoformat())).fetchall()
    existing = [a for a in existing if _adjacent(a, start, end)]
    if existing:
        a = existing[0]
        new_s = min(start, date.fromisoformat(a["start_date"]))
        new_e = max(end, date.fromisoformat(a["end_date"]))
        if (new_s.isoformat(), new_e.isoformat()) == (a["start_date"], a["end_date"]):
            return {"status": "verlaengert", "absence_id": a["id"],
                    "note": f"War schon eingetragen ({_period_text(new_s, new_e)})."}
        req = Request(user_id=user["id"], type_code=type_code, start_date=new_s, end_date=new_e,
                      start_half=bool(a["start_half"]) and new_s == date.fromisoformat(a["start_date"]),
                      end_half=False, exclude_id=a["id"],
                      start_time=a["start_time"] if new_s == date.fromisoformat(a["start_date"]) else None)
        res = run_checks(conn, req)
        if res["errors"]:
            return " ".join(res["errors"])
        conn.execute("UPDATE absences SET start_date = ?, end_date = ?, end_half = 0, "
                     "start_time = ?, end_time = NULL, check_result = ? WHERE id = ?",
                     (new_s.isoformat(), new_e.isoformat(), req.start_time,
                      json.dumps({"problems": res["problems"]}, ensure_ascii=False), a["id"]))
        audit.log(conn, actor_id=actor_id, target_user_id=user["id"], entity="abwesenheit",
                  entity_id=a["id"], action="verlaengert",
                  old={"von": a["start_date"], "bis": a["end_date"]},
                  new={"von": new_s.isoformat(), "bis": new_e.isoformat(), "quelle": SOURCE,
                       "absender": sender})
        _tell(conn, user, partners, a["id"], type_code, new_s, new_e, mail_info, text,
              verb="verlängert" + by)
        return {"status": "verlaengert", "absence_id": a["id"],
                "note": f"Verlängert auf {_period_text(new_s, new_e)}.{by}"}

    req = Request(user_id=user["id"], type_code=type_code, start_date=start, end_date=end)
    res = run_checks(conn, req)
    if res["errors"]:
        return " ".join(res["errors"])
    cur = conn.execute(
        """INSERT INTO absences (user_id, type_code, start_date, end_date, start_half, end_half,
               status, comment, check_result, created_at, created_by)
           VALUES (?, ?, ?, ?, 0, 0, 'genehmigt', ?, ?, ?, ?)""",
        (user["id"], type_code, start.isoformat(), end.isoformat(),
         f"per E-Mail gemeldet ({sender})",
         json.dumps({"problems": res["problems"]}, ensure_ascii=False), to_db(now_utc()), actor_id))
    aid = cur.lastrowid
    audit.log(conn, actor_id=actor_id, target_user_id=user["id"], entity="abwesenheit",
              entity_id=aid, action="eingetragen",
              new={"art": type_code, "von": start.isoformat(), "bis": end.isoformat(),
                   "quelle": SOURCE, "absender": sender})
    _tell(conn, user, partners, aid, type_code, start, end, mail_info, text,
          verb="eingetragen" + by)
    return {"status": "eingetragen", "absence_id": aid,
            "note": f"Eingetragen: {_period_text(start, end)}.{by}"}




def _adjacent(a, start: date, end: date) -> bool:
    a_s, a_e = date.fromisoformat(a["start_date"]), date.fromisoformat(a["end_date"])
    if a_s <= end and a_e >= start:
        return True
    gap = (start - a_e).days if start > a_e else (a_s - end).days
    if gap == 1:
        return True
    # Lücke nur aus Wochenende (z. B. bis Freitag, dann ab Montag)
    first = (a_e if start > a_e else end) + timedelta(days=1)
    return all((first + timedelta(days=i)).weekday() >= 5 for i in range(gap - 1))


def _tell(conn, user, partners, absence_id, type_code, start, end, mail_info, text, *, verb):
    label = "Kind krank" if type_code == "kind_krank" else "Krankmeldung"
    period = _period_text(start, end)
    link = f"#/urlaub/kalender?monat={start:%Y-%m}"
    notify(conn, [p for p in partners if p != user["id"]], kind="krankmeldung",
           title=f"{label} per E-Mail: {user['display_name']} {period}",
           body=f"{verb[0].upper()}{verb[1:]}. Bitte an die Lohnbuchhaltung melden. "
                f"{mail_info}: „{_snippet(text)}“",
           link="#/urlaub/lohn", ref=lohn_ref(absence_id))
    notify(conn, [user["id"]], kind="krankmeldung",
           title=f"Ihre Krankmeldung per E-Mail ist {verb}: {period}",
           body="Gute Besserung! Stimmt etwas nicht, bitte bei der Verwaltung melden.",
           link=link)
    sync_gaps(conn)


def mail_ref(mail_id: int) -> str:
    """Bezug der Bitte „Krankmeldung prüfen“: verschwindet bei allen, sobald erledigt."""
    return f"krankmail:{mail_id}"


def lohn_ref(absence_id: int) -> str:
    """Bezug „an die Lohnbuchhaltung melden“: verschwindet, sobald gemeldet."""
    return f"lohn:{absence_id}"


def _store(conn: sqlite3.Connection, rec: dict) -> dict:
    cols = list(rec)
    cur = conn.execute(f"INSERT INTO sick_mails ({', '.join(cols)}) VALUES "
                       f"({', '.join('?' * len(cols))})", [rec[c] for c in cols])
    return rec | {"id": cur.lastrowid}


# ----------------------------------------------------------------- IMAP
@dataclass
class MailSettings:
    active: bool
    server: str
    port: int
    user: str
    password: str
    folder: str
    minutes: int

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> "MailSettings":
        g = lambda k, d="": get_setting(conn, k) or d   # noqa: E731
        return cls(active=g("krankmail_aktiv") == "1", server=g("krankmail_server"),
                   port=int(g("krankmail_port", "993")), user=g("krankmail_benutzer"),
                   password=g("krankmail_passwort"), folder=g("krankmail_ordner", "INBOX"),
                   minutes=max(1, min(60, int(g("krankmail_minuten", "5")))))

    @property
    def complete(self) -> bool:
        return bool(self.server and self.user and self.password)


class MailError(RuntimeError):
    """Fehler beim Abruf mit verständlicher Erklärung für die Verwaltung."""


def _open(s: MailSettings) -> imaplib.IMAP4:
    if s.port == 143:
        m = imaplib.IMAP4(s.server, s.port, timeout=30)
        m.starttls(ssl_context=ssl.create_default_context())
    else:
        # Ohne eigenen Kontext prüft imaplib das Zertifikat des Servers nicht
        m = imaplib.IMAP4_SSL(s.server, s.port, timeout=30,
                              ssl_context=ssl.create_default_context())
    return m


def _login(m: imaplib.IMAP4, s: MailSettings) -> None:
    try:
        s.password.encode("ascii")
        m.login(s.user, s.password)
    except UnicodeEncodeError:
        # Umlaute/Sonderzeichen im Passwort: LOGIN kann nur ASCII, AUTHENTICATE PLAIN mit UTF-8
        token = b"\0" + s.user.encode("utf-8") + b"\0" + s.password.encode("utf-8")
        m.authenticate("PLAIN", lambda _: token)


def _connect(s: MailSettings) -> imaplib.IMAP4:
    try:
        m = _open(s)
    except Exception as ex:  # noqa: BLE001
        raise MailError(explain(ex, s, "verbinden")) from ex
    try:
        _login(m, s)
    except Exception as ex:  # noqa: BLE001
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass
        raise MailError(explain(ex, s, "anmelden")) from ex
    return m


def explain(ex: BaseException, s: MailSettings, step: str) -> str:
    """Übersetzt technische Fehler in einen Hinweis, was zu prüfen ist."""
    import socket
    raw = f"{type(ex).__name__}: {ex}"
    txt = str(ex).lower()
    if step == "anmelden" and isinstance(ex, imaplib.IMAP4.error):
        hint = ("Anmeldung abgelehnt. Bitte prüfen: Benutzer (meist die volle Mailadresse) und "
                "Passwort; beim Mailanbieter muss IMAP für das Postfach eingeschaltet sein (z. B. "
                "GMX/WEB.DE: Einstellungen › POP3/IMAP Abruf). Gmail und Microsoft/Outlook verlangen "
                "ein App-Passwort bzw. erlauben die einfache Anmeldung nicht mehr.")
        if "disabled" in txt or "basicauth" in txt or "not enabled" in txt:
            hint = ("Der Mailanbieter hat die IMAP-Anmeldung mit Passwort abgeschaltet. IMAP im "
                    "Postfach einschalten bzw. ein App-Passwort verwenden.")
        return f"{hint} (Meldung des Servers: {ex})"
    if isinstance(ex, socket.gaierror) or "getaddrinfo" in txt or "name or service" in txt:
        return (f"Der Server „{s.server}“ wurde nicht gefunden. Bitte die Schreibweise prüfen "
                "(z. B. imap.ionos.de) und ob der Server-PC ins Internet kommt bzw. Namen "
                f"auflösen kann (DNS). ({raw})")
    if isinstance(ex, (TimeoutError, socket.timeout)) or "timed out" in txt or "10060" in txt:
        return (f"Keine Antwort von {s.server}:{s.port}. Meist blockiert eine Firewall (Windows "
                f"oder Router) ausgehende Verbindungen auf Port {s.port}, oder der Server-PC hat "
                f"keinen Internetzugang. ({raw})")
    if isinstance(ex, ConnectionRefusedError) or "10061" in txt or "refused" in txt:
        return (f"{s.server} lehnt Verbindungen auf Port {s.port} ab. Für IMAP mit SSL ist der "
                f"Port 993 üblich (143 nur mit STARTTLS; 995 ist POP3 und geht nicht). ({raw})")
    if isinstance(ex, ssl.SSLCertVerificationError) or "certificate" in txt:
        return ("Das Zertifikat des Mailservers konnte nicht geprüft werden. Bitte den genauen "
                "Servernamen aus der Anleitung des Anbieters verwenden; ein Virenscanner mit "
                f"Mail-/SSL-Prüfung kann das ebenfalls auslösen. ({raw})")
    if isinstance(ex, ssl.SSLError) or "wrong version number" in txt:
        return (f"Verschlüsselung passt nicht zum Port {s.port}. Port 993 = SSL, Port 143 = "
                f"STARTTLS. ({raw})")
    return f"Abruf fehlgeschlagen beim {step.capitalize()}: {raw}"


def fetch_new(s: MailSettings, days: int = 7) -> list[bytes]:
    """Holt die Mails der letzten Tage (nur lesen: BODY.PEEK lässt sie ungelesen)."""
    m = _connect(s)
    try:
        _select(m, s)
        d = now_utc().astimezone(TZ).date() - timedelta(days=days)
        # Monatsnamen fest englisch (IMAP-Vorgabe) – nicht von der Spracheinstellung abhängig
        since = f"{d.day:02d}-{IMAP_MONTHS[d.month - 1]}-{d.year}"
        typ, data = m.uid("SEARCH", None, "SINCE", since)
        out = []
        for uid in (data[0] or b"").split():
            typ, parts = m.uid("FETCH", uid, "(BODY.PEEK[])")
            for p in parts or []:
                if isinstance(p, tuple):
                    out.append(p[1])
        return out
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass


IMAP_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _select(m: imaplib.IMAP4, s: MailSettings) -> list:
    try:
        typ, data = m.select(_quote(s.folder), readonly=True)
    except imaplib.IMAP4.error as ex:
        typ, data = "NO", [str(ex).encode()]
    if typ != "OK":
        raise MailError(f"Ordner „{s.folder}“ nicht gefunden. Für den Posteingang „INBOX“ "
                        f"eintragen. (Meldung des Servers: {data[0]!r})")
    return data


def _quote(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def test_connection(s: MailSettings) -> str:
    m = _connect(s)
    try:
        data = _select(m, s)
        return f"Verbindung in Ordnung, {int(data[0])} Mail(s) im Ordner „{s.folder}“."
    finally:
        try:
            m.logout()
        except Exception:  # noqa: BLE001
            pass


_run_lock = threading.Lock()


def poll_once(db: Database) -> list[dict]:
    """Einmal abrufen und verarbeiten. Gibt die neu verarbeiteten Mails zurück."""
    with _run_lock:
        with db.conn() as c:
            s = MailSettings.load(c)
        if not s.complete:
            raise RuntimeError("Zugangsdaten für das Postfach fehlen.")
        results = []
        try:
            raws = fetch_new(s)
        except MailError:
            raise
        except Exception as ex:  # noqa: BLE001
            raise MailError(explain(ex, s, "abrufen")) from ex
        for raw in raws:
            try:
                with db.tx() as c:
                    r = process_message(c, raw)
            except Exception:  # noqa: BLE001 – eine kaputte Mail darf den Rest nicht aufhalten
                log.exception("Krankmeldungs-Mail konnte nicht verarbeitet werden")
                continue
            if r.get("status") != "doppelt":
                results.append(r)
        with db.tx() as c:
            c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES "
                      "('krankmail_letzter_abruf', ?), ('krankmail_letzter_fehler', '')",
                      (to_db(now_utc()),))
        return results


class KrankMailThread(threading.Thread):
    """Ruft das Postfach im eingestellten Abstand ab, solange es eingeschaltet ist."""

    def __init__(self, db: Database):
        super().__init__(daemon=True, name="krankmail")
        self.db = db
        self.stop_event = threading.Event()

    def run(self) -> None:
        self.stop_event.wait(60)
        while not self.stop_event.is_set():
            wait = 300
            try:
                with self.db.conn() as c:
                    s = MailSettings.load(c)
                wait = s.minutes * 60
                if s.active and s.complete:
                    poll_once(self.db)
            except Exception as ex:  # noqa: BLE001 – Abruf darf den Server nie stoppen
                log.warning("Abruf Krankmeldungen fehlgeschlagen: %s", ex,
                            exc_info=not isinstance(ex, MailError))
                try:
                    with self.db.tx() as c:
                        c.execute("INSERT OR REPLACE INTO settings (key, value) VALUES "
                                  "('krankmail_letzter_fehler', ?)",
                                  (f"{to_db(now_utc())} {ex}"[:500],))
                except Exception:  # noqa: BLE001
                    pass
            self.stop_event.wait(wait)


# ----------------------------------------------------------------- Nachbearbeiten
def _mail_ctx(m) -> tuple[str, str]:
    received = from_db(m["received_at"])
    info = f"Mail von {m['sender'] or 'unbekannt'} am {received.astimezone(TZ):%d.%m.%Y %H:%M}"
    return info, f"{m['subject'] or ''}\n{m['body'] or ''}"


def _remember(conn, user, sender: str | None, actor) -> str:
    if not sender or sender in addresses_of(user):
        return ""
    extra = "\n".join(x for x in [user["email_extra"] or "", sender] if x)
    conn.execute("UPDATE users SET email_extra = ? WHERE id = ?", (extra, user["id"]))
    audit.log(conn, actor_id=actor["id"], target_user_id=user["id"], entity="benutzer",
              entity_id=user["id"], action="geaendert", old={"email_extra": user["email_extra"]},
              new={"email_extra": extra}, reason="Absender aus Krankmeldung gemerkt")
    return f" Absender {sender} bei {user['display_name']} hinterlegt."


def edit(conn: sqlite3.Connection, mail_id: int, actor: sqlite3.Row, *, user_id: int,
         type_code: str, start: date, end: date, remember: bool = False,
         may_create: bool = True) -> dict:
    """Verarbeitete Krankmeldung korrigieren (Person, Art, Zeitraum) oder – wenn noch nichts
    eingetragen ist (unklar, verworfen, unbekannter Absender) – jetzt eintragen."""
    m = conn.execute("SELECT * FROM sick_mails WHERE id = ?", (mail_id,)).fetchone()
    if m is None:
        raise LookupError("Mail nicht gefunden.")
    if type_code not in ("krank", "kind_krank"):
        raise ValueError("Unbekannte Art.")
    if end < start:
        raise ValueError("Das Ende liegt vor dem Beginn.")
    user = conn.execute("SELECT * FROM users WHERE id = ? AND deleted_at IS NULL",
                        (user_id,)).fetchone()
    if user is None:
        raise ValueError("Unbekannte Person.")
    a = conn.execute("SELECT * FROM absences WHERE id = ? AND status = 'genehmigt'",
                     (m["absence_id"],)).fetchone() if m["absence_id"] else None
    by = actor["display_name"]
    if a is None:
        if not may_create:
            raise PermissionError("Noch nicht eingetragene Krankmeldungen tragen Partner ein.")
        info, text = _mail_ctx(m)
        out = _enter(conn, user, partner_ids(conn), start, end, type_code, m["sender"] or "",
                     info, text, actor=actor)
        if isinstance(out, str):
            raise ValueError(out)
        if remember:
            out["note"] += _remember(conn, user, m["sender"], actor)
        conn.execute("UPDATE sick_mails SET status = ?, absence_id = ?, user_id = ?, note = ? "
                     "WHERE id = ?", (out["status"], out["absence_id"], user["id"], out["note"],
                                      mail_id))
        resolve(conn, mail_ref(mail_id))
        return out
    old_user = conn.execute("SELECT * FROM users WHERE id = ?", (a["user_id"],)).fetchone()
    old_s, old_e = date.fromisoformat(a["start_date"]), date.fromisoformat(a["end_date"])
    for month in sorted({d.strftime("%Y-%m") for d in (start, end, old_s, old_e)}):
        if conn.execute("SELECT 1 FROM period_locks WHERE month = ?", (month,)).fetchone():
            raise ValueError(f"Der Monat {month} ist bereits abgeschlossen.")
    res = run_checks(conn, Request(user_id=user["id"], type_code=type_code, start_date=start,
                                   end_date=end, exclude_id=a["id"]))
    if res["errors"]:
        raise ValueError(" ".join(res["errors"]))
    conn.execute("""UPDATE absences SET user_id = ?, type_code = ?, start_date = ?, end_date = ?,
                        start_half = 0, end_half = 0, start_time = NULL, end_time = NULL,
                        check_result = ? WHERE id = ?""",
                 (user["id"], type_code, start.isoformat(), end.isoformat(),
                  json.dumps({"problems": res["problems"]}, ensure_ascii=False), a["id"]))
    audit.log(conn, actor_id=actor["id"], target_user_id=user["id"], entity="abwesenheit",
              entity_id=a["id"], action="geaendert",
              old={"person": old_user["display_name"], "art": a["type_code"],
                   "von": a["start_date"], "bis": a["end_date"]},
              new={"person": user["display_name"], "art": type_code, "von": start.isoformat(),
                   "bis": end.isoformat(), "quelle": SOURCE})
    period = _period_text(start, end)
    link = f"#/urlaub/kalender?monat={start:%Y-%m}"
    notify(conn, [user["id"]], kind="krankmeldung",
           title=f"Ihre Krankmeldung wurde von {by} angepasst: {period}", link=link)
    if old_user["id"] != user["id"]:
        notify(conn, [old_user["id"]], kind="krankmeldung",
               title=f"{by} hat eine falsch zugeordnete Krankmeldung bei Ihnen entfernt "
                     f"({_period_text(old_s, old_e)}).")
    note = f"Geändert von {by}: {user['display_name']}, {period}."
    if remember:
        note += _remember(conn, user, m["sender"], actor)
    conn.execute("UPDATE sick_mails SET user_id = ?, note = ? WHERE absence_id = ?",
                 (user["id"], note, a["id"]))
    resolve(conn, mail_ref(mail_id))
    sync_gaps(conn)
    return {"status": m["status"], "absence_id": a["id"], "note": note}


def withdraw(conn: sqlite3.Connection, mail_id: int, actor: sqlite3.Row) -> dict:
    """Eingetragene Krankmeldung zurücknehmen (z. B. falsch erkannt)."""
    m = conn.execute("SELECT * FROM sick_mails WHERE id = ?", (mail_id,)).fetchone()
    if m is None:
        raise LookupError("Mail nicht gefunden.")
    a = conn.execute("SELECT * FROM absences WHERE id = ? AND status = 'genehmigt'",
                     (m["absence_id"],)).fetchone() if m["absence_id"] else None
    if a is None:
        raise ValueError("Zu dieser Mail ist nichts eingetragen.")
    for month in sorted({a["start_date"][:7], a["end_date"][:7]}):
        if conn.execute("SELECT 1 FROM period_locks WHERE month = ?", (month,)).fetchone():
            raise ValueError(f"Der Monat {month} ist bereits abgeschlossen.")
    conn.execute("UPDATE absences SET status = 'storniert' WHERE id = ?", (a["id"],))
    audit.log(conn, actor_id=actor["id"], target_user_id=a["user_id"], entity="abwesenheit",
              entity_id=a["id"], action="storniert",
              old={"art": a["type_code"], "von": a["start_date"], "bis": a["end_date"]},
              reason="Krankmeldung per E-Mail zurückgenommen")
    period = _period_text(date.fromisoformat(a["start_date"]), date.fromisoformat(a["end_date"]))
    notify(conn, [a["user_id"]], kind="krankmeldung",
           title=f"{actor['display_name']} hat Ihre Krankmeldung zurückgenommen: {period}")
    note = f"Zurückgenommen von {actor['display_name']} ({period})."
    sync_gaps(conn)
    conn.execute("UPDATE sick_mails SET status = 'ignoriert', note = ? WHERE absence_id = ?",
                 (note, a["id"]))
    resolve(conn, mail_ref(mail_id))
    return {"status": "ignoriert", "note": note}
