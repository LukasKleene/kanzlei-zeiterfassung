"""Krankmeldungen an die Lohnbuchhaltung per E-Mail.

Partner/Verwaltung sehen unter Urlaub › Lohnbuchhaltung alle Krankheitstage (Krankheit und
Kind krank) mit Stand der Meldung: noch nicht gemeldet, gemeldet, geändert seit Meldung,
storniert nach Meldung. Je Eintrag gibt es eine vorgefertigte Mail (Name, Personalnummer, Art,
Zeitraum, Arbeitstage) nach änderbarer Vorlage (lohnvorlage.py), die vor dem Versand angepasst
werden kann. Versand über SMTP beim
Mailanbieter (nur ausgehend); ohne eigene SMTP-Zugangsdaten wird der Zugang des
Krankmeldungs-Postfachs verwendet. Nichts wird automatisch verschickt.
"""

from __future__ import annotations

import re
import smtplib
import socket
import ssl
import sqlite3
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from . import lohnvorlage
from .db import get_setting
from .timeutil import from_db, now_utc, to_db, to_local_str
from .vacation import Person, fmt_d, fmt_days

SICK_TYPES = ("krank", "kind_krank")
TYPE_TEXT = {"krank": "Arbeitsunfähigkeit (Krankheit)",
             "kind_krank": "Kind krank (Freistellung wegen Erkrankung des Kindes, § 45 SGB V)"}


def split_addresses(raw: str | None) -> list[str]:
    out = []
    for a in re.split(r"[\s,;]+", raw or ""):
        a = a.strip()
        if a and a.lower() not in (x.lower() for x in out):
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", a):
                raise ValueError(f"„{a}“ ist keine gültige E-Mail-Adresse.")
            out.append(a)
    return out


# ----------------------------------------------------------------- Stand je Abwesenheit
def last_report(conn: sqlite3.Connection, absence_id: int):
    return conn.execute("SELECT r.*, u.display_name AS sent_by_name FROM payroll_reports r "
                        "LEFT JOIN users u ON u.id = r.sent_by WHERE r.absence_id = ? "
                        "ORDER BY r.sent_at DESC, r.id DESC LIMIT 1", (absence_id,)).fetchone()


def state_of(a, rep) -> str:
    """offen | gemeldet | geaendert | storniert (nach Meldung) | erledigt (Storno gemeldet)."""
    if rep is None:
        return "offen"
    if a["status"] == "storniert":
        return "erledigt" if rep["kind"] == "storno" else "storniert"
    if rep["kind"] == "storno" or (rep["user_id"], rep["type_code"], rep["start_date"],
                                   rep["end_date"]) != (a["user_id"], a["type_code"],
                                                        a["start_date"], a["end_date"]):
        return "geaendert"
    return "gemeldet"


def _period(s: str, e: str) -> str:
    return fmt_d(s) if s == e else f"{fmt_d(s)} bis {fmt_d(e)}"


def _kind_of(state: str, rep) -> str:
    """Art der nächsten Mail; bei „erneut senden“ dieselbe Art wie zuletzt."""
    if state == "offen":
        return "meldung"
    if state == "storniert":
        return "storno"
    if state == "geaendert":
        return "meldung" if rep["kind"] == "storno" else "aenderung"
    return rep["kind"]


def _previous(conn: sqlite3.Connection, a):
    """Letzte Meldung mit anderen Angaben als jetzt (auch beim erneuten Senden einer Änderung)."""
    return conn.execute(
        """SELECT * FROM payroll_reports WHERE absence_id = ? AND kind != 'storno'
             AND NOT (user_id = ? AND type_code = ? AND start_date = ? AND end_date = ?)
           ORDER BY sent_at DESC, id DESC LIMIT 1""",
        (a["id"], a["user_id"], a["type_code"], a["start_date"], a["end_date"])).fetchone()


