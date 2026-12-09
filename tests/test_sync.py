"""Tests der Zusammenführung. Bewusst ohne Testframework lauffähig:

    python3 tests/test_sync.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")

from brewlog import db  # noqa: E402
from brewlog import auth  # noqa: E402
from brewlog.sync import apply_all, apply_incoming, collect_changes  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  OK   {name}")
    else:
        failures.append(name)
        print(f"  FAIL {name} {detail}")


def bean(uuid: str, name: str, updated: int, deleted: int = 0, remaining: float = 250.0):
    return {
        "uuid": uuid,
        "name": name,
        "remainingGrams": remaining,
        "createdAtEpochMillis": 1000,
        "updatedAtEpochMillis": updated,
        "isDeleted": deleted,
    }


def main() -> None:
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    owner = auth.create_user("besitzer", "ein-gutes-passwort")["id"]
    other = auth.create_user("fremder", "ein-gutes-passwort")["id"]

    print("\nNeuanlage vom Client")
    apply_incoming(conn, "beans", bean("b1", "Kolumbien", 1000), owner)
    row = conn.execute("SELECT * FROM beans WHERE uuid='b1'").fetchone()
    check("Datensatz wird angelegt", row is not None)
    check("Name übernommen", row and row["name"] == "Kolumbien")

    print("\nJüngere Änderung gewinnt")
    apply_incoming(conn, "beans", bean("b1", "Kolumbien Neu", 2000), owner)
    row = conn.execute("SELECT * FROM beans WHERE uuid='b1'").fetchone()
    check("Neuerer Stand überschreibt", row["name"] == "Kolumbien Neu")

    print("\nÄltere Änderung wird verworfen")
    written = apply_incoming(conn, "beans", bean("b1", "Veraltet", 1500), owner)
    row = conn.execute("SELECT * FROM beans WHERE uuid='b1'").fetchone()
    check("Kein Schreibvorgang", written is False)
    check("Bestand unverändert", row["name"] == "Kolumbien Neu")

    print("\nGleichstand: Server behält seine Fassung")
    written = apply_incoming(conn, "beans", bean("b1", "Client", 2000), owner)
    check("Kein Schreibvorgang", written is False)
    check(
        "Serverstand bleibt",
        conn.execute("SELECT name FROM beans WHERE uuid='b1'").fetchone()[0] == "Kolumbien Neu",
    )

    print("\nLöschung als Tombstone")
    apply_incoming(conn, "beans", bean("b1", "Kolumbien Neu", 3000, deleted=1), owner)
    row = conn.execute("SELECT * FROM beans WHERE uuid='b1'").fetchone()
    check("Zeile bleibt erhalten", row is not None)
    check("Als gelöscht markiert", row["isDeleted"] == 1)

    print("\nLöschung wird nicht durch alten Stand wiederbelebt")
    apply_incoming(conn, "beans", bean("b1", "Zombie", 2500), owner)
    row = conn.execute("SELECT * FROM beans WHERE uuid='b1'").fetchone()
    check("Bleibt gelöscht", row["isDeleted"] == 1)

    print("\nUnbekannte Felder werden ignoriert")
    payload = bean("b2", "Äthiopien", 1000)
    payload["voelligUnbekannt"] = "xyz"
    apply_incoming(conn, "beans", payload, owner)
    check(
        "Datensatz trotzdem angelegt",
        conn.execute("SELECT COUNT(*) FROM beans WHERE uuid='b2'").fetchone()[0] == 1,
    )

    print("\nDatensatz ohne uuid wird abgelehnt")
    check("Nicht geschrieben", apply_incoming(conn, "beans", {"name": "Namenlos"}, owner) is False)

    print("\nReihenfolge: Rezept vor seinen Schritten")
    applied = apply_all(
        conn,
        {
            "recipeSteps": [
                {
                    "uuid": "s1",
                    "recipeUuid": "r1",
                    "order": 0,
                    "instruction": "Aufgießen",
                    "updatedAtEpochMillis": 1000,
                }
            ],
            "recipes": [
                {
                    "uuid": "r1",
                    "name": "V60",
                    "createdAtEpochMillis": 1000,
                    "updatedAtEpochMillis": 1000,
                }
            ],
        },
        owner,
    )
    check("Beide angewendet", applied == 2, f"(applied={applied})")
    check(
        "Schritt hängt am Rezept",
        conn.execute("SELECT recipeUuid FROM recipe_steps WHERE uuid='s1'").fetchone()[0] == "r1",
    )

    print("\nSchritt ohne Rezeptbezug wird verworfen")
    check(
        "Nicht geschrieben",
        apply_incoming(conn, "recipe_steps", {"uuid": "s9", "updatedAtEpochMillis": 1}, owner) is False,
    )

    print("\nBrew ohne dateEpochMillis bekommt Ersatzwert")
    apply_incoming(conn, "brews", {"uuid": "w1", "updatedAtEpochMillis": 5000}, owner)
    row = conn.execute("SELECT * FROM brews WHERE uuid='w1'").fetchone()
    check("Angelegt", row is not None)
    check("Datum gesetzt", row and row["dateEpochMillis"] == 5000)

    print("\nAbholen: nur Änderungen nach dem Zeitstempel")
    changes = collect_changes(conn, 2999, owner)
    beans_out = {b["uuid"] for b in changes["beans"]}
    check("Neuere enthalten", "b1" in beans_out)
    check("Ältere nicht enthalten", "b2" not in beans_out)

    print("\nAbholen ab 0 liefert alles")
    changes = collect_changes(conn, 0, owner)
    check("Beide Bohnen", len(changes["beans"]) == 2, f"({len(changes['beans'])})")

    print("\nFremde Datensätze sind tabu")
    apply_incoming(conn, "beans", bean("fremd-1", "Gehört dem anderen", 9000), other)
    written = apply_incoming(conn, "beans", bean("fremd-1", "Übernahmeversuch", 99000), owner)
    check("Überschreiben wird abgelehnt", written is False)
    check(
        "Inhalt unverändert",
        conn.execute("SELECT name FROM beans WHERE uuid='fremd-1'").fetchone()[0]
        == "Gehört dem anderen",
    )
    mine = {b["uuid"] for b in collect_changes(conn, 0, owner)["beans"]}
    check("fremde Zeile nicht im Abgleich", "fremd-1" not in mine)
    theirs = {b["uuid"] for b in collect_changes(conn, 0, other)["beans"]}
    check("beim Eigentümer schon", "fremd-1" in theirs)
    check("und nur seine", theirs == {"fremd-1"})

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
