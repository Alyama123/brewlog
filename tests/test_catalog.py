"""Rezept-Katalog, Zeile "neu" auf der Bohne des Tages und Ideen-Postfach.

    python3 tests/test_catalog.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "catalog.db")

from brewlog import auth, db, home, mcp, oauth  # noqa: E402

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
        row.setdefault("createdAtEpochMillis", now + n)
        row.update(ownerId=uid, updatedAtEpochMillis=now)
        with db.transaction() as tx:
            db.upsert(tx, table, row)
        return row["uuid"]

    # Normalisierung
    rid = add("recipes", name="X", status="idea", fitsProcess="natural; Washed, kakao",
              fitsRoast=["light", "MEDIUM"], needsProfiling="1")
    r = dict(conn.execute("SELECT * FROM recipes WHERE uuid = ?", (rid,)).fetchone())
    check("Status normalisiert", r["status"] == "IDEA", r["status"])
    check("Aufbereitung normalisiert", r["fitsProcess"] == "WASHED,NATURAL", r["fitsProcess"])
    check("Röstgrad normalisiert", r["fitsRoast"] == "LIGHT,MEDIUM", r["fitsRoast"])
    conn.execute("UPDATE recipes SET isDeleted = 1 WHERE uuid = ?", (rid,))

    mara = add("devices", name="Mara", category="ESPRESSO", tempOptions="92,94,96",
               pressureProfiling=1)
    plain = add("devices", name="Einfach", category="ESPRESSO", tempOptions="93")
    natural = add("beans", name="Guji", process="NATURAL", roastLevel="MEDIUM_LIGHT",
                  roastDateEpochDay=today - 12)
    lever = add("recipes", name="Lever", deviceUuid=mara, waterTempCelsius=94,
                needsProfiling=1, targetYieldGrams=40)
    add("brews", beanUuid=natural, deviceUuid=mara, recipeUuid=lever, rating=5,
        doseGrams=18, yieldGrams=40, dateEpochMillis=now)

    turbo = add("recipes", name="Turbo 85 °C", deviceUuid=mara, waterTempCelsius=85,
                targetYieldGrams=54, status="IDEA")
    washed_only = add("recipes", name="Nur gewaschen", deviceUuid=mara, waterTempCelsius=92,
                      targetYieldGrams=45, status="IDEA", fitsProcess="WASHED")
    profiled = add("recipes", name="Blooming auf Einfach", deviceUuid=plain, waterTempCelsius=93,
                   targetYieldGrams=45, status="IDEA", needsProfiling=1)
    check("nichts Passendes: keine Idee", home.new_idea(conn, uid, {"uuid": natural,
          "process": "NATURAL", "roastLevel": "MEDIUM_LIGHT"}) is None)

    fruity = add("recipes", name="Allongé für Naturals", deviceUuid=mara, waterTempCelsius=96,
                 targetYieldGrams=60, status="IDEA", fitsProcess="NATURAL,ANAEROBIC",
                 source="https://example.org/allonge")
    cortado = add("recipes", name="Cortado", deviceUuid=mara, waterTempCelsius=94,
                  targetYieldGrams=36, status="IDEA", drink="CORTADO")

    bean = {"uuid": natural, "process": "NATURAL", "roastLevel": "MEDIUM_LIGHT"}
    idea = home.new_idea(conn, uid, bean)
    check("neu: genau passende Idee zuerst", idea and idea["uuid"] == fruity, str(idea and idea["name"]))
    check("neu: Quelle dabei", idea["source"] == "https://example.org/allonge")
    idea = home.new_idea(conn, uid, bean, "milk")
    check("neu mit Milch: Cortado", idea and idea["uuid"] == cortado, str(idea and idea["name"]))
    idea = home.new_idea(conn, uid, bean, "straight")
    check("neu pur: kein Cortado", idea and idea["uuid"] == fruity)

    # Ausprobiert mit dieser Bohne: nicht mehr neu
    add("brews", beanUuid=natural, deviceUuid=mara, recipeUuid=fruity, rating=3,
        doseGrams=18, yieldGrams=60, dateEpochMillis=now)
    idea = home.new_idea(conn, uid, bean, "straight")
    check("schon gebrüht: nicht mehr neu", idea is None, str(idea and idea["name"]))
    conn.execute("UPDATE recipes SET status = 'DISCARDED' WHERE uuid = ?", (cortado,))
    check("verworfen: nicht mehr vorgeschlagen", home.new_idea(conn, uid, bean, "milk") is None)

    usage = home.recipe_usage(conn, uid)
    check("Katalog: bewährt", home.catalog_state({"status": ""}, *usage[lever]) == "proven")
    check("Katalog: probiert", home.catalog_state({"status": "IDEA"}, *usage[fruity]) == "tried")
    check("Katalog: Idee", home.catalog_state({"status": "IDEA"}, 0, None) == "idea")
    check("Katalog: verworfen", home.catalog_state({"status": "DISCARDED"}, 2, 5) == "discarded")

    r = home.bean_of_the_day(conn, uid, "straight")
    check("Startseite liefert newIdea-Feld", "newIdea" in r)

    # Ideen-Postfach über MCP
    ideas_only = mcp.Caller(user_id=uid, can_write=False, can_suggest=True, name="Claude")
    read_only = mcp.Caller(user_id=uid, can_write=False)
    names = lambda c: {t.name for t in mcp._visible_tools(c)}  # noqa: E731
    check("nur Ideen: suggest_recipe sichtbar", "suggest_recipe" in names(ideas_only))
    check("nur Ideen: keine Schreibwerkzeuge", not {"add_recipe", "log_brew", "update_recipe"} & names(ideas_only))
    check("nur lesen: kein Postfach", "suggest_recipe" not in names(read_only))

    def call(caller, name, args):
        res = mcp._call_tool(db.get_connection, caller, {"name": name, "arguments": args})
        return res.get("isError", False), res["content"][0]["text"]

    err, text = call(ideas_only, "suggest_recipe", {"name": "Ohne Grund"})
    check("Postfach verlangt Quelle oder Begründung", err and "source" in text, text)
    err, text = call(ideas_only, "suggest_recipe", {
        "name": "Turbo-Allongé", "device_id": mara, "dose_g": 16, "target_yield_g": 64,
        "water_temp_c": 92, "fits_process": ["natural"], "source": "https://example.org/t",
        "steps": [{"instruction": "9 bar, 20 s"}]})
    check("Idee eingeworfen", not err, text)
    row = conn.execute("SELECT status, suggestedBy FROM recipes WHERE name = 'Turbo-Allongé'").fetchone()
    check("Status IDEA und Absender gesetzt", row and row[0] == "IDEA" and row[1] == "Claude", str(row and tuple(row)))
    err, text = call(ideas_only, "add_recipe", {"name": "Sollte nicht gehen"})
    check("nur Ideen: add_recipe abgelehnt", err, text)
    err, text = call(read_only, "suggest_recipe", {"name": "Nein", "notes": "x"})
    check("nur lesen: Postfach abgelehnt", err, text)

    listed = mcp.tool_list_recipes(conn, read_only, {})["recipes"]
    by_name = {r["name"]: r for r in listed}
    check("list_recipes: Katalog-Status", by_name["Lever"]["catalog_status"] == "proven"
          and by_name["Turbo-Allongé"]["catalog_status"] == "idea", str({k: v.get("catalog_status") for k, v in by_name.items()}))
    check("list_recipes: Passung und Absender", by_name["Turbo-Allongé"]["fits_process"] == ["natural"]
          and by_name["Turbo-Allongé"]["suggested_by"] == "Claude")

    # Gerätetoken mit Umfang "ideas"
    token, meta = auth.create_device_token(uid, "KI-Ideen", conn, scope="ideas")
    p = auth.device_principal(token, conn=conn)
    check("Token ideas: liest nur über REST", p.read_only and p.can_suggest)
    token, _ = auth.create_device_token(uid, "Leser", conn, scope="read")
    p = auth.device_principal(token, conn=conn)
    check("Token read: kein Postfach", p.read_only and not p.can_suggest)
    check("OAuth: ideas-Umfang", oauth.normalize_scope("brewlog:read brewlog:ideas") == "brewlog:read brewlog:ideas")
    check("OAuth: ohne Angabe Lesen und Schreiben", oauth.normalize_scope("") == "brewlog:read brewlog:write")

    print()
    if failures:
        print(f"{len(failures)} fehlgeschlagen: {', '.join(failures)}")
        sys.exit(1)
    print("Alle Katalog-Tests bestanden.")


if __name__ == "__main__":
    main()
