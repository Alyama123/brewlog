"""Benutzer, Passwörter, Sitzungen und Gerätetokens.

    python3 tests/test_auth.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "auth.db")

from brewlog import auth, db  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


def expect_error(name: str, fn) -> None:
    try:
        fn()
        check(name, False, "(kein Fehler ausgelöst)")
    except auth.AuthError:
        check(name, True)


def main() -> None:
    db.init_db()
    auth.init_auth()

    print("\nPasswort-Hashing")
    h = auth.hash_password("korrektes-pferd-batterie")
    check("Hash enthält kein Klartextpasswort", "korrektes-pferd" not in h)
    check("richtiges Passwort passt", auth.verify_password("korrektes-pferd-batterie", h))
    check("falsches Passwort passt nicht", not auth.verify_password("falsch", h))
    check("zwei Hashes desselben Passworts sind verschieden",
          auth.hash_password("gleich-gleich-123") != auth.hash_password("gleich-gleich-123"))
    check("kaputter Hash gilt als falsch", not auth.verify_password("x", "murks"))
    check("leerer Hash gilt als falsch", not auth.verify_password("x", ""))

    print("\nBenutzer anlegen")
    check("anfangs keine Benutzer", auth.user_count() == 0)
    user = auth.create_user("alyama", "ein-gutes-passwort")
    check("Benutzer angelegt", user["id"] > 0)
    check("erster Benutzer ist Verwalter", user["isAdmin"] is True)
    check("Zähler stimmt", auth.user_count() == 1)
    expect_error("doppelter Name wird abgelehnt",
                 lambda: auth.create_user("alyama", "noch-ein-passwort"))
    expect_error("Name in anderer Schreibweise wird abgelehnt",
                 lambda: auth.create_user("ALYAMA", "noch-ein-passwort"))
    expect_error("leerer Name wird abgelehnt",
                 lambda: auth.create_user("  ", "noch-ein-passwort"))
    expect_error("zu kurzes Passwort wird abgelehnt",
                 lambda: auth.create_user("zweiter", "kurz"))

    print("\nSitzungen")
    token = auth.create_session(user["id"], "Testbrowser")
    p = auth.session_principal(token)
    check("Sitzung gilt", p is not None and p.is_user)
    check("Benutzername kommt mit", p.username == "alyama")
    check("unbekanntes Token gilt nicht", auth.session_principal("erfunden") is None)
    check("leeres Token gilt nicht", auth.session_principal("") is None)

    conn = db.get_connection()
    stored = conn.execute("SELECT tokenHash FROM sessions").fetchone()[0]
    check("nur der Hash liegt in der Datenbank", stored != token and len(stored) == 64)

    auth.revoke_session(token)
    check("nach Abmelden ungültig", auth.session_principal(token) is None)

    print("\nAbgelaufene Sitzung")
    t2 = auth.create_session(user["id"])
    conn.execute("UPDATE sessions SET expiresAtEpochMillis = 1 WHERE userId = ?",
                 (user["id"],))
    check("abgelaufene Sitzung gilt nicht", auth.session_principal(t2) is None)
    check("und wird aufgeräumt",
          conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0)

    print("\nAlle Sitzungen beenden")
    a = auth.create_session(user["id"])
    b = auth.create_session(user["id"])
    auth.revoke_all_sessions(user["id"])
    check("erste beendet", auth.session_principal(a) is None)
    check("zweite beendet", auth.session_principal(b) is None)

    print("\nGerätetokens")
    raw, meta = auth.create_device_token(user["id"], "Tablet")
    check("Token wird zurückgegeben", len(raw) > 20)
    check("Name gespeichert", meta["name"] == "Tablet")
    dp = auth.device_principal(raw)
    check("Token gilt", dp is not None and dp.kind == "device")
    check("Gerätename kommt mit", dp.device_name == "Tablet")
    check("Token gehört dem Benutzer", dp.user_id == user["id"])
    check("unbekanntes Token gilt nicht", auth.device_principal("erfunden") is None)

    stored = conn.execute("SELECT tokenHash FROM device_tokens").fetchone()[0]
    check("nur der Hash liegt in der Datenbank", stored != raw)

    listed = auth.list_device_tokens(user["id"])
    check("Token wird aufgelistet", len(listed) == 1 and listed[0]["name"] == "Tablet")
    check("Benutzung wird vermerkt", listed[0]["lastUsedAtEpochMillis"] is not None)

    check("widerrufen funktioniert",
          auth.revoke_device_token(listed[0]["tokenHash"], user["id"]))
    check("danach ungültig", auth.device_principal(raw) is None)

    print("\nTokens mit Leserecht")
    check("ohne Angabe volles Recht", dp.read_only is False)
    lese, lmeta = auth.create_device_token(user["id"], "Homepage", scope="read")
    check("Umfang wird zurückgemeldet", lmeta["scope"] == "read")
    check("Lese-Token gilt", auth.device_principal(lese) is not None)
    check("und ist als nur lesend markiert", auth.device_principal(lese).read_only is True)
    check("Umfang steht in der Liste",
          any(t["name"] == "Homepage" and t["scope"] == "read"
              for t in auth.list_device_tokens(user["id"])))
    _, unsinn = auth.create_device_token(user["id"], "Unsinn", scope="admin")
    check("unbekannter Umfang wird nur lesen, nie mehr", unsinn["scope"] == "read")

    print("\nAlter Schlüssel aus der Umgebung gilt weiter")
    legacy = "03347dcb4a2692af9bd4a40c21cc963adf2b46042dab18f2"
    lp = auth.device_principal(legacy, legacy_key=legacy)
    check("Altbestand wird akzeptiert", lp is not None and lp.kind == "device")
    check("als solcher gekennzeichnet", "Altbestand" in (lp.device_name or ""))
    check("handelt im Namen des ersten Benutzers", lp.user_id == user["id"])
    check("falscher Schlüssel nicht",
          auth.device_principal("falsch", legacy_key=legacy) is None)
    check("ohne konfigurierten Altschlüssel nicht",
          auth.device_principal(legacy, legacy_key="") is None)

    print("\nFremde Gerätetokens sind tabu")
    zweiter = auth.create_user("geraeteinhaber", "ein-gutes-passwort")
    raw2, _ = auth.create_device_token(zweiter["id"], "Fremdes Tablet")
    fremd_hash = auth.list_device_tokens(zweiter["id"])[0]["tokenHash"]
    check("fremdes Token nicht in eigener Liste",
          all(t["tokenHash"] != fremd_hash for t in auth.list_device_tokens(user["id"])))
    check("fremdes Token nicht widerrufbar",
          not auth.revoke_device_token(fremd_hash, user["id"]))
    check("es gilt weiterhin", auth.device_principal(raw2) is not None)

    print("\nPasskey-Ablage")
    auth.add_credential(user["id"], "cred-1", "oeffentlicher-schluessel", 0, "iPhone")
    cred = auth.get_credential("cred-1")
    check("gespeichert und gefunden", cred is not None)
    check("Benutzer zugeordnet", cred["userId"] == user["id"])
    check("Benutzername kommt mit", cred["username"] == "alyama")
    check("unbekannter Passkey", auth.get_credential("cred-x") is None)

    auth.touch_credential("cred-1", 5)
    check("Zähler wird fortgeschrieben", auth.get_credential("cred-1")["signCount"] == 5)
    check("Liste je Benutzer", len(auth.list_credentials(user["id"])) == 1)
    check("es gibt Passkeys", auth.any_credentials())

    other = auth.create_user("fremder", "ein-anderes-passwort")
    check("weitere sind es nicht", other["isAdmin"] is False)
    check("fremder Benutzer kann nicht löschen",
          not auth.delete_credential("cred-1", other["id"]))
    check("eigener Benutzer kann löschen",
          auth.delete_credential("cred-1", user["id"]))
    check("danach keine Passkeys mehr", not auth.any_credentials())

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
