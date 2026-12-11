"""Benutzerkonten, Sitzungen und Gerätetokens.

Bisher gab es einen einzigen API-Key für alles. Das hat zwei Schwächen: Wer ihn
hat, kann alles – und geht er verloren, muss er überall gleichzeitig getauscht
werden. Hier kommen deshalb drei getrennte Begriffe zusammen:

* **Benutzer** melden sich an (Passwort oder Passkey) und bekommen eine
  **Sitzung** als Cookie. Sitzungen laufen ab und lassen sich einzeln beenden.
* **Gerätetokens** sind für Maschinen – die Android-App kann sich nicht per
  Passkey anmelden. Jedes Gerät bekommt ein eigenes, einzeln widerrufbares
  Token.
* Der alte ``BREWLOG_API_KEY`` gilt weiter als Gerätetoken, damit bestehende
  Installationen beim Update nicht stehenbleiben.

Diese Tabellen gehören **nicht** in die Synchronisation. Sie beschreiben, wer
auf diesen Server darf – nicht, was gebrüht wurde.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from .db import get_connection, now_millis

SESSION_COOKIE = "brewlog_session"
SESSION_DAYS = 30

# scrypt kommt aus der Standardbibliothek und ist speicherhart – für ein
# Werkzeug dieser Größe die richtige Wahl gegenüber einer weiteren Abhängigkeit.
SCRYPT_N = 2 ** 15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_LEN = 32
# 128 * N * r = genau 32 MiB, und dort liegt OpenSSLs Standardgrenze.
# Ohne ausdrückliche Anhebung scheitert der Aufruf mit "memory limit exceeded".
SCRYPT_MAXMEM = 128 * SCRYPT_N * SCRYPT_R * SCRYPT_P * 2

MIN_PASSWORD_LENGTH = 10


class AuthError(RuntimeError):
    """Fachlicher Fehler, der dem Nutzer gezeigt werden darf."""


@dataclass
class Principal:
    """Wer gerade spricht.

    Auch ein Gerät handelt immer *im Namen* eines Benutzers – sonst ließe sich
    nicht entscheiden, wessen Daten es sehen darf.
    """
    kind: str                 # "user" oder "device"
    user_id: int
    username: str | None = None
    device_name: str | None = None
    is_admin: bool = False
    # Ein Token mit Leserecht darf alles sehen, aber nichts ändern. Geprüft
    # wird das zentral in require_auth, nicht an jedem Endpunkt einzeln.
    read_only: bool = False
    # Darf Rezeptideen ins Postfach legen (volles Recht oder Umfang "ideas")
    can_suggest: bool = True

    @property
    def is_user(self) -> bool:
        return self.kind == "user"


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    passwordHash TEXT NOT NULL,
    isAdmin INTEGER NOT NULL DEFAULT 0,
    createdAtEpochMillis INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    tokenHash TEXT PRIMARY KEY,
    userId INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    createdAtEpochMillis INTEGER NOT NULL,
    expiresAtEpochMillis INTEGER NOT NULL,
    userAgent TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions (userId);

-- Ein Gerätetoken gehört immer genau einem Benutzer. Ohne diese Bindung
-- wüsste das Tablet nicht, wessen Tagebuch es synchronisiert.
CREATE TABLE IF NOT EXISTS device_tokens (
    tokenHash TEXT PRIMARY KEY,
    userId INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    createdAtEpochMillis INTEGER NOT NULL,
    lastUsedAtEpochMillis INTEGER
);
CREATE INDEX IF NOT EXISTS idx_device_tokens_user ON device_tokens (userId);

CREATE TABLE IF NOT EXISTS credentials (
    credentialId TEXT PRIMARY KEY,
    userId INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    publicKey TEXT NOT NULL,
    signCount INTEGER NOT NULL DEFAULT 0,
    name TEXT NOT NULL DEFAULT '',
    createdAtEpochMillis INTEGER NOT NULL,
    lastUsedAtEpochMillis INTEGER
);
CREATE INDEX IF NOT EXISTS idx_credentials_user ON credentials (userId);
"""


