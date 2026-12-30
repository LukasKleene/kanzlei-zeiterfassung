"""Umzugsdatei: der gesamte Datenbestand als eine verschlüsselte Datei.

Damit zieht das Programm auf einen anderen Rechner um: auf dem alten exportieren, auf dem
neuen importieren. Anders als die täglichen Sicherungen enthält die Datei auch die Passwörter
der Postfächer und die Anmeldungen der Uhr-Symbole. Sie ist deshalb immer mit einem beim
Export gewählten Passwort verschlüsselt.

Aufbau: MAGIC (8) | Salz (16) | Nonce (12) | AES-256-GCM(zlib(SQLite-Datei)).
Der Schlüssel wird mit scrypt aus dem Passwort gebildet, der Kopf ist mitgeschützt.
"""

from __future__ import annotations

import hashlib
import secrets
import unicodedata
import zlib

MAGIC = b"KZUMZUG1"
SUFFIX = ".kzumzug"
MAX_FILE = 200 * 1024 * 1024           # größte Umzugsdatei
MAX_DATA = 1024 * 1024 * 1024          # größte Datenbank nach dem Entpacken
_HEAD = len(MAGIC) + 16 + 12


def _cipher(password: str, salt: bytes):
    # Erst hier laden: Fehlt das Paket (Installation ohne Internet), läuft der Server trotzdem.
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError as ex:
        raise ValueError("Auf diesem Rechner fehlt das Python-Paket „cryptography“. Bitte das Programm "
                         "bei bestehender Internetverbindung noch einmal aktualisieren.") from ex
    # NFC: „ü“ kann je nach Eingabegerät verschieden codiert sein
    pw = unicodedata.normalize("NFC", password).encode()
    return AESGCM(hashlib.scrypt(pw, salt=salt, n=2**16, r=8, p=1, dklen=32, maxmem=128 * 1024 * 1024))


def encrypt(data: bytes, password: str) -> bytes:
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    head = MAGIC + salt + nonce
    return head + _cipher(password, salt).encrypt(nonce, zlib.compress(data, 6), head)


def decrypt(blob: bytes, password: str) -> bytes:
    if len(blob) <= _HEAD or not blob.startswith(MAGIC):
        raise ValueError("Das ist keine Umzugsdatei dieser Zeiterfassung.")
    head = blob[:_HEAD]
    salt, nonce = head[len(MAGIC):len(MAGIC) + 16], head[-12:]
    cipher = _cipher(password, salt)
    from cryptography.exceptions import InvalidTag
    try:
        packed = cipher.decrypt(nonce, blob[_HEAD:], head)
    except InvalidTag as ex:
        raise ValueError("Das Passwort stimmt nicht oder die Datei ist beschädigt.") from ex
    d = zlib.decompressobj()
    data = d.decompress(packed, MAX_DATA)
    if not d.eof:
        raise ValueError("Die Umzugsdatei ist zu groß oder unvollständig.")
    return data
