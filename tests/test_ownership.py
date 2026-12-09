"""Fremde Datensätze: Schutz beim Schreiben, Import, Notfall-Konsole.

    python3 tests/test_ownership.py
"""

from __future__ import annotations

import contextlib
import io
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "owner.db")

from brewlog import admin, auth, backup, brews, db  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


def raises_ownership(fn) -> bool:
    try:
        fn()
        return False
    except db.OwnershipError:
        return True


def main() -> None:
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    anna = auth.create_user("anna", "anna-passwort-123", conn)["id"]
    ben = auth.create_user("ben", "ben-passwort-123", conn)["id"]
    now = db.now_millis()

    def bean(uuid, owner, name):
        db.upsert(conn, "beans", {"uuid": uuid, "ownerId": owner, "name": name,
                                  "createdAtEpochMillis": now, "updatedAtEpochMillis": now})

    print("\nSchreiben auf fremde uuid")
    bean("b-anna", anna, "Annas Bohne")
    check("fremde uuid wird abgewiesen", raises_ownership(lambda: bean("b-anna", ben, "geklaut")))
    row = conn.execute("SELECT ownerId, name FROM beans WHERE uuid = 'b-anna'").fetchone()
    check("Annas Bohne bleibt unverändert", row["ownerId"] == anna and row["name"] == "Annas Bohne")
    bean("b-anna", anna, "Annas Bohne, umbenannt")
    check("eigene uuid überschreiben geht weiter",
          conn.execute("SELECT name FROM beans WHERE uuid = 'b-anna'").fetchone()[0].endswith("umbenannt"))
    check("Brew mit fremder uuid wird abgewiesen", raises_ownership(lambda: (
        brews.create(conn, {"uuid": "b-anna"}, ben),
        db.upsert(conn, "brews", {"uuid": "br-anna", "ownerId": anna, "dateEpochMillis": now,
                                  "updatedAtEpochMillis": now}),
        brews.create(conn, {"uuid": "br-anna", "doseGrams": 18}, ben))))
    conn.execute("INSERT INTO beans (uuid, name, createdAtEpochMillis, updatedAtEpochMillis) "
                 "VALUES ('b-alt', 'aus der Zeit vor den Konten', ?, ?)", (now, now))
    bean("b-alt", anna, "übernommen")
    check("Zeilen ohne Eigentümer dürfen übernommen werden",
          conn.execute("SELECT ownerId FROM beans WHERE uuid = 'b-alt'").fetchone()[0] == anna)

    print("\nBackup eines anderen Kontos einspielen")
    db.upsert(conn, "devices", {"uuid": "d-anna", "ownerId": anna, "name": "Siebträger",
                                "category": "ESPRESSO", "createdAtEpochMillis": now,
                                "updatedAtEpochMillis": now})
    db.upsert(conn, "brews", {"uuid": "br-anna2", "ownerId": anna, "beanUuid": "b-anna",
                              "deviceUuid": "d-anna", "dateEpochMillis": now,
                              "updatedAtEpochMillis": now})
    shared = backup.export_all(conn, anna)
    with db.transaction() as tx:
        backup.import_all(tx, shared, ben)
    ben_beans = conn.execute("SELECT uuid, name FROM beans WHERE ownerId = ?", (ben,)).fetchall()
    check("Ben bekommt Kopien mit neuen uuids",
          ben_beans and all(r["uuid"] not in ("b-anna", "b-alt") for r in ben_beans))
    check("Annas Daten bleiben ihre",
          conn.execute("SELECT COUNT(*) FROM beans WHERE ownerId = ?", (anna,)).fetchone()[0] == 2)
    ben_brew = conn.execute("SELECT beanUuid, deviceUuid FROM brews WHERE ownerId = ?", (ben,)).fetchall()
    ben_bean_ids = {r["uuid"] for r in ben_beans}
    ben_devices = {r[0] for r in conn.execute("SELECT uuid FROM devices WHERE ownerId = ?", (ben,))}
    check("Verweise zeigen auf Bens Kopien",
          ben_brew and all(r["beanUuid"] in ben_bean_ids and r["deviceUuid"] in ben_devices
                           for r in ben_brew if r["beanUuid"]))

    print("\nNotfall-Konsole")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = admin.main(["reset-password"])
    text = out.getvalue()
    password = next((line.strip() for line in text.splitlines() if line.count("-") == 3), "")
    check("ohne Namen: der einzige Verwalter", code == 0 and "anna" in text)
    check("Einmal-Passwort gilt",
          auth.verify_password(password, auth.find_user("anna", conn)["passwordHash"]))
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        check("unbekannter Name scheitert", admin.main(["reset-password", "niemand"]) == 1)
        check("Konten auflisten", admin.main(["users"]) == 0)
        check("unbekannter Befehl scheitert", admin.main(["murks"]) == 2)

    print()
    if failures:
        print(f"{len(failures)} Prüfung(en) fehlgeschlagen.")
        sys.exit(1)
    print("Alle Prüfungen bestanden.")


if __name__ == "__main__":
    main()
