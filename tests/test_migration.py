"""Aufstieg einer bestehenden Datenbank auf das Kontenmodell.

    python3 tests/test_migration.py

Die übrigen Tests starten immer mit einer leeren Datenbank – dort legt
CREATE TABLE gleich alle Spalten an, und der Aufstieg wird nie durchlaufen.
Genau deshalb ist ein Index auf `ownerId` vor dem Anlegen der Spalte durch alle
Prüfungen gekommen und erst auf echten Daten gescheitert.

Dieser Test baut eine Datenbank im alten Format nach und lässt sie hochziehen.
"""

from __future__ import annotations

import os
import sqlite3
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

DB = os.path.join(tempfile.mkdtemp(), "alt.db")
os.environ["BREWLOG_DB"] = DB

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


# Schema wie vor den Benutzerkonten: mit uuid und Sync-Feldern, ohne ownerId
ALT = """
CREATE TABLE devices (uuid TEXT PRIMARY KEY, name TEXT NOT NULL,
    category TEXT NOT NULL, isCustom INTEGER NOT NULL DEFAULT 0,
    defaultRatio REAL NOT NULL DEFAULT 16, createdAtEpochMillis INTEGER NOT NULL,
    updatedAtEpochMillis INTEGER NOT NULL, isDeleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE beans (uuid TEXT PRIMARY KEY, name TEXT NOT NULL,
    roaster TEXT NOT NULL DEFAULT '', origin TEXT NOT NULL DEFAULT '',
    variety TEXT NOT NULL DEFAULT '', process TEXT NOT NULL DEFAULT 'WASHED',
    roastLevel TEXT NOT NULL DEFAULT 'MEDIUM', roastDateEpochDay INTEGER,
    purchaseDateEpochDay INTEGER NOT NULL DEFAULT 0,
    weightGrams REAL NOT NULL DEFAULT 250, remainingGrams REAL NOT NULL DEFAULT 250,
    price REAL, notes TEXT NOT NULL DEFAULT '', photoUri TEXT,
    isArchived INTEGER NOT NULL DEFAULT 0, createdAtEpochMillis INTEGER NOT NULL,
    updatedAtEpochMillis INTEGER NOT NULL, isDeleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE recipes (uuid TEXT PRIMARY KEY, name TEXT NOT NULL, deviceUuid TEXT,
    doseGrams REAL NOT NULL DEFAULT 15, targetYieldGrams REAL NOT NULL DEFAULT 250,
    waterTempCelsius REAL NOT NULL DEFAULT 94, grindSetting TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '', isFavorite INTEGER NOT NULL DEFAULT 0,
    createdAtEpochMillis INTEGER NOT NULL, updatedAtEpochMillis INTEGER NOT NULL,
    isDeleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE recipe_steps (uuid TEXT PRIMARY KEY, recipeUuid TEXT NOT NULL,
    `order` INTEGER NOT NULL DEFAULT 0, timeOffsetSeconds INTEGER NOT NULL DEFAULT 0,
    instruction TEXT NOT NULL DEFAULT '', waterAmountGrams REAL,
    updatedAtEpochMillis INTEGER NOT NULL, isDeleted INTEGER NOT NULL DEFAULT 0);
CREATE TABLE brews (uuid TEXT PRIMARY KEY, dateEpochMillis INTEGER NOT NULL,
    beanUuid TEXT, deviceUuid TEXT, recipeUuid TEXT,
    doseGrams REAL NOT NULL DEFAULT 15, yieldGrams REAL NOT NULL DEFAULT 250,
    brewTimeSeconds INTEGER NOT NULL DEFAULT 0, waterTempCelsius REAL NOT NULL DEFAULT 94,
    grindSetting TEXT NOT NULL DEFAULT '', tds REAL, rating INTEGER NOT NULL DEFAULT 3,
    sourness INTEGER NOT NULL DEFAULT 0, bitterness INTEGER NOT NULL DEFAULT 0,
    strength INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '',
    isDialIn INTEGER NOT NULL DEFAULT 0, dialInRound INTEGER NOT NULL DEFAULT 0,
    updatedAtEpochMillis INTEGER NOT NULL, isDeleted INTEGER NOT NULL DEFAULT 0);
"""


def build_old_database() -> None:
    c = sqlite3.connect(DB)
    c.executescript(ALT)
    c.execute("INSERT INTO devices VALUES ('d1','Siebträger','ESPRESSO',0,2.0,1,1,0)")
    c.execute("INSERT INTO beans (uuid,name,createdAtEpochMillis,updatedAtEpochMillis) "
              "VALUES ('b1','Bestandsbohne',1,1)")
    c.execute("INSERT INTO recipes (uuid,name,grindSetting,createdAtEpochMillis,updatedAtEpochMillis) "
              "VALUES ('r1','Bestandsrezept','7,5',1,1)")
    c.execute("INSERT INTO recipe_steps (uuid,recipeUuid,instruction,updatedAtEpochMillis) "
              "VALUES ('s1','r1','Aufgießen',1)")
    c.execute("INSERT INTO brews (uuid,dateEpochMillis,beanUuid,notes,grindSetting,updatedAtEpochMillis) "
              "VALUES ('w1',1,'b1','Alter Brew','8,5',1)")
    # Ein Wort darf der Aufstieg nicht anfassen
    c.execute("INSERT INTO brews (uuid,dateEpochMillis,notes,grindSetting,updatedAtEpochMillis) "
              "VALUES ('w2',1,'Wortangabe','Fein',1)")
    c.commit()
    c.close()


