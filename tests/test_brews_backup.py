"""Vorratsverrechnung und Backup-Rundlauf.

    python3 tests/test_brews_backup.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "t.db")

from brewlog import auth, backup, brews, db  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


def stock(conn, uuid: str) -> float:
    return conn.execute("SELECT remainingGrams FROM beans WHERE uuid=?", (uuid,)).fetchone()[0]


def main() -> None:
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    owner = auth.create_user("besitzer", "ein-gutes-passwort")["id"]
    fremd = auth.create_user("fremder", "ein-gutes-passwort")["id"]

    db.upsert(conn, "devices", {
        "uuid": "dev1", "ownerId": owner, "name": "Siebträger", "category": "ESPRESSO",
        "isCustom": 0, "defaultRatio": 2.0,
        "createdAtEpochMillis": 1, "updatedAtEpochMillis": 1, "isDeleted": 0,
    })
    db.upsert(conn, "beans", {
        "uuid": "bean1", "ownerId": owner, "name": "Testbohne", "weightGrams": 250, "remainingGrams": 250,
        "purchaseDateEpochDay": 0,
        "createdAtEpochMillis": 1, "updatedAtEpochMillis": 1, "isDeleted": 0,
    })
    db.upsert(conn, "beans", {
        "uuid": "bean2", "ownerId": owner, "name": "Zweite", "weightGrams": 500, "remainingGrams": 500,
        "purchaseDateEpochDay": 0,
        "createdAtEpochMillis": 1, "updatedAtEpochMillis": 1, "isDeleted": 0,
    })

    print("\nVorrat beim Loggen")
    brew = brews.create(conn, {"beanUuid": "bean1", "deviceUuid": "dev1", "doseGrams": 18.0,
                               "yieldGrams": 36.0, "brewTimeSeconds": 28}, owner)
    check("18g abgezogen", stock(conn, "bean1") == 232.0, f"({stock(conn,'bean1')})")

    print("\nÄndern führt nur die Differenz nach")
    brews.update(conn, brew["uuid"], {"doseGrams": 20.0}, owner)
    check("2g zusätzlich abgezogen", stock(conn, "bean1") == 230.0, f"({stock(conn,'bean1')})")

    brews.update(conn, brew["uuid"], {"doseGrams": 15.0}, owner)
    check("5g zurückgebucht", stock(conn, "bean1") == 235.0, f"({stock(conn,'bean1')})")

    print("\nBohnenwechsel bucht bei beiden um")
    brews.update(conn, brew["uuid"], {"beanUuid": "bean2"}, owner)
    check("alte Bohne erhält zurück", stock(conn, "bean1") == 250.0, f"({stock(conn,'bean1')})")
    check("neue Bohne wird belastet", stock(conn, "bean2") == 485.0, f"({stock(conn,'bean2')})")

    print("\nLöschen bucht zurück")
    brews.delete(conn, brew["uuid"], owner)
    check("Vorrat wiederhergestellt", stock(conn, "bean2") == 500.0, f"({stock(conn,'bean2')})")
    check(
        "Brew bleibt als Tombstone",
        conn.execute("SELECT isDeleted FROM brews WHERE uuid=?", (brew["uuid"],)).fetchone()[0] == 1,
    )

    print("\nVorrat wird nicht negativ")
    brews.create(conn, {"beanUuid": "bean1", "doseGrams": 9999.0}, owner)
    check("bei 0 gedeckelt", stock(conn, "bean1") == 0.0, f"({stock(conn,'bean1')})")

    print("\nBackup-Rundlauf")
    brews.create(conn, {"beanUuid": "bean2", "deviceUuid": "dev1", "doseGrams": 18.0,
                        "yieldGrams": 36.0, "notes": "Umlaute: Röstgrad äöü"}, owner)
    # Ein Brew mit Beschreibung und ohne Stärke - beides muss den Rundlauf
    # überstehen. Fehlte es in den festen Feldlisten des Backups, ginge es
    # still verloren; und "ohne Stärke" darf beim Einspielen nicht "passt" werden.
    beschrieben = brews.create(conn, {
        "beanUuid": "bean2", "deviceUuid": "dev1", "doseGrams": 18.0, "yieldGrams": 40.0,
        "strength": None, "acidity": 4, "sweetness": 3, "flavorNotes": "CITRUS,BERRY",
    }, owner)
    db.upsert(conn, "recipes", {
        "uuid": "rec1", "ownerId": owner, "name": "Espresso", "deviceUuid": "dev1",
        "doseGrams": 18, "targetYieldGrams": 36, "waterTempCelsius": 93,
        "grindSetting": "7", "notes": "", "isFavorite": 1,
        "createdAtEpochMillis": 1, "updatedAtEpochMillis": 1, "isDeleted": 0,
    })
    db.upsert(conn, "recipe_steps", {
        "uuid": "st1", "ownerId": owner, "recipeUuid": "rec1", "order": 0, "timeOffsetSeconds": 0,
        "instruction": "Tampen", "waterAmountGrams": None,
        "updatedAtEpochMillis": 1, "isDeleted": 0,
    })

    exported = backup.export_all(conn, owner)
    check("Version gesetzt", exported["version"] == 1)
    check("Bohnen enthalten", len(exported["beans"]) == 2, f"({len(exported['beans'])})")
    check("Rezept mit Schritt", len(exported["recipes"][0]["steps"]) == 1)
    check(
        "Rezept verweist über App-ID",
        exported["recipes"][0]["deviceId"] == exported["devices"][0]["id"],
    )

    counts = backup.import_all(conn, exported, owner)
    check("Import meldet Bohnen", counts["beans"] == 2)
    check(
        "Bestand nach Import gleich",
        conn.execute("SELECT COUNT(*) FROM beans").fetchone()[0] == 2,
    )
    nach = conn.execute(
        "SELECT strength, acidity, sweetness, flavorNotes FROM brews WHERE uuid = ?",
        (beschrieben["uuid"],)).fetchone()
    check("Säure übersteht den Rundlauf", nach[1] == 4, f"({nach[1]})")
    check("Süße übersteht den Rundlauf", nach[2] == 3, f"({nach[2]})")
    check("Aromen überstehen ihn, sortiert", nach[3] == "BERRY,CITRUS", f"({nach[3]!r})")
    check("fehlende Stärke bleibt leer", nach[0] is None, f"({nach[0]!r})")
    check(
        "Notiz mit Umlauten erhalten",
        conn.execute(
            "SELECT COUNT(*) FROM brews WHERE notes LIKE '%Röstgrad äöü%'"
        ).fetchone()[0] == 1,
    )
    check(
        "Rezeptschritt hängt am Rezept",
        conn.execute(
            "SELECT recipeUuid FROM recipe_steps WHERE uuid='st1'"
        ).fetchone()[0] == "rec1",
    )

    print("\nImport einer App-Sicherung ohne uuid")
    legacy = {
        "version": 1,
        "devices": [{"id": 1, "name": "V60", "category": "POUR_OVER"}],
        "beans": [{"id": 1, "name": "Alt", "weightGrams": 250, "remainingGrams": 100}],
        "recipes": [{"id": 1, "name": "Rezept", "deviceId": 1, "steps": [
            {"order": 0, "timeOffsetSeconds": 0, "instruction": "Aufgießen"}
        ]}],
        "brews": [{"id": 1, "beanId": 1, "deviceId": 1, "doseGrams": 15, "yieldGrams": 250}],
    }
    backup.import_all(conn, legacy, owner)
    row = conn.execute("SELECT beanUuid, deviceUuid FROM brews").fetchone()
    bean_uuid = conn.execute("SELECT uuid FROM beans").fetchone()[0]
    check("Brew ist der Bohne zugeordnet", row[0] == bean_uuid)
    check("Brew ist dem Gerät zugeordnet", row[1] is not None)
    check(
        "Rezept ist dem Gerät zugeordnet",
        conn.execute("SELECT deviceUuid FROM recipes").fetchone()[0] is not None,
    )

    print("\nTrennung zwischen Benutzern")
    fremd_brew = brews.create(conn, {"doseGrams": 20.0, "notes": "fremd"}, fremd)
    check("fremder Brew ist nicht im eigenen Export",
          all(b["uuid"] != fremd_brew["uuid"] for b in backup.export_all(conn, owner)["brews"]))
    check("beim Eigentümer schon",
          any(b["uuid"] == fremd_brew["uuid"] for b in backup.export_all(conn, fremd)["brews"]))
    check("fremden Brew ändern geht nicht",
          brews.update(conn, fremd_brew["uuid"], {"doseGrams": 99.0}, owner) is None)
    check("fremden Brew löschen geht nicht",
          brews.delete(conn, fremd_brew["uuid"], owner) is False)

    vorher = len(backup.export_all(conn, fremd)["brews"])
    backup.import_all(conn, {"version": 1, "beans": [], "devices": [],
                             "recipes": [], "brews": []}, owner)
    check("eigener Import löscht keine fremden Daten",
          len(backup.export_all(conn, fremd)["brews"]) == vorher,
          f"({len(backup.export_all(conn, fremd)['brews'])} statt {vorher})")

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
