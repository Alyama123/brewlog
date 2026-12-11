"""OAuth 2.1 für den MCP-Zugang - damit sich Claude, ChatGPT & Co. anmelden.

Ein Gerätetoken müsste man von Hand in jede KI-Oberfläche kopieren, und die
meisten nehmen gar keins an: Claude.ai und ChatGPT erwarten bei einem
"Connector" den OAuth-Ablauf aus der MCP-Spezifikation. Der sieht so aus:

1. Der Dienst holt sich ``/.well-known/oauth-protected-resource`` und
   ``/.well-known/oauth-authorization-server`` und weiß damit, wo er sich
   anmeldet.
2. Er registriert sich selbst (Dynamic Client Registration, RFC 7591) und
   bekommt eine client_id. Das darf jeder - eine Registrierung allein öffnet
   nichts.
3. Der Browser des Nutzers landet auf ``/oauth/authorize``. Erst hier, mit
   Anmeldung und ausdrücklichem "Erlauben", entsteht ein Zugang.
4. Der Dienst tauscht den Code gegen Tokens - nur mit dem PKCE-Geheimnis,
   das er sich in Schritt 3 ausgedacht hat. Ein abgefangener Code nützt so
   niemandem.

Wie bei Sitzungen und Gerätetokens liegen nur Hashes in der Datenbank. Ein
Zugriffstoken lebt eine Stunde, das Auffrischungstoken 60 Tage und wird bei
jeder Benutzung ausgetauscht. Taucht ein bereits ausgetauschtes wieder auf,
hat es jemand kopiert - dann fällt die ganze Verbindung.

Bewusst ohne FastAPI, damit es sich ohne den Server prüfen lässt.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator
from urllib.parse import urlencode, urlsplit, urlunsplit, parse_qsl

from .auth import _token_hash
from .db import get_connection, now_millis

ACCESS_SECONDS = 3600
REFRESH_DAYS = 60
CODE_SECONDS = 300
# Registrierungen, die nie zu einer Verbindung geführt haben, verfallen.
# Sonst könnte jemand die Tabelle von außen beliebig füllen.
UNUSED_CLIENT_DAYS = 2
MAX_CLIENTS = 200

SCOPE_READ = "brewlog:read"
SCOPE_WRITE = "brewlog:write"
# Nur Rezeptideen ins Postfach legen - sonst nichts ändern
SCOPE_IDEAS = "brewlog:ideas"
SCOPES = (SCOPE_READ, SCOPE_IDEAS, SCOPE_WRITE)

AUTH_METHODS = ("none", "client_secret_post", "client_secret_basic")


class OAuthError(Exception):
    """Fehler im Format von RFC 6749 - error ist ein fester Code."""

    def __init__(self, error: str, description: str = "", status: int = 400):
        super().__init__(description or error)
        self.error = error
        self.description = description
        self.status = status

    def body(self) -> dict:
        out = {"error": self.error}
        if self.description:
            out["error_description"] = self.description
        return out


SCHEMA = """
CREATE TABLE IF NOT EXISTS oauth_clients (
    clientId TEXT PRIMARY KEY,
    secretHash TEXT,
    name TEXT NOT NULL DEFAULT '',
    redirectUris TEXT NOT NULL,
    authMethod TEXT NOT NULL DEFAULT 'none',
    createdAtEpochMillis INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS oauth_codes (
    codeHash TEXT PRIMARY KEY,
    clientId TEXT NOT NULL REFERENCES oauth_clients(clientId) ON DELETE CASCADE,
    userId INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    redirectUri TEXT NOT NULL,
    codeChallenge TEXT NOT NULL,
    scope TEXT NOT NULL,
    resource TEXT NOT NULL DEFAULT '',
    expiresAtEpochMillis INTEGER NOT NULL
);

-- Eine Verbindung = eine erteilte Erlaubnis. Die Tokens hängen daran, damit
-- sich mit einem Klick alles auf einmal widerrufen lässt.
CREATE TABLE IF NOT EXISTS oauth_grants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    clientId TEXT NOT NULL REFERENCES oauth_clients(clientId) ON DELETE CASCADE,
    userId INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scope TEXT NOT NULL,
    resource TEXT NOT NULL DEFAULT '',
    createdAtEpochMillis INTEGER NOT NULL,
    lastUsedAtEpochMillis INTEGER
);
CREATE INDEX IF NOT EXISTS idx_oauth_grants_user ON oauth_grants (userId);