def main() -> None:
    build_old_database()

    from brewlog import auth, db  # erst jetzt, damit BREWLOG_DB greift

    print("\nAufstieg einer bestehenden Datenbank")
    try:
        db.init_db()
        auth.init_auth()
        check("init_db läuft durch", True)
    except Exception as e:
        check("init_db läuft durch", False, f"({e})")
        print("\nFEHLGESCHLAGEN")
        sys.exit(1)

    conn = db.get_connection()
    for table in ("devices", "beans", "recipes", "recipe_steps", "brews"):
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        check(f"{table} hat ownerId", "ownerId" in cols)

    print("\nBestand gilt als Kaffee")
    # Tee kam später dazu. Zeilen von vorher haben keine Art - ALTER TABLE muss
    # sie über die Vorgabe füllen, sonst stünde der ganze Bestand ohne Art da
    # und fiele aus jeder Frischeberechnung.
    check("Bohne ist Kaffee",
          conn.execute("SELECT kind FROM beans WHERE uuid='b1'").fetchone()[0] == "COFFEE")
    check("Gerät ist Kaffee",
          conn.execute("SELECT kind FROM devices WHERE uuid='d1'").fetchone()[0] == "COFFEE")
    check("Teesorte bleibt leer",
          conn.execute("SELECT teaType FROM beans WHERE uuid='b1'").fetchone()[0] is None)

    print("\nStärke darf leer sein")
    # In der alten Datenbank war strength NOT NULL DEFAULT 0. SQLite kann das
    # nicht nachträglich lockern; die Tabelle muss neu aufgebaut werden.
    info = {r[1]: r for r in conn.execute("PRAGMA table_info(brews)")}
    check("strength ist jetzt nullbar", info["strength"][3] == 0)
    check("neue Spalten sind da",
          all(c in info for c in ("acidity", "sweetness", "flavorNotes")))
    check("Brews überstehen den Umbau",
          conn.execute("SELECT COUNT(*) FROM brews").fetchone()[0] == 2)
    check("alter Wert bleibt erhalten",
          conn.execute("SELECT strength FROM brews WHERE uuid='w1'").fetchone()[0] == 0)
    idx = {r[1] for r in conn.execute("PRAGMA index_list(brews)")}
    check("Indizes neu angelegt",
          {"idx_brews_owner", "idx_brews_updated"} <= idx, f"({sorted(idx)})")
    check("zweiter Lauf baut nicht erneut um", db._relax_not_null(conn) == [])
    conn.execute("INSERT INTO brews (uuid,dateEpochMillis,updatedAtEpochMillis) VALUES ('w3',1,1)")
    check("neuer Brew ohne Stärke bleibt leer",
          conn.execute("SELECT strength FROM brews WHERE uuid='w3'").fetchone()[0] is None)
    conn.execute("DELETE FROM brews WHERE uuid='w3'")

    print("\nMahlgrade in einheitlicher Schreibweise")
    grind = lambda t, u: conn.execute(
        f"SELECT grindSetting, updatedAtEpochMillis FROM {t} WHERE uuid=?", (u,)).fetchone()
    check("Brew: 8,5 wird 8.5", grind("brews", "w1")[0] == "8.5", f"({grind('brews','w1')[0]!r})")
    check("Rezept: 7,5 wird 7.5", grind("recipes", "r1")[0] == "7.5")
    check("Wort bleibt stehen", grind("brews", "w2")[0] == "Fein")
    # Ohne neuen Zeitstempel holten synchronisierende Geräte die Korrektur nie ab
    check("Zeitstempel nachgezogen", grind("brews", "w1")[1] > 1)
    check("Unveränderte Zeile behält ihn", grind("brews", "w2")[1] == 1)

    print("\nDaten sind unversehrt")
    check("Bohne noch da",
          conn.execute("SELECT name FROM beans WHERE uuid='b1'").fetchone()[0]
          == "Bestandsbohne")
    check("Brew noch da",
          conn.execute("SELECT notes FROM brews WHERE uuid='w1'").fetchone()[0]
          == "Alter Brew")
    check("noch ohne Eigentümer",
          conn.execute("SELECT ownerId FROM beans WHERE uuid='b1'").fetchone()[0] is None)

    print("\nIndex auf ownerId wurde angelegt")
    idx = {r[1] for r in conn.execute("PRAGMA index_list(beans)")}
    check("idx_beans_owner vorhanden", "idx_beans_owner" in idx, f"({sorted(idx)})")

    print("\nDas erste Konto übernimmt den Bestand")
    user = auth.create_user("betreiber", "ein-gutes-passwort")
    claimed = db.claim_orphaned_rows(conn, user["id"])
    check("sechs Zeilen übernommen", claimed == 6, f"({claimed})")
    check("Bohne gehört jetzt dem Konto",
          conn.execute("SELECT ownerId FROM beans WHERE uuid='b1'").fetchone()[0]
          == user["id"])
    check("Rezeptschritt ebenfalls",
          conn.execute("SELECT ownerId FROM recipe_steps WHERE uuid='s1'").fetchone()[0]
          == user["id"])

    print("\nZweiter Start ändert nichts mehr")
    vorher = conn.execute("SELECT updatedAtEpochMillis FROM brews WHERE uuid='w1'").fetchone()[0]
    db.init_db()
    check("Mahlgrad wird nicht erneut angefasst",
          conn.execute("SELECT updatedAtEpochMillis FROM brews WHERE uuid='w1'").fetchone()[0] == vorher)
    check("weiterhin genau eine Bohne",
          conn.execute("SELECT COUNT(*) FROM beans").fetchone()[0] == 1)
    zweiter = auth.create_user("zweiter", "ein-gutes-passwort")
    check("nichts mehr zu übernehmen",
          db.claim_orphaned_rows(conn, zweiter["id"]) == 0)

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
