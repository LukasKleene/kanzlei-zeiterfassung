"""Passwörter und Anmelde-Schlüssel."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading
import time

# scrypt aus der Python-Standardbibliothek: keine Zusatzpakete nötig.
_N, _R, _P = 2**14, 8, 1
MIN_PASSWORD_LENGTH = 10
MAX_PASSWORD_LENGTH = 200


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_N, r=_R, p=_P, dklen=32)
    b = lambda x: base64.b64encode(x).decode()  # noqa: E731
    return f"scrypt${_N}${_R}${_P}${b(salt)}${b(dk)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, dk = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt),
                              n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(dk))
    except (ValueError, TypeError):
        return False


# Vergleichswert für unbekannte Benutzernamen: Die Antwort dauert dann genauso lange wie bei
# einem falschen Passwort und verrät nicht, ob es das Konto gibt.
DUMMY_HASH = hash_password(secrets.token_urlsafe(16))

_TOO_COMMON = ("1234567890", "0123456789", "0987654321", "qwertzuiop", "qwertyuiop",
               "passwort12", "password12", "passwort20", "password20", "kanzlei123")


def password_problem(password: str, username: str = "") -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein."
    if len(password) > MAX_PASSWORD_LENGTH:
        return f"Das Passwort darf höchstens {MAX_PASSWORD_LENGTH} Zeichen lang sein."
    low = password.lower()
    if len(set(low)) < 4 or low.startswith(_TOO_COMMON):
        return "Dieses Passwort ist zu leicht zu erraten. Bitte ein anderes wählen."
    if len(username) >= 3 and username.lower() in low:
        return "Das Passwort darf den Benutzernamen nicht enthalten."
    return None


class Throttle:
    """Zählt Fehlversuche je Schlüssel (z. B. Rechneradresse) im Arbeitsspeicher und sperrt
    nach `limit` Versuchen, bis `minutes` nach dem ersten vergangen sind."""

    MAX_KEYS = 10_000          # Obergrenze, damit erfundene Namen den Speicher nicht füllen

    def __init__(self, limit: int, minutes: int):
        self.limit, self.seconds = limit, minutes * 60
        self._lock = threading.Lock()
        self._seen: dict[str, tuple[int, float]] = {}

    def blocked(self, key: str) -> bool:
        with self._lock:
            n, since = self._seen.get(key, (0, 0.0))
            return n >= self.limit and time.monotonic() - since < self.seconds

    def fail(self, key: str) -> None:
        now = time.monotonic()
        with self._lock:
            n, since = self._seen.get(key, (0, now))
            if now - since >= self.seconds:
                n, since = 0, now
            if key not in self._seen and len(self._seen) >= self.MAX_KEYS:
                self._seen = {k: v for k, v in self._seen.items() if now - v[1] < self.seconds}
                if len(self._seen) >= self.MAX_KEYS:
                    self._seen.pop(next(iter(self._seen)))
            self._seen[key] = (n + 1, since)

    def reset(self, key: str) -> None:
        with self._lock:
            self._seen.pop(key, None)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def generate_initial_password() -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(14))
