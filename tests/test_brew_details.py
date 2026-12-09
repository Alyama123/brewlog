"""Druck, Zeitbezug je Brew und Milchgetränke.

    python3 tests/test_brew_details.py

Seit dem Flow-Control-Kit hängt der Geschmack am abgelesenen Druck, und ob
die Uhr ab Pumpe oder ab den ersten Tropfen lief, ist nicht mehr bei jedem
Brew gleich. Beides steht jetzt am Brew selbst. Milch ebenso - ein Latte
verdient eine andere Bewertung als derselbe Shot pur.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DB = os.path.join(tempfile.mkdtemp(), "details.db")
os.environ["BREWLOG_DB"] = DB

failures: list[str] = []


def check(name: str, got, expected) -> None:
    ok = got == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {name:55} {got!r}")
    if not ok:
        failures.append(f"{name}: {got!r} statt {expected!r}")


def main() -> None:
    # Bestand von vor diesen Feldern: brews und recipes ohne die neuen Spalten
    c = sqlite3.connect(DB)
    c.execute("CREATE TABLE brews (uuid TEXT PRIMARY KEY, ownerId INTEGER, "
              "dateEpochMillis INTEGER NOT NULL, beanUuid TEXT, deviceUuid TEXT, "
              "recipeUuid TEXT, doseGrams REAL NOT NULL DEFAULT 15, "
              "yieldGrams REAL NOT NULL DEFAULT 250, brewTimeSeconds INTEGER NOT NULL DEFAULT 0, "
              "waterTempCelsius REAL NOT NULL DEFAULT 94, grindSetting TEXT NOT NULL DEFAULT '', "
              "rating INTEGER NOT NULL DEFAULT 3, notes TEXT NOT NULL DEFAULT '', "
              "updatedAtEpochMillis INTEGER NOT NULL, isDeleted INTEGER NOT NULL DEFAULT 0)")
    c.execute("INSERT INTO brews (uuid, dateEpochMillis, doseGrams, yieldGrams, "
              "brewTimeSeconds, rating, updatedAtEpochMillis) "
              "VALUES ('alt', 1, 17, 80, 18, 5, 1)")
    c.execute("CREATE TABLE recipes (uuid TEXT PRIMARY KEY, ownerId INTEGER, "
              "name TEXT NOT NULL, createdAtEpochMillis INTEGER NOT NULL, "
              "updatedAtEpochMillis INTEGER NOT NULL, isDeleted INTEGER NOT NULL DEFAULT 0)")
    c.execute("INSERT INTO recipes (uuid, name, createdAtEpochMillis, updatedAtEpochMillis) "
              "VALUES ('r-alt', 'Big Sur', 1, 1)")
    c.commit()
    c.close()

    from brewlog import auth, backup, db
    from brewlog.dialin import drop_offset, suggest
    from brewlog.stats import milk_by_bean, pressure_by_bean
    from brewlog.sync import apply_incoming

    db.init_db()
    auth.init_auth()
    conn = db.get_connection()

    print("\nAufstieg")
    old = dict(conn.execute("SELECT * FROM brews WHERE uuid='alt'").fetchone())
    check("Druck im Bestand leer", old["pressureBar"], None)
    check("Zeitbezug im Bestand leer = wie eingestellt", old["timedFrom"], None)
    check("Bestand gilt als pur", old["withMilk"], 0)
    recipe = dict(conn.execute("SELECT * FROM recipes WHERE uuid='r-alt'").fetchone())
    check("Rezept ohne Druckvorgabe", recipe["pressureBar"], None)
    check("Rezept kein Milchgetränk", recipe["isMilkDrink"], 0)

    print("\nDruck")
    check("Zahl bleibt", db.normalize_pressure(6), 6.0)
    check("Komma vom Handy", db.normalize_pressure("4,5"), 4.5)
    check("auf eine Stelle gerundet", db.normalize_pressure(6.04), 6.0)
    check("leer bleibt leer", db.normalize_pressure(""), None)
    check("0 ist ein leeres Feld, kein Messwert", db.normalize_pressure(0), None)
    check("über 20 bar ist ein Tippfehler", db.normalize_pressure(60), None)
    check("Text wird leer", db.normalize_pressure("viel"), None)

    print("\nZeitbezug")
    check("PUMP", db.normalize_timed_from("PUMP"), "PUMP")
    check("klein geschrieben", db.normalize_timed_from("first_drop"), "FIRST_DROP")
    check("Unbekanntes wird leer", db.normalize_timed_from("UHR"), None)
    check("ab Pumpe: kein Vorlauf", drop_offset({"timedFrom": "PUMP"}, 9), 0)
    check("ab Tropfen: eingestellter Vorlauf", drop_offset({"timedFrom": "FIRST_DROP"}, 9), 9)
    check("ab Tropfen ohne Einstellung: Ersatzwert",
          drop_offset({"timedFrom": "FIRST_DROP"}, 0), 8)
    check("ohne Angabe: wie eingestellt", drop_offset({}, 9), 9)
    check("ohne Angabe, eingestellt ab Pumpe", drop_offset({"timedFrom": None}, 0), 0)

    # Derselbe 25-s-Shot, einmal so, einmal so gemessen
    shot = {"doseGrams": 18, "yieldGrams": 27, "brewTimeSeconds": 25,
            "waterTempCelsius": 93, "rating": 3, "sourness": 1}
    pump = suggest({**shot, "timedFrom": "PUMP"}, "ESPRESSO", None, "de", 9)
    drops = suggest({**shot, "timedFrom": "FIRST_DROP"}, "ESPRESSO", None, "de", 9)
    check("ab Pumpe trotz Tropfen-Einstellung im Ziel", pump["flowPhase"], "ON_TARGET")
    check("Fenster ab Pumpe nicht verschoben", pump["fromDrops"], False)
    check("ab Tropfen gilt als lang", drops["flowPhase"], "SLOW")
    check("Fenster ab Tropfen verschoben", drops["fromDrops"], True)
    check("Mokka nie verschoben",
          suggest({**shot, "timedFrom": "FIRST_DROP"}, "MOKA_POT", None, "de", 9)["fromDrops"],
          False)

    print("\nSpeichern")
    owner = auth.create_user("alex", "ein-gutes-passwort")["id"]
    db.upsert(conn, "beans", {"uuid": "g", "ownerId": owner, "name": "Guatemala",
                              "createdAtEpochMillis": 1, "updatedAtEpochMillis": 1})
    base = {"ownerId": owner, "beanUuid": "g", "dateEpochMillis": 5,
            "doseGrams": 17, "yieldGrams": 80, "updatedAtEpochMillis": 5}
    db.upsert(conn, "brews", {**base, "uuid": "w1", "pressureBar": "6", "timedFrom": "first_drop",
                              "withMilk": True, "rating": 5})
    row = dict(conn.execute("SELECT * FROM brews WHERE uuid='w1'").fetchone())
    check("Druck gespeichert", row["pressureBar"], 6.0)
    check("Zeitbezug vereinheitlicht", row["timedFrom"], "FIRST_DROP")
    check("Milch als 1", row["withMilk"], 1)

    print("\nApp-Sync lässt Webfelder stehen")
    # Die Android-App kennt Druck, Zeitbezug und Milch nicht und schickt sie nie
    apply_incoming(conn, "brews", {"uuid": "w1", "beanUuid": "g", "dateEpochMillis": 5,
                                   "doseGrams": 17, "yieldGrams": 82, "rating": 5,
                                   "updatedAtEpochMillis": 50}, owner)
    row = dict(conn.execute("SELECT * FROM brews WHERE uuid='w1'").fetchone())
    check("App-Änderung angekommen", row["yieldGrams"], 82.0)
    check("Druck überlebt den Sync", row["pressureBar"], 6.0)
    check("Zeitbezug überlebt den Sync", row["timedFrom"], "FIRST_DROP")
    check("Milch überlebt den Sync", row["withMilk"], 1)
    apply_incoming(conn, "brews", {"uuid": "neu", "dateEpochMillis": 6,
                                   "updatedAtEpochMillis": 60}, owner)
    row = dict(conn.execute("SELECT * FROM brews WHERE uuid='neu'").fetchone())
    check("neuer App-Brew ohne Druck", row["pressureBar"], None)

    print("\nSicherung")
    db.upsert(conn, "recipes", {"uuid": "r1", "ownerId": owner, "name": "Latte",
                                "pressureBar": 9, "isMilkDrink": 1,
                                "createdAtEpochMillis": 1, "updatedAtEpochMillis": 1})
    data = backup.export_all(conn, owner)
    exported = next(b for b in data["brews"] if b["uuid"] == "w1")
    check("Export: Druck", exported["pressureBar"], 6.0)
    check("Export: Zeitbezug", exported["timedFrom"], "FIRST_DROP")
    check("Export: Milch", exported["withMilk"], True)
    latte = next(r for r in data["recipes"] if r["uuid"] == "r1")
    check("Export: Rezept Milchgetränk", latte["isMilkDrink"], True)

    other = auth.create_user("zweit", "ein-gutes-passwort")["id"]
    backup.import_all(conn, data, other)
    # Beim Einspielen bekommen die Zeilen neue UUIDs oder behalten sie -
    # hier zählt nur, dass die Werte mitkommen
    back = conn.execute("SELECT pressureBar, timedFrom, withMilk FROM brews "
                        "WHERE ownerId = ? AND pressureBar IS NOT NULL", (other,)).fetchone()
    check("Import: Werte kommen mit", tuple(back) if back else None, (6.0, "FIRST_DROP", 1))
    legacy = {"version": data["version"], "beans": [], "devices": [], "recipes": [],
              "brews": [{"uuid": "vorher", "dateEpochMillis": 1, "rating": 4}]}
    backup.import_all(conn, legacy, other)
    row = conn.execute("SELECT pressureBar, timedFrom, withMilk FROM brews "
                       "WHERE uuid='vorher'").fetchone()
    check("alte Sicherung: leer und pur", tuple(row), (None, None, 0))

    print("\nStatistik")
    names = {"g": "Guatemala", "p": "Peru"}
    brews = [
        {"beanUuid": "p", "pressureBar": 6.1, "rating": 5, "sweetness": 5, "withMilk": 0},
        {"beanUuid": "p", "pressureBar": 5.9, "rating": 4, "sweetness": None, "withMilk": 0},
        {"beanUuid": "p", "pressureBar": 4.5, "rating": 3, "sweetness": 2, "withMilk": 0},
        {"beanUuid": "p", "pressureBar": None, "rating": 2, "sweetness": 1, "withMilk": 1},
        {"beanUuid": "g", "pressureBar": None, "rating": 4, "sweetness": None, "withMilk": 0},
    ]
    pressure = pressure_by_bean(brews, names)
    check("nur Bohnen mit notiertem Druck", [g["name"] for g in pressure], ["Peru"])
    steps = pressure[0]["steps"]
    check("auf halbe bar zusammengefasst", [(s["bar"], s["count"]) for s in steps],
          [(4.5, 1), (6.0, 2)])
    check("Bewertung je Druck gemittelt", steps[1]["rating"], 4.5)
    check("Süße nur über beurteilte Brews", steps[1]["sweetness"], 5.0)
    milk = milk_by_bean(brews, names)
    check("nur Bohnen mit Milch-Brews", [g["name"] for g in milk], ["Peru"])
    check("pur gegen Milch", (milk[0]["straight"], milk[0]["milk"]),
          ({"count": 3, "rating": 4.0}, {"count": 1, "rating": 2.0}))

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