def draft(conn: sqlite3.Connection, a, rep=None, sender_name: str = "") -> dict:
    """Mail für eine Abwesenheit (Zeile aus absences mit Personendaten) aus der Vorlage."""
    kind = _kind_of(state_of(a, rep), rep)
    person = conn.execute("SELECT * FROM users WHERE id = ?", (a["user_id"],)).fetchone()
    pnr = person["personnel_number"]
    name = person["display_name"]
    before = "–"
    prev = _previous(conn, a) if rep is not None else None
    if prev is not None:
        before = _period(prev["start_date"], prev["end_date"])
        if prev["type_code"] != a["type_code"]:
            before += f" ({TYPE_TEXT.get(prev['type_code'], prev['type_code'])})"
    values = {
        "Name": name,
        "Name mit Personalnummer": name + (f" (Pers.-Nr. {pnr})" if pnr else ""),
        "Personalnummer": pnr or "–",
        "Art": TYPE_TEXT.get(a["type_code"], a["type_code"]),
        "Zeitraum": _period(a["start_date"], a["end_date"]),
        "Von": fmt_d(a["start_date"]),
        "Bis": fmt_d(a["end_date"]),
        "Arbeitstage": fmt_days(sum(Person(conn, a["user_id"]).days_of(a).values())),
        "Bisher gemeldet": before,
        "Kanzlei": get_setting(conn, "kanzlei_name") or "Kanzlei",
        "Bearbeitet von": sender_name,
    }
    tpl = lohnvorlage.load(conn, kind)
    return {"kind": kind,
            "subject": " ".join(lohnvorlage.fill(tpl["betreff"], values).split()),
            "body": lohnvorlage.fill(tpl["text"], values),
            "to": split_addresses(get_setting(conn, "lohn_empfaenger")),
            "cc": split_addresses(get_setting(conn, "lohn_cc"))}


# ----------------------------------------------------------------- SMTP
@dataclass
class SmtpSettings:
    server: str
    port: int
    user: str
    password: str
    sender: str

    @classmethod
    def load(cls, conn: sqlite3.Connection) -> "SmtpSettings":
        g = lambda k, d="": get_setting(conn, k) or d   # noqa: E731
        user = g("smtp_benutzer") or g("krankmail_benutzer")
        pw = g("smtp_passwort") if g("smtp_benutzer") else g("krankmail_passwort")
        return cls(server=g("smtp_server"), port=int(g("smtp_port", "587")), user=user,
                   password=pw, sender=g("smtp_absender") or user)

    @property
    def complete(self) -> bool:
        return bool(self.server and self.user and self.password and self.sender)


class SendError(RuntimeError):
    pass


def _explain(ex: BaseException, s: SmtpSettings) -> str:
    txt = str(ex).lower()
    if isinstance(ex, smtplib.SMTPAuthenticationError):
        return ("Anmeldung am Mailserver abgelehnt. Benutzer/Passwort prüfen; Gmail und "
                f"Microsoft verlangen ein App-Passwort. (Meldung des Servers: {ex})")
    if isinstance(ex, smtplib.SMTPRecipientsRefused):
        return f"Der Mailserver hat die Empfänger-Adresse abgelehnt. ({ex})"
    if isinstance(ex, smtplib.SMTPSenderRefused):
        return ("Der Mailserver akzeptiert die Absender-Adresse nicht. Als Absender die Adresse "
                f"des Postfachs eintragen. ({ex})")
    if isinstance(ex, socket.gaierror) or "getaddrinfo" in txt:
        return (f"Der Server „{s.server}“ wurde nicht gefunden. Schreibweise und Internetzugang "
                f"des Server-PCs prüfen. ({ex})")
    if isinstance(ex, (TimeoutError, socket.timeout)) or "timed out" in txt:
        return (f"Keine Antwort von {s.server}:{s.port}. Meist sperrt eine Firewall ausgehend "
                f"Port {s.port}. ({ex})")
    if isinstance(ex, ConnectionRefusedError) or "refused" in txt:
        return (f"{s.server} lehnt Port {s.port} ab. Üblich: 587 (STARTTLS) oder 465 (SSL). "
                f"({ex})")
    if isinstance(ex, ssl.SSLError):
        return f"Verschlüsselung passt nicht zum Port {s.port} (587 = STARTTLS, 465 = SSL). ({ex})"
    return f"Versand fehlgeschlagen: {type(ex).__name__}: {ex}"


