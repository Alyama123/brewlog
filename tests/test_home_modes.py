"""Bohne des Tages mit Lust-Schalter und bewährtem Brew.

    python3 tests/test_home_modes.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "home.db")

from brewlog import auth, db, home  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


def main() -> None:
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    uid = auth.create_user("anna", "anna-passwort-123", conn)["id"]
    now = db.now_millis()
    today = int(time.time() // 86400)
    n = 0

    def add(table, **row):
        nonlocal n
        n += 1
        row.setdefault("uuid", f"{table}-{n}")
        row.update(ownerId=uid, createdAtEpochMillis=now, updatedAtEpochMillis=now)
        with db.transaction() as tx:
            db.upsert(tx, table, row)
        return row["uuid"]

    machine = add("devices", name="Siebträger", category="ESPRESSO", defaultRatio=2)
    lever = add("recipes", name="Lever", deviceUuid=machine, doseGrams=18, targetYieldGrams=40)
    # Hell und frisch, pur bewährt
    light = add("beans", name="Hell", roastLevel="LIGHT", roastDateEpochDay=today - 10)
    # Mitteldunkel, etwas älter, mit Milch bewährt, lange nicht gebrüht
    dark = add("beans", name="Dunkel", roastLevel="MEDIUM_DARK", roastDateEpochDay=today - 30)
    # Abgestanden: soll nie vorne stehen, solange es anderes gibt
    add("beans", name="Alt", roastLevel="MEDIUM", roastDateEpochDay=today - 90)

    def brew(bean, rating, days_ago, **kw):
        add("brews", beanUuid=bean, deviceUuid=machine, rating=rating, doseGrams=18, yieldGrams=40,
            dateEpochMillis=now - days_ago * 86_400_000, **kw)

    brew(light, 5, 1, recipeUuid=lever, grindSetting="8.2")
    brew(light, 3, 2, drink="LATTE", milkGrams=200)
    brew(dark, 4, 9, drink="CORTADO", milkGrams=40)
    brew(dark, 5, 10)

    r = home.bean_of_the_day(conn, uid)
    check("ohne Lust: frischeste Bohne", r["bean"]["name"] == "Hell", r["bean"]["name"])
    check("ohne Lust: bester Brew überhaupt", r["proven"]["rating"] == 5 and r["proven"]["recipeName"] == "Lever")

    r = home.bean_of_the_day(conn, uid, "milk")
    check("Milch: die mit Milch bewährte Bohne", r["bean"]["name"] == "Dunkel", r["bean"]["name"])
    check("Milch: Cortado als bewährt", r["proven"]["drink"] == "CORTADO" and r["proven"]["milkGrams"] == 40)

    r = home.bean_of_the_day(conn, uid, "straight")
    check("Pur: helle, pur bewährte Bohne", r["bean"]["name"] == "Hell" and r["proven"]["withMilk"] == 0)

    r = home.bean_of_the_day(conn, uid, "surprise")
    check("Überrasch mich: am längsten nicht dran, aber nicht abgestanden", r["bean"]["name"] == "Dunkel", r["bean"]["name"])

    # Rückgriff: nur ein pur bewährter Brew, aber Lust auf Milch
    conn.execute("UPDATE brews SET isDeleted = 1 WHERE drink = 'CORTADO'")
    r = home.bean_of_the_day(conn, uid, "milk")
    check("Rückgriff markiert", r["provenFallback"] is True and r["proven"] is not None, str(r.get("provenFallback")))

    check("unbekannte Lust = keine", home.bean_of_the_day(conn, uid, "kakao")["mode"] is None)
    check("unter 4 Sternen nichts Bewährtes",
          home.proven_brew(conn, uid, light, milk=True) is None)

    print()
    if failures:
        print(f"{len(failures)} fehlgeschlagen: {', '.join(failures)}")
        sys.exit(1)
    print("Alle Startseiten-Tests bestanden.")


if __name__ == "__main__":
    main()