def init_auth(conn: sqlite3.Connection | None = None) -> None:
    conn = conn or get_connection()
    conn.executescript(SCHEMA)
    # Nachgerüstet: CREATE TABLE IF NOT EXISTS lässt eine bestehende
    # users-Tabelle unangetastet, die Spalte käme dort sonst nie an.
    present = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    if "firstDropSeconds" not in present:
        conn.execute("ALTER TABLE users ADD COLUMN firstDropSeconds "
                     "INTEGER NOT NULL DEFAULT 0")
    # Welche Version der Nutzer zuletzt gesehen hat (für "Was ist neu") und
    # ob er die Liste "Erste Schritte" ausgeblendet hat. Am Konto statt im
    # Browser, damit das Willkommen nicht auf jedem Gerät neu erscheint.
    if "seenVersion" not in present:
        conn.execute("ALTER TABLE users ADD COLUMN seenVersion TEXT")
    if "checklistHidden" not in present:
        conn.execute("ALTER TABLE users ADD COLUMN checklistHidden "
                     "INTEGER NOT NULL DEFAULT 0")
    # Dial-In-Assistent: darf eine per Connector angebundene KI Tipps für
    # die nächste Runde in BrewLog ablegen? Aus, bis man es einschaltet.
    if "dialInAssistant" not in present:
        conn.execute("ALTER TABLE users ADD COLUMN dialInAssistant "
                     "INTEGER NOT NULL DEFAULT 0")
    # Bestehende Tokens behalten vollen Zugriff - die Android-App muss
    # weiter synchronisieren können, und das heißt schreiben.
    present = {r[1] for r in conn.execute("PRAGMA table_info(device_tokens)")}
    if "scope" not in present:
        conn.execute("ALTER TABLE device_tokens ADD COLUMN scope "
                     "TEXT NOT NULL DEFAULT 'full'")


# ---------------------------------------------------------- Einstellungen

FIRST_DROP_MAX = 20


def first_drop_seconds(user_id: int,
                       conn: sqlite3.Connection | None = None) -> int:
    """Nach wie vielen Sekunden die Uhr dieses Nutzers üblicherweise startet.

    0 heißt: gemessen ab Pumpenstart, so wie die Zielfenster gedacht sind.
    Ein Wert darüber heißt: gemessen ab den ersten Tropfen - viele Waagen
    starten ihre Uhr von selbst, sobald Gewicht ankommt. Die Zahl ist die
    Vorlaufzeit bis dahin, um die sich das Zielfenster verschiebt.
    """
    conn = conn or get_connection()
    row = conn.execute("SELECT firstDropSeconds FROM users WHERE id = ?",
                       (user_id,)).fetchone()
    return int(row[0] or 0) if row else 0


def set_first_drop_seconds(user_id: int, seconds: Any,
                           conn: sqlite3.Connection | None = None) -> int:
    try:
        value = int(seconds or 0)
    except (TypeError, ValueError):
        value = 0
    value = max(0, min(FIRST_DROP_MAX, value))
    conn = conn or get_connection()
    conn.execute("UPDATE users SET firstDropSeconds = ? WHERE id = ?", (value, user_id))
    return value


def dialin_assistant(user_id: int, conn: sqlite3.Connection | None = None) -> bool:
    conn = conn or get_connection()
    row = conn.execute("SELECT dialInAssistant FROM users WHERE id = ?",
                       (user_id,)).fetchone()
    return bool(row and row[0])


def set_dialin_assistant(user_id: int, on: Any,
                         conn: sqlite3.Connection | None = None) -> bool:
    value = 1 if on in (1, True, "1", "true") else 0
    conn = conn or get_connection()
    conn.execute("UPDATE users SET dialInAssistant = ? WHERE id = ?", (value, user_id))
    return bool(value)