def _open(s: SmtpSettings) -> smtplib.SMTP:
    if s.port == 465:
        return smtplib.SMTP_SSL(s.server, s.port, timeout=30,
                                context=ssl.create_default_context())
    smtp = smtplib.SMTP(s.server, s.port, timeout=30)
    smtp.ehlo()
    if smtp.has_extn("starttls"):
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
    else:
        smtp.quit()
        raise SendError(f"{s.server} bietet auf Port {s.port} keine Verschlüsselung (STARTTLS) "
                        "an. Passwort und Krankmeldung gingen unverschlüsselt durchs Netz. "
                        "Bitte Port 587 oder 465 verwenden.")
    return smtp


class _Utf8(str):
    """smtplib kodiert Anmeldedaten fest als ASCII; Passwörter mit Umlauten brauchen UTF-8."""

    def encode(self, encoding="utf-8", errors="strict"):   # noqa: D401
        return str.encode(self, "utf-8", errors)


def _login(smtp: smtplib.SMTP, s: SmtpSettings) -> None:
    try:
        (s.user + s.password).encode("ascii")
    except UnicodeEncodeError:
        smtp.ehlo_or_helo_if_needed()
        token = _Utf8(f"\0{s.user}\0{s.password}")
        smtp.auth("PLAIN", lambda challenge=None: token, initial_response_ok=True)
        return
    smtp.login(s.user, s.password)


def send(s: SmtpSettings, to: list[str], cc: list[str], subject: str, body: str) -> None:
    if not s.complete:
        raise SendError("Für den Versand fehlen Server, Benutzer/Passwort oder Absender "
                        "(Einstellungen auf dieser Seite).")
    msg = EmailMessage()
    msg["From"] = s.sender
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=s.sender.split("@")[-1])
    msg.set_content(body)
    try:
        smtp = _open(s)
    except SendError:
        raise
    except Exception as ex:  # noqa: BLE001
        raise SendError(_explain(ex, s)) from ex
    try:
        _login(smtp, s)
        smtp.send_message(msg)
    except Exception as ex:  # noqa: BLE001
        raise SendError(_explain(ex, s)) from ex
    finally:
        try:
            smtp.quit()
        except Exception:  # noqa: BLE001
            pass


def test_login(s: SmtpSettings) -> str:
    if not s.complete:
        raise SendError("Bitte Server und Absender angeben (Benutzer/Passwort: eigene oder die "
                        "des Krankmeldungs-Postfachs).")
    try:
        smtp = _open(s)
    except SendError:
        raise
    except Exception as ex:  # noqa: BLE001
        raise SendError(_explain(ex, s)) from ex
    try:
        _login(smtp, s)
    except Exception as ex:  # noqa: BLE001
        raise SendError(_explain(ex, s)) from ex
    finally:
        try:
            smtp.quit()
        except Exception:  # noqa: BLE001
            pass
    return f"Anmeldung an {s.server} als {s.user} in Ordnung."


def record(conn: sqlite3.Connection, a, kind: str, recipients: list[str], subject: str,
           body: str, actor_id: int) -> None:
    conn.execute("""INSERT INTO payroll_reports (absence_id, kind, user_id, type_code, start_date,
                        end_date, recipients, subject, body, sent_at, sent_by)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                 (a["id"], kind, a["user_id"], a["type_code"], a["start_date"], a["end_date"],
                  ", ".join(recipients), subject, body, to_db(now_utc()), actor_id))


def report_view(rep) -> dict | None:
    if rep is None:
        return None
    return {"kind": rep["kind"], "sent_at": to_local_str(from_db(rep["sent_at"])),
            "sent_by_name": rep["sent_by_name"], "recipients": rep["recipients"],
            "start_date": rep["start_date"], "end_date": rep["end_date"]}
