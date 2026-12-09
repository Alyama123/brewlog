"""Prüft Schlüsselvergleich, Sperre nach Fehlversuchen und Schlüsselstärke.

    python3 tests/test_security.py
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brewlog import security  # noqa: E402
from brewlog.security import FailureTracker, WeakKeyError, check_key_strength, keys_match  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


class FakeRequest:
    def __init__(self, host="1.2.3.4", headers=None):
        self.client = type("C", (), {"host": host})()
        self.headers = headers or {}


def main() -> None:
    print("\nSchlüsselvergleich")
    check("gleicher Schlüssel passt", keys_match("abc123", "abc123"))
    check("anderer Schlüssel passt nicht", not keys_match("abc124", "abc123"))
    check("leerer Schlüssel passt nicht", not keys_match("", "abc123"))
    check("Präfix allein genügt nicht", not keys_match("abc", "abc123"))
    check("Umlaute brechen nicht", not keys_match("äöü", "abc123"))

    print("\nSchlüsselstärke beim Start")
    for bad, label in [
        ("", "leer"),
        ("hier-einen-langen-zufaelligen-schluessel-eintragen", "Platzhalter aus .env.example"),
        ("changeme", "changeme"),
        ("kurz123", "zu kurz"),
    ]:
        try:
            check_key_strength(bad)
            check(f"{label} wird abgelehnt", False, "(wurde akzeptiert)")
        except WeakKeyError:
            check(f"{label} wird abgelehnt", True)

    try:
        check_key_strength("03347dcb4a2692af9bd4a40c21cc963adf2b46042dab18f2")
        check("langer Zufallsschlüssel wird akzeptiert", True)
    except WeakKeyError as e:
        check("langer Zufallsschlüssel wird akzeptiert", False, str(e))

    print("\nSperre nach Fehlversuchen")
    t = FailureTracker()
    origin = "10.0.0.1"
    for i in range(security.MAX_FAILURES - 1):
        locked = t.record_failure(origin)
        if locked:
            check("sperrt nicht zu früh", False, f"(schon bei Versuch {i+1})")
            break
    else:
        check("sperrt nicht zu früh", True)
    check("noch nicht gesperrt", t.is_locked(origin) == 0)

    t.record_failure(origin)
    check("sperrt beim Erreichen der Grenze", t.is_locked(origin) > 0)
    check("Sperrdauer plausibel", 0 < t.is_locked(origin) <= security.LOCKOUT_SECONDS)

    print("\nAndere Herkunft ist nicht betroffen")
    check("zweite Adresse frei", t.is_locked("10.0.0.2") == 0)

    print("\nErfolg löscht die Zählung")
    t2 = FailureTracker()
    t2.record_failure("10.0.0.3")
    t2.record_failure("10.0.0.3")
    t2.record_success("10.0.0.3")
    for _ in range(security.MAX_FAILURES - 1):
        t2.record_failure("10.0.0.3")
    check("Zähler wurde zurückgesetzt", t2.is_locked("10.0.0.3") == 0)

    print("\nAltes Fenster läuft ab")
    t3 = FailureTracker()
    t3._failures["10.0.0.4"] = __import__("collections").deque(
        [time.time() - security.WINDOW_SECONDS - 10] * (security.MAX_FAILURES - 1)
    )
    t3.record_failure("10.0.0.4")
    check("veraltete Versuche zählen nicht mit", t3.is_locked("10.0.0.4") == 0)

    print("\nHerkunft: Weiterleitungs-Header nur bei vertrauenswürdigem Proxy")
    os.environ.pop("BREWLOG_TRUST_PROXY", None)
    spoofed = FakeRequest(host="9.9.9.9", headers={"x-forwarded-for": "1.1.1.1"})
    check("gefälschter Header wird ignoriert",
          security.client_origin(spoofed) == "9.9.9.9",
          f"({security.client_origin(spoofed)})")

    os.environ["BREWLOG_TRUST_PROXY"] = "1"
    check("mit Proxy wird der Header genutzt",
          security.client_origin(spoofed) == "1.1.1.1",
          f"({security.client_origin(spoofed)})")
    cf = FakeRequest(host="9.9.9.9", headers={"cf-connecting-ip": "2.2.2.2",
                                              "x-forwarded-for": "1.1.1.1"})
    check("Cloudflare-Header hat Vorrang", security.client_origin(cf) == "2.2.2.2")

    print("\nNur der eingetragene Proxy darf Herkunft behaupten")
    tunnel = FakeRequest(host="172.19.0.5", headers={"cf-connecting-ip": "2.2.2.2"})
    heimnetz = FakeRequest(host="172.19.0.1", headers={"cf-connecting-ip": "2.2.2.2"})
    os.environ["BREWLOG_TRUSTED_PROXIES"] = "172.19.0.5"
    check("Anfrage vom Tunnel: Header gilt", security.client_origin(tunnel) == "2.2.2.2")
    check("Anfrage aus dem Heimnetz: Header wird ignoriert",
          security.client_origin(heimnetz) == "172.19.0.1",
          f"({security.client_origin(heimnetz)})")
    os.environ["BREWLOG_TRUSTED_PROXIES"] = "10.0.0.0/8, 172.19.0.4/31"
    check("Netze werden verstanden", security.proxy_trusted(tunnel)
          and not security.proxy_trusted(heimnetz))
    os.environ["BREWLOG_TRUSTED_PROXIES"] = "localhost"
    check("Namen werden aufgelöst",
          security.proxy_trusted(FakeRequest(host="127.0.0.1"))
          and not security.proxy_trusted(tunnel))
    os.environ["BREWLOG_TRUSTED_PROXIES"] = "gibt-es-nicht.invalid"
    check("unauflösbarer Name vertraut niemandem", not security.proxy_trusted(tunnel))
    os.environ.pop("BREWLOG_TRUSTED_PROXIES", None)
    os.environ.pop("BREWLOG_TRUST_PROXY", None)
    os.environ["BREWLOG_TRUSTED_PROXIES"] = "172.19.0.5"
    check("ohne BREWLOG_TRUST_PROXY gilt die Liste nicht", not security.proxy_trusted(tunnel))
    os.environ.pop("BREWLOG_TRUSTED_PROXIES", None)

    print("\nSicherheits-Header")
    csp = security.SECURITY_HEADERS["Content-Security-Policy"]
    check("CSP verbietet fremde Quellen", "default-src 'self'" in csp)
    check("CSP verbietet Einbetten", "frame-ancestors 'none'" in csp)
    check("kein MIME-Raten", security.SECURITY_HEADERS["X-Content-Type-Options"] == "nosniff")

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