CREATE TABLE IF NOT EXISTS oauth_tokens (
    tokenHash TEXT PRIMARY KEY,
    grantId INTEGER NOT NULL REFERENCES oauth_grants(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,              -- access oder refresh
    expiresAtEpochMillis INTEGER NOT NULL,
    -- Ausgetauschte Auffrischungstokens bleiben als "verbraucht" stehen,
    -- damit ein zweiter Gebrauch auffällt statt einfach ins Leere zu gehen.
    usedAtEpochMillis INTEGER
);
CREATE INDEX IF NOT EXISTS idx_oauth_tokens_grant ON oauth_tokens (grantId);
"""


def init_oauth(conn: sqlite3.Connection | None = None) -> None:
    conn = conn or get_connection()
    conn.executescript(SCHEMA)


# ------------------------------------------------------------- Hilfen

def normalize_scope(requested: str | None) -> str:
    """Unbekanntes fällt weg; ohne Angabe gibt es Lesen und Schreiben.

    Das ist der Zweck des Connectors - "trag das ein". Wer weniger will,
    fragt ausdrücklich nur brewlog:read an.
    """
    wanted = [s for s in (requested or "").split() if s in SCOPES]
    if not wanted:
        # Schreiben schließt Ideen ein - der Umfang wäre doppelt
        wanted = [SCOPE_READ, SCOPE_WRITE]
    return " ".join(s for s in SCOPES if s in wanted)


def _redirect_ok(uri: str) -> bool:
    """HTTPS - oder HTTP nur zurück auf den eigenen Rechner (RFC 8252).

    Fragmente sind verboten, weil der Code sonst im Browser hängen bliebe.
    """
    try:
        parts = urlsplit(uri)
    except ValueError:
        return False
    if parts.fragment or not parts.netloc:
        return False
    if parts.scheme == "https":
        return True
    if parts.scheme == "http":
        return parts.hostname in ("localhost", "127.0.0.1", "::1")
    return False


def redirect_host(uri: str) -> str:
    try:
        return urlsplit(uri).netloc
    except ValueError:
        return ""


def _prune(conn: sqlite3.Connection) -> None:
    now = now_millis()
    conn.execute("DELETE FROM oauth_codes WHERE expiresAtEpochMillis < ?", (now,))
    conn.execute("DELETE FROM oauth_tokens WHERE expiresAtEpochMillis < ?", (now,))
    conn.execute(
        "DELETE FROM oauth_clients WHERE createdAtEpochMillis < ? AND clientId NOT IN "
        "(SELECT clientId FROM oauth_grants) AND clientId NOT IN "
        "(SELECT clientId FROM oauth_codes)",
        (now - UNUSED_CLIENT_DAYS * 86_400_000,),
    )


# ------------------------------------------------------ Registrierung

def register_client(meta: dict, conn: sqlite3.Connection | None = None) -> dict:
    """RFC 7591. Gibt die Antwort zurück, die der Client erwartet."""
    conn = conn or get_connection()
    if not isinstance(meta, dict):
        raise OAuthError("invalid_client_metadata", "JSON-Objekt erwartet")

    uris = meta.get("redirect_uris")
    if (not isinstance(uris, list) or not uris or len(uris) > 10
            or not all(isinstance(u, str) and len(u) <= 500 for u in uris)):
        raise OAuthError("invalid_redirect_uri", "redirect_uris fehlt oder ist ungültig")
    bad = [u for u in uris if not _redirect_ok(u)]
    if bad:
        raise OAuthError("invalid_redirect_uri",
                         "Nur https:// oder http://localhost erlaubt: " + bad[0])

    method = meta.get("token_endpoint_auth_method") or "none"
    if method not in AUTH_METHODS:
        raise OAuthError("invalid_client_metadata",
                         f"token_endpoint_auth_method {method} wird nicht unterstützt")

    grants = meta.get("grant_types") or ["authorization_code"]
    if not isinstance(grants, list) or "authorization_code" not in grants:
        raise OAuthError("invalid_client_metadata",
                         "grant_types muss authorization_code enthalten")

    name = str(meta.get("client_name") or "").strip()[:80] or redirect_host(uris[0])

    _prune(conn)
    if conn.execute("SELECT COUNT(*) FROM oauth_clients").fetchone()[0] >= MAX_CLIENTS:
        raise OAuthError("temporarily_unavailable", "Zu viele Registrierungen", 503)

    client_id = "bl_" + secrets.token_urlsafe(18)
    secret = secrets.token_urlsafe(32) if method != "none" else None
    now = now_millis()
    conn.execute(
        "INSERT INTO oauth_clients (clientId, secretHash, name, redirectUris, "
        "authMethod, createdAtEpochMillis) VALUES (?,?,?,?,?,?)",
        (client_id, _token_hash(secret) if secret else None, name,
         json.dumps(uris), method, now),
    )
    out = {
        "client_id": client_id,
        "client_id_issued_at": now // 1000,
        "client_name": name,
        "redirect_uris": uris,
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": method,
    }
    if secret:
        out["client_secret"] = secret
        out["client_secret_expires_at"] = 0
    return out


def get_client(client_id: str, conn: sqlite3.Connection | None = None) -> dict | None:
    conn = conn or get_connection()
    row = conn.execute("SELECT * FROM oauth_clients WHERE clientId = ?",
                       (client_id or "",)).fetchone()
    if row is None:
        return None
    client = dict(row)
    client["redirectUris"] = json.loads(client["redirectUris"])
    return client


# ------------------------------------------------------ Autorisierung

@dataclass
class AuthorizeRequest:
    client: dict
    redirect_uri: str
    state: str
    code_challenge: str
    scope: str
    resource: str


def validate_authorize(params: dict, conn: sqlite3.Connection | None = None
                       ) -> AuthorizeRequest:
    """Prüft die Anfrage, bevor dem Nutzer irgendetwas gezeigt wird.

    Ist client_id oder redirect_uri falsch, darf auf keinen Fall umgeleitet
    werden - sonst wäre der Server eine offene Weiterleitung. Diese Fehler
    tragen deshalb redirect=False.
    """
    client = get_client(params.get("client_id", ""), conn)
    if client is None:
        raise OAuthError("invalid_client", "Unbekannte Anwendung - bitte neu verbinden")
    redirect_uri = params.get("redirect_uri") or ""
    if not redirect_uri and len(client["redirectUris"]) == 1:
        redirect_uri = client["redirectUris"][0]
    if redirect_uri not in client["redirectUris"]:
        raise OAuthError("invalid_request", "Rücksprungadresse passt nicht zur Anwendung")

    if params.get("response_type") != "code":
        raise OAuthError("unsupported_response_type", "Nur response_type=code")
    challenge = params.get("code_challenge") or ""
    if params.get("code_challenge_method") != "S256" or not 43 <= len(challenge) <= 128:
        raise OAuthError("invalid_request", "PKCE mit S256 ist Pflicht")

    return AuthorizeRequest(
        client=client, redirect_uri=redirect_uri, state=params.get("state") or "",
        code_challenge=challenge, scope=normalize_scope(params.get("scope")),
        resource=(params.get("resource") or "")[:500],
    )


def issue_code(req: AuthorizeRequest, user_id: int,
               conn: sqlite3.Connection | None = None) -> str:
    """Gibt die vollständige Rücksprungadresse mit Code zurück."""
    conn = conn or get_connection()
    code = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO oauth_codes (codeHash, clientId, userId, redirectUri, "
        "codeChallenge, scope, resource, expiresAtEpochMillis) VALUES (?,?,?,?,?,?,?,?)",
        (_token_hash(code), req.client["clientId"], user_id, req.redirect_uri,
         req.code_challenge, req.scope, req.resource,
         now_millis() + CODE_SECONDS * 1000),
    )
    return with_params(req.redirect_uri, code=code, state=req.state or None)


def denial_redirect(req: AuthorizeRequest) -> str:
    return with_params(req.redirect_uri, error="access_denied",
                       state=req.state or None)


def with_params(uri: str, **params) -> str:
    """Hängt Parameter an, ohne vorhandene der Rücksprungadresse zu verlieren."""
    parts = urlsplit(uri)
    query = parse_qsl(parts.query, keep_blank_values=True)
    query += [(k, v) for k, v in params.items() if v is not None]
    return urlunsplit(parts._replace(query=urlencode(query)))


# ------------------------------------------------------------- Tokens

def _authenticate_client(client: dict, secret: str | None) -> None:
    if client["authMethod"] == "none":
        return
    if not secret or not client["secretHash"] or not hmac.compare_digest(
            _token_hash(secret), client["secretHash"]):
        raise OAuthError("invalid_client", "Client-Geheimnis falsch", 401)


def _pkce_ok(verifier: str, challenge: str) -> bool:
    if not 43 <= len(verifier or "") <= 128:
        return False
    digest = hashlib.sha256(verifier.encode("ascii", "replace")).digest()
    computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return hmac.compare_digest(computed, challenge)


@contextmanager
def _atomic(conn: sqlite3.Connection) -> Iterator[None]:
    """Alles oder nichts - mit SAVEPOINT, das geht in und außerhalb von BEGIN."""
    conn.execute("SAVEPOINT oauth")
    try:
        yield
    except Exception:
        conn.execute("ROLLBACK TO oauth")
        conn.execute("RELEASE oauth")
        raise
    conn.execute("RELEASE oauth")


def _issue_tokens(conn: sqlite3.Connection, grant_id: int, scope: str) -> dict:
    access = secrets.token_urlsafe(32)
    refresh = secrets.token_urlsafe(32)
    now = now_millis()
    conn.executemany(
        "INSERT INTO oauth_tokens (tokenHash, grantId, kind, expiresAtEpochMillis) "
        "VALUES (?,?,?,?)",
        [(_token_hash(access), grant_id, "access", now + ACCESS_SECONDS * 1000),
         (_token_hash(refresh), grant_id, "refresh", now + REFRESH_DAYS * 86_400_000)],
    )
    return {"access_token": access, "token_type": "Bearer",
            "expires_in": ACCESS_SECONDS, "refresh_token": refresh, "scope": scope}


def exchange(form: dict, basic_auth: tuple[str, str] | None = None,
             conn: sqlite3.Connection | None = None) -> dict:
    """Der Token-Endpunkt: Code oder Auffrischungstoken gegen frische Tokens."""
    conn = conn or get_connection()
    client_id = form.get("client_id") or (basic_auth[0] if basic_auth else "")
    secret = form.get("client_secret") or (basic_auth[1] if basic_auth else None)
    client = get_client(client_id, conn)
    if client is None:
        raise OAuthError("invalid_client", "Unbekannte Anwendung", 401)
    _authenticate_client(client, secret)

    grant_type = form.get("grant_type")
    if grant_type == "authorization_code":
        return _exchange_code(conn, client, form)
    if grant_type == "refresh_token":
        return _exchange_refresh(conn, client, form)
    raise OAuthError("unsupported_grant_type")


def _exchange_code(conn: sqlite3.Connection, client: dict, form: dict) -> dict:
    code_hash = _token_hash(form.get("code") or "")
    row = conn.execute("SELECT * FROM oauth_codes WHERE codeHash = ?",
                       (code_hash,)).fetchone()
    # Ein Code gilt genau einmal, auch wenn der Rest danach scheitert
    conn.execute("DELETE FROM oauth_codes WHERE codeHash = ?", (code_hash,))
    if (row is None or row["clientId"] != client["clientId"]
            or row["expiresAtEpochMillis"] < now_millis()):
        raise OAuthError("invalid_grant", "Code unbekannt, abgelaufen oder verbraucht")
    if (form.get("redirect_uri") or row["redirectUri"]) != row["redirectUri"]:
        raise OAuthError("invalid_grant", "redirect_uri weicht ab")
    if not _pkce_ok(form.get("code_verifier") or "", row["codeChallenge"]):
        raise OAuthError("invalid_grant", "PKCE-Prüfung fehlgeschlagen")

    with _atomic(conn):
        cur = conn.execute(
            "INSERT INTO oauth_grants (clientId, userId, scope, resource, "
            "createdAtEpochMillis) VALUES (?,?,?,?,?)",
            (client["clientId"], row["userId"], row["scope"], row["resource"], now_millis()),
        )
        return _issue_tokens(conn, cur.lastrowid, row["scope"])


def _exchange_refresh(conn: sqlite3.Connection, client: dict, form: dict) -> dict:
    token_hash = _token_hash(form.get("refresh_token") or "")
    row = conn.execute(
        "SELECT t.*, g.clientId, g.scope FROM oauth_tokens t "
        "JOIN oauth_grants g ON g.id = t.grantId "
        "WHERE t.tokenHash = ? AND t.kind = 'refresh'", (token_hash,)
    ).fetchone()
    if row is None or row["clientId"] != client["clientId"]:
        raise OAuthError("invalid_grant", "Auffrischungstoken unbekannt")
    if row["usedAtEpochMillis"] is not None:
        # Schon einmal getauscht: jemand anderes hat eine Kopie. Lieber die
        # Verbindung kappen und neu anmelden lassen als weiter mitspielen.
        conn.execute("DELETE FROM oauth_grants WHERE id = ?", (row["grantId"],))
        raise OAuthError("invalid_grant", "Token wurde bereits verwendet")
    if row["expiresAtEpochMillis"] < now_millis():
        raise OAuthError("invalid_grant", "Auffrischungstoken abgelaufen")

    scope = row["scope"]
    if form.get("scope"):
        # Weniger darf man nachfragen, mehr nicht
        narrowed = [s for s in form["scope"].split() if s in scope.split()]
        scope = " ".join(narrowed) or scope
    with _atomic(conn):
        conn.execute("UPDATE oauth_tokens SET usedAtEpochMillis = ? WHERE tokenHash = ?",
                     (now_millis(), token_hash))
        # Altes Zugriffstoken der Verbindung erledigt sich mit dem neuen
        conn.execute("DELETE FROM oauth_tokens WHERE grantId = ? AND kind = 'access'",
                     (row["grantId"],))
        return _issue_tokens(conn, row["grantId"], scope)


@dataclass
class TokenInfo:
    user_id: int
    username: str
    client_name: str
    scope: str
    resource: str

    @property
    def can_write(self) -> bool:
        return SCOPE_WRITE in self.scope.split()

    @property
    def can_suggest(self) -> bool:
        return self.can_write or SCOPE_IDEAS in self.scope.split()


def check_access_token(token: str, conn: sqlite3.Connection | None = None
                       ) -> TokenInfo | None:
    if not token:
        return None
    conn = conn or get_connection()
    row = conn.execute(
        "SELECT t.expiresAtEpochMillis, g.id AS grantId, g.userId, g.scope, g.resource, "
        "c.name AS clientName, u.username FROM oauth_tokens t "
        "JOIN oauth_grants g ON g.id = t.grantId "
        "JOIN oauth_clients c ON c.clientId = g.clientId "
        "JOIN users u ON u.id = g.userId "
        "WHERE t.tokenHash = ? AND t.kind = 'access'", (_token_hash(token),)
    ).fetchone()
    if row is None or row["expiresAtEpochMillis"] < now_millis():
        return None
    conn.execute("UPDATE oauth_grants SET lastUsedAtEpochMillis = ? WHERE id = ?",
                 (now_millis(), row["grantId"]))
    return TokenInfo(user_id=row["userId"], username=row["username"],
                     client_name=row["clientName"], scope=row["scope"],
                     resource=row["resource"])


# --------------------------------------------------- Verwaltung im Web

def list_grants(user_id: int, conn: sqlite3.Connection | None = None) -> list[dict]:
    conn = conn or get_connection()
    return [dict(r) for r in conn.execute(
        "SELECT g.id, g.scope, g.createdAtEpochMillis, g.lastUsedAtEpochMillis, "
        "c.name AS clientName, c.redirectUris FROM oauth_grants g "
        "JOIN oauth_clients c ON c.clientId = g.clientId "
        "WHERE g.userId = ? ORDER BY g.createdAtEpochMillis DESC", (user_id,)
    )]


def revoke_grant(grant_id: int, user_id: int,
                 conn: sqlite3.Connection | None = None) -> bool:
    """Nur eigene Verbindungen. Die Tokens fallen per Kaskade mit."""
    conn = conn or get_connection()
    cur = conn.execute("DELETE FROM oauth_grants WHERE id = ? AND userId = ?",
                       (grant_id, user_id))
    return cur.rowcount > 0
