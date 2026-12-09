"""Passkeys (WebAuthn).

Ein Passkey ist ein Schlüsselpaar, dessen privater Teil das Gerät nie verlässt.
Der Server kennt nur den öffentlichen Teil und stellt bei jeder Anmeldung eine
frische Zufallsaufgabe (Challenge), die das Gerät signiert. Damit gibt es kein
Geheimnis mehr, das abgefangen oder wiederverwendet werden könnte.

Zwei Eigenheiten bestimmen den Aufbau:

* **Nur über HTTPS.** Browser geben WebAuthn ausschließlich im "secure context"
  frei. Über ``http://192.168.1.x`` bleibt Passwortanmeldung der einzige Weg;
  deshalb sind Passkeys hier eine *zusätzliche* Methode, keine Voraussetzung.
* **Ein Passkey klebt an der Domain.** Registriert unter ``example.org`` gilt er
  nicht unter einer IP. Die Domain wird aus der Anfrage abgeleitet und lässt
  sich mit ``BREWLOG_RP_ID`` festnageln, falls ein Proxy dazwischensteht.

Die Challenges liegen kurzlebig in der Datenbank statt in einem Cookie: So
lassen sich Einmaligkeit und Ablauf serverseitig erzwingen.
"""

from __future__ import annotations

import base64
import os
import secrets
import sqlite3
import time
from typing import Any

from . import security
from .db import get_connection, now_millis

CHALLENGE_TTL_SECONDS = 300
RP_NAME = "BrewLog"

SCHEMA = """
CREATE TABLE IF NOT EXISTS webauthn_challenges (
    id TEXT PRIMARY KEY,
    challenge TEXT NOT NULL,
    purpose TEXT NOT NULL,
    userId INTEGER,
    expiresAtEpochMillis INTEGER NOT NULL
);
"""


def init_passkeys(conn: sqlite3.Connection | None = None) -> None:
    (conn or get_connection()).executescript(SCHEMA)


def _b64(data: bytes) -> str:
    """URL-sichere Base64 ohne Füllzeichen – das Format, das WebAuthn benutzt."""
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def relying_party(request) -> tuple[str, str]:
    """Liefert (rp_id, origin) für diese Anfrage.

    rp_id ist der Hostname ohne Port, origin das vollständige Schema samt Port.
    Hinter einem Proxy zählt das ursprüngliche Schema – aber nur, wenn wir dem
    Proxy ausdrücklich vertrauen.
    """
    host = request.headers.get("host", "")
    scheme = request.url.scheme
    if security.proxy_trusted(request):
        scheme = request.headers.get("x-forwarded-proto", scheme)
        host = request.headers.get("x-forwarded-host", host)

    rp_id = os.environ.get("BREWLOG_RP_ID") or host.split(":")[0]
    return rp_id, f"{scheme}://{host}"


def is_secure_context(origin: str) -> bool:
    """WebAuthn steht nur über HTTPS oder auf localhost zur Verfügung."""
    return origin.startswith("https://") or origin.startswith("http://localhost")


# ------------------------------------------------------------- Challenges

def store_challenge(challenge: bytes, purpose: str, user_id: int | None,
                    conn: sqlite3.Connection | None = None) -> str:
    conn = conn or get_connection()
    handle = secrets.token_urlsafe(16)
    conn.execute(
        "INSERT INTO webauthn_challenges (id, challenge, purpose, userId, "
        "expiresAtEpochMillis) VALUES (?,?,?,?,?)",
        (handle, _b64(challenge), purpose, user_id,
         now_millis() + CHALLENGE_TTL_SECONDS * 1000),
    )
    # Gelegenheit zum Aufräumen; die Tabelle soll nicht wachsen
    conn.execute("DELETE FROM webauthn_challenges WHERE expiresAtEpochMillis < ?",
                 (now_millis(),))
    return handle


def take_challenge(handle: str, purpose: str,
                   conn: sqlite3.Connection | None = None) -> tuple[bytes, int | None] | None:
    """Holt eine Challenge und verbraucht sie – jede gilt genau einmal."""
    if not handle:
        return None
    conn = conn or get_connection()
    row = conn.execute(
        "SELECT challenge, userId, expiresAtEpochMillis FROM webauthn_challenges "
        "WHERE id = ? AND purpose = ?", (handle, purpose)
    ).fetchone()
    if row is None:
        return None
    conn.execute("DELETE FROM webauthn_challenges WHERE id = ?", (handle,))
    if row["expiresAtEpochMillis"] < now_millis():
        return None
    return _unb64(row["challenge"]), row["userId"]


# ----------------------------------------------------------- Registrierung

def registration_options(user_id: int, username: str, rp_id: str,
                         existing: list[dict]) -> tuple[dict, bytes]:
    """Baut die Vorgaben für einen neuen Passkey.

    Bereits vorhandene Passkeys werden ausgeschlossen, damit dasselbe Gerät
    nicht zweimal registriert wird.
    """
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers.structs import (
        AuthenticatorSelectionCriteria, PublicKeyCredentialDescriptor,
        ResidentKeyRequirement, UserVerificationRequirement,
    )
    import json as _json

    options = generate_registration_options(
        rp_id=rp_id,
        rp_name=RP_NAME,
        user_id=str(user_id).encode(),
        user_name=username,
        user_display_name=username,
        exclude_credentials=[
            PublicKeyCredentialDescriptor(id=_unb64(c["credentialId"]))
            for c in existing
        ],
        authenticator_selection=AuthenticatorSelectionCriteria(
            # Auffindbarer Schlüssel: Anmeldung ohne vorher den Namen zu tippen
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )
    return _json.loads(options_to_json(options)), options.challenge


def verify_registration(credential: dict, challenge: bytes, rp_id: str,
                        origin: str) -> tuple[str, str, int]:
    """Prüft die Antwort des Geräts und liefert (credentialId, publicKey, count)."""
    from webauthn import verify_registration_response

    result = verify_registration_response(
        credential=credential,
        expected_challenge=challenge,
        expected_rp_id=rp_id,
        expected_origin=origin,
    )
    return (_b64(result.credential_id), _b64(result.credential_public_key),
            result.sign_count)


# -------------------------------------------------------------- Anmeldung

def authentication_options(rp_id: str, allow: list[dict]) -> tuple[dict, bytes]:
    from webauthn import generate_authentication_options, options_to_json
    from webauthn.helpers.structs import (
        PublicKeyCredentialDescriptor, UserVerificationRequirement,
    )
    import json as _json

    options = generate_authentication_options(
        rp_id=rp_id,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=_unb64(c["credentialId"])) for c in allow
        ],
        user_verification=UserVerificationRequirement.PREFERRED,
    )
    return _json.loads(options_to_json(options)), options.challenge


def verify_authentication(credential: dict, challenge: bytes, rp_id: str,
                          origin: str, public_key: str, sign_count: int) -> int:
    """Prüft die Signatur und gibt den neuen Zähler zurück.

    Der Zähler schützt vor geklonten Geräten: Er darf nur steigen. Die
    Bibliothek erzwingt das; viele Geräte liefern allerdings dauerhaft 0.
    """
    from webauthn import verify_authentication_response

    result = verify_authentication_response(
        credential=credential,
        expected_challenge=challenge,
        expected_rp_id=rp_id,
        expected_origin=origin,
        credential_public_key=_unb64(public_key),
        credential_current_sign_count=sign_count,
    )
    return result.new_sign_count