def onboarding_state(user_id: int,
                     conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    conn = conn or get_connection()
    row = conn.execute("SELECT seenVersion, checklistHidden FROM users WHERE id = ?",
                       (user_id,)).fetchone()
    if row is None:
        return {"seenVersion": None, "checklistHidden": False}
    return {"seenVersion": row[0], "checklistHidden": bool(row[1])}


_VERSION_RE = re.compile(r"^[0-9A-Za-z.\-]{1,32}$")


def set_onboarding_state(user_id: int, payload: dict[str, Any],
                         conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    conn = conn or get_connection()
    if "seenVersion" in payload:
        version = payload["seenVersion"]
        if not isinstance(version, str) or not _VERSION_RE.match(version):
            raise ValueError("seenVersion")
        conn.execute("UPDATE users SET seenVersion = ? WHERE id = ?", (version, user_id))
    if "checklistHidden" in payload:
        conn.execute("UPDATE users SET checklistHidden = ? WHERE id = ?",
                     (1 if payload["checklistHidden"] else 0, user_id))
    return onboarding_state(user_id, conn)


# --------------------------------------------------------------- Passwörter

def hash_password(password: str) -> str:
    """Salt und Hash in einer Zeichenkette, damit eine Spalte genügt."""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"), salt=salt,
        n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_LEN,
        maxmem=SCRYPT_MAXMEM,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Zeitkonstanter Vergleich; unbekanntes Format gilt als falsch."""
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(
            password.encode("utf-8"), salt=bytes.fromhex(salt_hex),
            n=int(n), r=int(r), p=int(p), dklen=len(bytes.fromhex(digest_hex)),
            # Die Parameter stehen im Hash, also auch die Grenze daran ausrichten
            maxmem=128 * int(n) * int(r) * int(p) * 2,
        )
        return hmac.compare_digest(digest, bytes.fromhex(digest_hex))
    except (ValueError, TypeError):
        return False


def check_password_strength(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise AuthError(
            f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen haben."
        )


# ------------------------------------------------------------------ Benutzer

def user_count(conn: sqlite3.Connection | None = None) -> int:
    conn = conn or get_connection()
    return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def create_user(username: str, password: str,
                conn: sqlite3.Connection | None = None) -> dict:
    conn = conn or get_connection()
    username = (username or "").strip()
    if not username:
        raise AuthError("Der Benutzername darf nicht leer sein.")
    check_password_strength(password)

    if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        raise AuthError("Diesen Benutzernamen gibt es bereits.")

    # Der erste Benutzer wird Verwalter – jemand muss weitere einladen können
    is_admin = user_count(conn) == 0
    now = now_millis()
    cur = conn.execute(
        "INSERT INTO users (username, passwordHash, isAdmin, createdAtEpochMillis) "
        "VALUES (?,?,?,?)",
        (username, hash_password(password), 1 if is_admin else 0, now),
    )
    return {"id": cur.lastrowid, "username": username, "isAdmin": is_admin,
            "createdAtEpochMillis": now}


def find_user(username: str, conn: sqlite3.Connection | None = None) -> dict | None:
    conn = conn or get_connection()
    row = conn.execute(
        "SELECT * FROM users WHERE username = ?", ((username or "").strip(),)
    ).fetchone()
    return dict(row) if row else None


# Ohne Verwechsler (0/O, 1/l/I), damit man es auch vom Bildschirm abtippen kann
_PASSWORD_ALPHABET = "abcdefghijkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def generate_password() -> str:
    """Einmal-Passwort wie "aB3x-Kq7m-…": 16 Zeichen, gut 90 Bit Zufall."""
    return "-".join("".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(4))
                    for _ in range(4))


def reset_password(user_id: int, conn: sqlite3.Connection) -> str:
    """Neues Einmal-Passwort setzen und alle Sitzungen des Kontos beenden.

    Gerätetokens und Passkeys bleiben: die App soll weiter abgleichen, und
    ein Passkey ist kein Passwort.
    """
    password = generate_password()
    set_password(user_id, password, conn)
    revoke_all_sessions(user_id, conn)
    return password


def set_password(user_id: int, password: str,
                 conn: sqlite3.Connection | None = None) -> None:
    conn = conn or get_connection()
    check_password_strength(password)
    conn.execute("UPDATE users SET passwordHash = ? WHERE id = ?",
                 (hash_password(password), user_id))


# ------------------------------------------------------------------ Sitzungen

def _token_hash(token: str) -> str:
    """Nur der Hash liegt in der Datenbank.

    Wer die Datei in die Hände bekommt, kann damit keine Sitzung übernehmen.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(user_id: int, user_agent: str = "",
                   conn: sqlite3.Connection | None = None) -> str:
    conn = conn or get_connection()
    token = secrets.token_urlsafe(32)
    now = now_millis()
    conn.execute(
        "INSERT INTO sessions (tokenHash, userId, createdAtEpochMillis, "
        "expiresAtEpochMillis, userAgent) VALUES (?,?,?,?,?)",
        (_token_hash(token), user_id, now,
         now + SESSION_DAYS * 86_400_000, (user_agent or "")[:200]),
    )
    return token


def session_principal(token: str,
                      conn: sqlite3.Connection | None = None) -> Principal | None:
    if not token:
        return None
    conn = conn or get_connection()
    row = conn.execute(
        "SELECT s.userId, s.expiresAtEpochMillis, u.username, u.isAdmin "
        "FROM sessions s JOIN users u ON u.id = s.userId WHERE s.tokenHash = ?",
        (_token_hash(token),),
    ).fetchone()
    if row is None:
        return None
    if row["expiresAtEpochMillis"] < now_millis():
        conn.execute("DELETE FROM sessions WHERE tokenHash = ?", (_token_hash(token),))
        return None
    return Principal(kind="user", user_id=row["userId"], username=row["username"],
                     is_admin=bool(row["isAdmin"]))


def revoke_session(token: str, conn: sqlite3.Connection | None = None) -> None:
    conn = conn or get_connection()
    conn.execute("DELETE FROM sessions WHERE tokenHash = ?", (_token_hash(token),))


def revoke_all_sessions(user_id: int, conn: sqlite3.Connection | None = None) -> None:
    conn = conn or get_connection()
    conn.execute("DELETE FROM sessions WHERE userId = ?", (user_id,))


def prune_sessions(conn: sqlite3.Connection | None = None) -> int:
    conn = conn or get_connection()
    cur = conn.execute("DELETE FROM sessions WHERE expiresAtEpochMillis < ?",
                       (now_millis(),))
    return cur.rowcount


# ------------------------------------------------------------- Gerätetokens

SCOPES = ("full", "read", "ideas")


def create_device_token(user_id: int, name: str,
                        conn: sqlite3.Connection | None = None, *,
                        scope: str = "full") -> tuple[str, dict]:
    """Gibt das Token im Klartext zurück – danach steht nur noch der Hash.

    Der Aufrufer muss es dem Nutzer einmalig zeigen; ein zweites Mal ist es
    nicht wiederherstellbar.

    scope "read" ist für alles, was nur anzeigt - ein Dashboard-Widget, eine
    Auswertung. So ein Token landet typischerweise in einer Konfigurations-
    datei; wer die sieht, soll damit nichts ändern können.
    """
    conn = conn or get_connection()
    name = (name or "").strip() or "Unbenanntes Gerät"
    # Im Zweifel weniger: ein Tippfehler darf nicht zu vollem Zugriff führen
    scope = scope if scope in SCOPES else "read"
    token = secrets.token_urlsafe(32)
    now = now_millis()
    conn.execute(
        "INSERT INTO device_tokens (tokenHash, userId, name, createdAtEpochMillis, scope) "
        "VALUES (?,?,?,?,?)",
        (_token_hash(token), user_id, name, now, scope),
    )
    return token, {"name": name, "userId": user_id, "createdAtEpochMillis": now,
                   "scope": scope}


def device_principal(token: str, legacy_key: str = "",
                     conn: sqlite3.Connection | None = None) -> Principal | None:
    if not token:
        return None
    conn = conn or get_connection()

    row = conn.execute(
        "SELECT d.name, d.userId, d.scope, u.username FROM device_tokens d "
        "JOIN users u ON u.id = d.userId WHERE d.tokenHash = ?", (_token_hash(token),)
    ).fetchone()
    if row is not None:
        conn.execute(
            "UPDATE device_tokens SET lastUsedAtEpochMillis = ? WHERE tokenHash = ?",
            (now_millis(), _token_hash(token)),
        )
        return Principal(kind="device", user_id=row["userId"],
                         username=row["username"], device_name=row["name"],
                         read_only=row["scope"] in ("read", "ideas"),
                         can_suggest=row["scope"] in ("full", "ideas"))

    # Der Schlüssel aus der Umgebung gilt weiter, damit bestehende
    # Installationen beim Update nicht stehenbleiben. Er handelt im Namen des
    # ersten Benutzers - dem gehören auch die Daten aus der Zeit davor.
    if legacy_key and hmac.compare_digest(token.encode(), legacy_key.encode()):
        first = conn.execute(
            "SELECT id, username FROM users ORDER BY id LIMIT 1"
        ).fetchone()
        if first is None:
            return None
        return Principal(kind="device", user_id=first["id"],
                         username=first["username"],
                         device_name="BREWLOG_API_KEY (Altbestand)")
    return None


def list_device_tokens(user_id: int,
                       conn: sqlite3.Connection | None = None) -> list[dict]:
    conn = conn or get_connection()
    return [dict(r) for r in conn.execute(
        "SELECT tokenHash, name, scope, createdAtEpochMillis, lastUsedAtEpochMillis "
        "FROM device_tokens WHERE userId = ? ORDER BY createdAtEpochMillis DESC",
        (user_id,),
    )]


def revoke_device_token(token_hash: str, user_id: int,
                        conn: sqlite3.Connection | None = None) -> bool:
    """Nur eigene Tokens – sonst könnte ein Benutzer fremde Geräte aussperren."""
    conn = conn or get_connection()
    cur = conn.execute(
        "DELETE FROM device_tokens WHERE tokenHash = ? AND userId = ?",
        (token_hash, user_id),
    )
    return cur.rowcount > 0


# ------------------------------------------------------------------ Passkeys

def add_credential(user_id: int, credential_id: str, public_key: str,
                   sign_count: int, name: str,
                   conn: sqlite3.Connection | None = None) -> None:
    conn = conn or get_connection()
    conn.execute(
        "INSERT OR REPLACE INTO credentials (credentialId, userId, publicKey, "
        "signCount, name, createdAtEpochMillis) VALUES (?,?,?,?,?,?)",
        (credential_id, user_id, public_key, sign_count,
         (name or "Passkey").strip(), now_millis()),
    )


def get_credential(credential_id: str,
                   conn: sqlite3.Connection | None = None) -> dict | None:
    conn = conn or get_connection()
    row = conn.execute(
        "SELECT c.*, u.username FROM credentials c JOIN users u ON u.id = c.userId "
        "WHERE c.credentialId = ?", (credential_id,)
    ).fetchone()
    return dict(row) if row else None


def list_credentials(user_id: int,
                     conn: sqlite3.Connection | None = None) -> list[dict]:
    conn = conn or get_connection()
    return [dict(r) for r in conn.execute(
        "SELECT credentialId, name, createdAtEpochMillis, lastUsedAtEpochMillis "
        "FROM credentials WHERE userId = ? ORDER BY createdAtEpochMillis DESC",
        (user_id,),
    )]


def touch_credential(credential_id: str, sign_count: int,
                     conn: sqlite3.Connection | None = None) -> None:
    conn = conn or get_connection()
    conn.execute(
        "UPDATE credentials SET signCount = ?, lastUsedAtEpochMillis = ? "
        "WHERE credentialId = ?", (sign_count, now_millis(), credential_id),
    )


def delete_credential(credential_id: str, user_id: int,
                      conn: sqlite3.Connection | None = None) -> bool:
    conn = conn or get_connection()
    cur = conn.execute(
        "DELETE FROM credentials WHERE credentialId = ? AND userId = ?",
        (credential_id, user_id),
    )
    return cur.rowcount > 0


def any_credentials(conn: sqlite3.Connection | None = None) -> bool:
    conn = conn or get_connection()
    return conn.execute("SELECT 1 FROM credentials LIMIT 1").fetchone() is not None
