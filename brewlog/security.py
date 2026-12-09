"""Absicherung des Servers.

Die Anwendung kennt keine Benutzerkonten, sondern einen gemeinsamen API-Key.
Das ist für ein Werkzeug im Heimnetz vertretbar, macht den Schlüssel aber zum
einzigen Tor – und ein einzelnes Tor muss man ordentlich bewachen:

* Der Vergleich läuft zeitkonstant. Ein naives ``==`` bricht beim ersten
  falschen Zeichen ab; aus den Antwortzeiten lässt sich der Schlüssel sonst
  Zeichen für Zeichen erraten.
* Fehlversuche werden gezählt und gesperrt. Ohne Bremse ist ein Schlüssel
  nur so gut wie die Bandbreite des Angreifers.
* Zu kurze oder offensichtliche Schlüssel verweigert der Server beim Start.

Was hier NICHT passiert: Verschlüsselung. Der Server spricht HTTP. Wer ihn über
das Internet erreichbar macht, gehört hinter einen Tunnel oder Reverse Proxy
mit TLS – siehe README.
"""

from __future__ import annotations

import hmac
import ipaddress
import logging
import os
import socket
import time
from collections import deque

log = logging.getLogger("brewlog.security")

# Nach so vielen Fehlversuchen innerhalb des Fensters wird gesperrt
MAX_FAILURES = 8
WINDOW_SECONDS = 900          # 15 Minuten
LOCKOUT_SECONDS = 900

# Offensichtlich untaugliche Schlüssel – Platzhalter aus der Beispieldatei
FORBIDDEN = {
    "hier-einen-langen-zufaelligen-schluessel-eintragen",
    "changeme", "secret", "password", "brewlog", "test", "probe",
}
MIN_KEY_LENGTH = 16
RECOMMENDED_KEY_LENGTH = 32


class WeakKeyError(RuntimeError):
    pass


def check_key_strength(key: str) -> None:
    """Verweigert den Start bei einem untauglichen Schlüssel.

    Lieber ein Container, der nicht hochkommt, als einer, der mit
    ``changeme`` im Internet steht.
    """
    if not key:
        raise WeakKeyError(
            "BREWLOG_API_KEY ist nicht gesetzt. Erzeuge einen mit: openssl rand -hex 24"
        )
    if key.strip().lower() in FORBIDDEN:
        raise WeakKeyError(
            "BREWLOG_API_KEY ist ein Platzhalter. Erzeuge einen eigenen mit: "
            "openssl rand -hex 24"
        )
    if len(key) < MIN_KEY_LENGTH:
        raise WeakKeyError(
            f"BREWLOG_API_KEY ist mit {len(key)} Zeichen zu kurz "
            f"(mindestens {MIN_KEY_LENGTH}). Erzeuge einen mit: openssl rand -hex 24"
        )
    if len(key) < RECOMMENDED_KEY_LENGTH:
        log.warning(
            "BREWLOG_API_KEY ist kürzer als %d Zeichen. Für den Betrieb über das "
            "Internet dringend länger wählen.", RECOMMENDED_KEY_LENGTH
        )


def keys_match(provided: str, expected: str) -> bool:
    """Zeitkonstanter Vergleich – die Laufzeit verrät nichts über den Inhalt."""
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


