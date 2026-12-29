"""Änderbare Vorlagen für die Mail an die Lohnbuchhaltung (Meldung, Änderung, Stornierung).

Betreff und Text enthalten Platzhalter wie {Name} oder {Zeitraum}, die beim Vorbereiten der
Mail gefüllt werden. Gespeichert wird nur, was vom Standardtext abweicht (Tabelle settings,
Schlüssel ``lohn_vorlage_<art>_betreff`` / ``_text``).
"""

from __future__ import annotations

import re
import sqlite3

from .db import get_setting

# Platzhalter: Erklärung und Beispielwert (für die Vorschau beim Bearbeiten)
PLACEHOLDERS = {
    "Name": ("Name der erkrankten Person", "Erika Beispiel"),
    "Name mit Personalnummer": ("Name, dahinter die Personalnummer (falls hinterlegt)",
                                "Erika Beispiel (Pers.-Nr. 1042)"),
    "Personalnummer": ("Personalnummer („–“, wenn keine hinterlegt ist)", "1042"),
    "Art": ("Krankheit oder Kind krank", "Arbeitsunfähigkeit (Krankheit)"),
    "Zeitraum": ("erster bis letzter Tag", "07.12.2026 bis 09.12.2026"),
    "Von": ("erster Tag", "07.12.2026"),
    "Bis": ("letzter Tag", "09.12.2026"),
    "Arbeitstage": ("Anzahl der betroffenen Arbeitstage", "3"),
    "Bisher gemeldet": ("zuletzt gemeldeter Zeitraum („–“, wenn noch nichts gemeldet ist)",
                        "07.12.2026 bis 08.12.2026"),
    "Kanzlei": ("Name der Kanzlei aus den Einstellungen", "Kanzlei Beispiel"),
    "Bearbeitet von": ("Name der Person, die die Mail vorbereitet", "Petra Partnerin"),
}
_BY_KEY = {k.lower(): k for k in PLACEHOLDERS}
_TOKEN = re.compile(r"\{([^{}\n]*)\}")

_DETAILS = """Name: {Name}
Personalnummer: {Personalnummer}
Art: {Art}
Zeitraum: {Zeitraum}
Arbeitstage: {Arbeitstage}"""


def _text(intro: str, extra: str = "") -> str:
    return (f"Guten Tag,\n\n{intro}\n\n{_DETAILS}{extra}\n\n"
            "Mit freundlichen Grüßen\n{Kanzlei}")


DEFAULTS = {
    "meldung": {"betreff": "Krankmeldung: {Name mit Personalnummer}, {Zeitraum}",
                "text": _text("wir melden folgende Abwesenheit wegen Krankheit:")},
    "aenderung": {"betreff": "Änderung Krankmeldung: {Name mit Personalnummer}, {Zeitraum}",
                  "text": _text("die folgende Krankmeldung hat sich geändert:",
                                "\nBisher gemeldet: {Bisher gemeldet}")},
    "storno": {"betreff": "Stornierung Krankmeldung: {Name mit Personalnummer}, {Zeitraum}",
               "text": _text("die folgende Krankmeldung ist hinfällig und wird storniert:")},
}


def setting_key(kind: str, part: str) -> str:
    return f"lohn_vorlage_{kind}_{part}"


def load(conn: sqlite3.Connection, kind: str) -> dict:
    return {part: get_setting(conn, setting_key(kind, part)) or default
            for part, default in DEFAULTS[kind].items()}


def _key(token: str) -> str | None:
    return _BY_KEY.get(" ".join(token.split()).lower())


def check(text: str) -> None:
    """Tippfehler in Platzhaltern schon beim Speichern melden, nicht erst in der Mail."""
    for m in _TOKEN.finditer(text):
        if _key(m.group(1)) is None:
            raise ValueError(f"Den Platzhalter „{m.group(0)}“ gibt es nicht. Möglich sind: "
                             + ", ".join(f"{{{k}}}" for k in PLACEHOLDERS) + ".")
    if re.search(r"[{}]", _TOKEN.sub("", text)):
        raise ValueError("Bei einem Platzhalter fehlt eine geschweifte Klammer, "
                         "richtig ist zum Beispiel {Name}.")


def fill(text: str, values: dict[str, str]) -> str:
    """Ein Durchgang: geschweifte Klammern in eingesetzten Werten werden nicht erneut ersetzt."""
    return _TOKEN.sub(lambda m: values[k] if (k := _key(m.group(1))) else m.group(0), text)
