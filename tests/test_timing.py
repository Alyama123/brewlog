"""Zeitmessung ab den ersten Tropfen.

    python3 tests/test_timing.py

Die Zielfenster des Dial-In gelten ab Pumpenstart. Wer ab den ersten
Tropfen misst - viele Waagen starten ihre Uhr von selbst, sobald Gewicht
ankommt -, dessen Zeiten sind um die Vorlaufzeit kürzer. Statt die Zeiten
umzurechnen, wandert das Fenster nach vorn; die Zahlen, die der Nutzer
liest, bleiben in seiner Messweise.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DB = os.path.join(tempfile.mkdtemp(), "zeit.db")
os.environ["BREWLOG_DB"] = DB

failures: list[str] = []


def check(name: str, got, expected) -> None:
    ok = got == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {name:50} {got!r}")
    if not ok:
        failures.append(f"{name}: {got!r} statt {expected!r}")


def main() -> None:
    # Eine users-Tabelle im alten Format, ohne die neue Spalte
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, "
              "username TEXT NOT NULL UNIQUE COLLATE NOCASE, passwordHash TEXT NOT NULL, "
              "isAdmin INTEGER NOT NULL DEFAULT 0, createdAtEpochMillis INTEGER NOT NULL)")
    c.execute("INSERT INTO users (username, passwordHash, createdAtEpochMillis) "
              "VALUES ('alt', 'x', 1)")
    c.commit()
    c.close()

    from brewlog import auth, db
    from brewlog.dialin import suggest, target_window

    print("\nZielfenster")
    check("Ristretto ab Pumpe", target_window("ESPRESSO", 1.5), (20, 28))
    check("Ristretto ab Tropfen, 8 s Vorlauf", target_window("ESPRESSO", 1.5, 8), (12, 20))
    check("klassisch ab Tropfen", target_window("ESPRESSO", 2.0, 8), (17, 24))
    check("Handfilter bleibt unverschoben", target_window("POUR_OVER", 15, 8), (150, 260))
    check("großer Vorlauf läuft nicht ins Negative", target_window("ESPRESSO", 1.5, 40), (1, 2))

    print("\nEinordnung")
    shot = {"doseGrams": 18, "yieldGrams": 27, "brewTimeSeconds": 25,
            "waterTempCelsius": 93, "rating": 3, "sourness": 1}
    check("25 s ab Pumpe gilt als im Ziel", suggest(shot, "ESPRESSO", None, "de")["flowPhase"], "ON_TARGET")
    # Der Shot aus dem Gespräch: 25 s ab Tropfen sind in Wahrheit 33 s
    check("25 s ab Tropfen gilt als lang", suggest(shot, "ESPRESSO", None, "de", 8)["flowPhase"], "SLOW")
    check("angezeigte Zeit bleibt die gemessene",
          suggest(shot, "ESPRESSO", None, "de", 8)["suggestedTimeSeconds"], 25)

    print("\nEinstellung am Konto")
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)")}
    check("Spalte in alter Tabelle nachgerüstet", "firstDropSeconds" in cols, True)
    uid = conn.execute("SELECT id FROM users WHERE username='alt'").fetchone()[0]
    check("bestehendes Konto misst ab Pumpe", auth.first_drop_seconds(uid), 0)
    check("speichern", auth.set_first_drop_seconds(uid, 8), 8)
    check("lesen", auth.first_drop_seconds(uid), 8)
    check("nach oben begrenzt", auth.set_first_drop_seconds(uid, 99), auth.FIRST_DROP_MAX)
    check("negativ wird 0", auth.set_first_drop_seconds(uid, -3), 0)
    check("Unsinn wird 0", auth.set_first_drop_seconds(uid, "viel"), 0)
    auth.init_auth()
    check("zweiter Start ändert nichts", auth.first_drop_seconds(uid), 0)

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