class FailureTracker:
    """Zählt Fehlversuche je Herkunft und sperrt vorübergehend.

    Bewusst im Arbeitsspeicher: Ein Neustart hebt Sperren auf, dafür braucht es
    keine weitere Abhängigkeit. Für ein Werkzeug dieser Größe ist das der
    richtige Tausch.
    """

    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = {}
        self._locked_until: dict[str, float] = {}

    def is_locked(self, origin: str) -> float:
        """Verbleibende Sperrzeit in Sekunden, 0 wenn nicht gesperrt."""
        until = self._locked_until.get(origin, 0)
        remaining = until - time.time()
        if remaining <= 0:
            self._locked_until.pop(origin, None)
            return 0
        return remaining

    def record_failure(self, origin: str) -> bool:
        """Verbucht einen Fehlversuch. Gibt zurück, ob dadurch gesperrt wurde."""
        now = time.time()
        attempts = self._failures.setdefault(origin, deque())
        attempts.append(now)
        while attempts and now - attempts[0] > WINDOW_SECONDS:
            attempts.popleft()

        if len(attempts) >= MAX_FAILURES:
            self._locked_until[origin] = now + LOCKOUT_SECONDS
            attempts.clear()
            log.warning(
                "Zu viele fehlgeschlagene Anmeldungen von %s – für %d Minuten gesperrt",
                origin, LOCKOUT_SECONDS // 60,
            )
            return True

        log.info("Fehlgeschlagene Anmeldung von %s (%d/%d)",
                 origin, len(attempts), MAX_FAILURES)
        self._prune(now)
        return False

    def record_success(self, origin: str) -> None:
        self._failures.pop(origin, None)
        self._locked_until.pop(origin, None)

    def _prune(self, now: float) -> None:
        """Hält den Speicher klein, falls jemand mit vielen Adressen anklopft."""
        if len(self._failures) < 1000:
            return
        stale = [k for k, v in self._failures.items()
                 if not v or now - v[-1] > WINDOW_SECONDS]
        for k in stale:
            self._failures.pop(k, None)


tracker = FailureTracker()


_PROXY_CACHE_SECONDS = 60
_proxy_cache: tuple[float, str, list] = (0.0, "", [])


def _trusted_networks() -> list | None:
    """BREWLOG_TRUSTED_PROXIES als Netze; None = nicht gesetzt.

    Erlaubt IPs, Netze (10.0.0.0/8) und Namen. Namen werden aufgelöst und eine
    Minute zwischengespeichert - im Docker-Netz ändert sich die IP eines
    Containers bei jedem Neustart, sein Name nicht.
    """
    global _proxy_cache
    raw = os.environ.get("BREWLOG_TRUSTED_PROXIES", "").strip()
    if not raw:
        return None
    stamp, cached_raw, nets = _proxy_cache
    if cached_raw == raw and time.monotonic() - stamp < _PROXY_CACHE_SECONDS:
        return nets
    nets = []
    for entry in (e.strip() for e in raw.split(",")):
        if not entry:
            continue
        try:
            nets.append(ipaddress.ip_network(entry, strict=False))
            continue
        except ValueError:
            pass
        try:
            for info in socket.getaddrinfo(entry, None):
                nets.append(ipaddress.ip_network(info[4][0]))
        except OSError:
            log.warning("BREWLOG_TRUSTED_PROXIES: %s nicht auflösbar", entry)
    _proxy_cache = (time.monotonic(), raw, nets)
    return nets


def proxy_trusted(request) -> bool:
    """Dürfen wir den Weiterleitungs-Headern dieser Anfrage glauben?

    Nur mit BREWLOG_TRUST_PROXY. Ist zusätzlich BREWLOG_TRUSTED_PROXIES
    gesetzt, nur wenn die Anfrage tatsächlich von dort kommt - sonst könnte
    jeder, der den Server direkt erreicht (etwa im Heimnetz), sich per
    erfundenem CF-Connecting-IP eine frische Fehlerzählung verschaffen.
    Ohne die Liste bleibt es beim alten Verhalten.
    """
    if os.environ.get("BREWLOG_TRUST_PROXY", "").lower() not in ("1", "true", "yes"):
        return False
    nets = _trusted_networks()
    if nets is None:
        return True
    host = request.client.host if request.client else ""
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(addr in net for net in nets)


def client_origin(request) -> str:
    """Herkunft der Anfrage für die Fehlerzählung.

    Weiterleitungs-Header werden nur ausgewertet, wenn die Anfrage von einem
    vertrauenswürdigen Proxy kommt (proxy_trusted). Sonst könnte sich jeder
    durch einen erfundenen Header eine frische Zählung verschaffen.
    """
    if proxy_trusted(request):
        forwarded = (
            request.headers.get("cf-connecting-ip")
            or request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        )
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unbekannt"


# Ohne externe Ressourcen und ohne Inline-Skripte kann die Richtlinie streng
# ausfallen. Sollte später etwas nachgeladen werden, muss sie hier erweitert
# werden - sonst blockiert der Browser es kommentarlos.
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; "
        "img-src 'self' data:; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "geolocation=(), camera=(), microphone=(), interest-cohort=()",
}
