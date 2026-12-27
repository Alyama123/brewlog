"""Gongfu-Sitzungen: Aufgüsse, Startwerte, Backup und Connector.

    python3 tests/test_tea.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "tea.db")

from brewlog import auth, backup, db, mcp, tea  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


def main() -> None:
    # --- Normalisierung
    raw = [{"s": "15"}, {"s": 0}, {"s": 12.6, "tempC": 300, "note": "  blumig  ", "thumb": 1},
           "kaputt", {"note": "ohne Zeit"}, {"s": 20, "thumb": 7, "tempC": 95}]
    norm = json.loads(tea.normalize_infusions(raw))
    check("Unbrauchbares fällt weg", [i["s"] for i in norm] == [15, 13, 20], str(norm))
    check("Temperatur außerhalb fällt weg", "tempC" not in norm[1] and norm[2]["tempC"] == 95)
    check("Notiz getrimmt, Daumen nur ±1", norm[1]["note"] == "blumig" and norm[1]["thumb"] == 1
          and "thumb" not in norm[2])
    check("JSON-Text geht auch", tea.normalize_infusions('[{"s": 9}]') == '[{"s":9}]')
    check("Müll ergibt leer", tea.normalize_infusions("{nicht json") == "" and tea.normalize_infusions([]) == "")
    check("höchstens 30", len(json.loads(tea.normalize_infusions([{"s": 5}] * 50))) == tea.INFUSIONS_MAX)
    check("Spülen begrenzt", tea.normalize_rinses(9) == 5 and tea.normalize_rinses("x") == 0)
    check("Volumen", tea.normalize_volume("110") == 110 and tea.normalize_volume(5) is None)

    # --- Zielzeiten
    p = tea.PRESETS["OOLONG"]
    check("erster Aufguss = Startwert", tea.next_target([], "OOLONG") == p["firstS"])
    check("danach + Zuschlag", tea.next_target([{"s": 20}], "OOLONG") == 20 + p["stepS"])
    check("ab dem vierten anderthalbfach",
          tea.next_target([{"s": 10}] * 3, "OOLONG") == 10 + round(p["stepS"] * 1.5))
    check("letztes Mal geht vor", tea.next_target([{"s": 10}], "OOLONG", [{"s": 10}, {"s": 7}]) == 7)
    check("unbekannte Sorte: allgemeiner Tee", tea.next_target([], "KAKAO") == tea.PRESETS["TEA"]["firstS"])

    # --- Speichern über die DB
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    uid = auth.create_user("bruno", "bruno-passwort-123", conn)["id"]
    now = db.now_millis()

    def add(table, **row):
        row.setdefault("createdAtEpochMillis", now)
        row.update(ownerId=uid, updatedAtEpochMillis=now)
        with db.transaction() as tx:
            db.upsert(tx, table, row)
        return row["uuid"]

    gaiwan = add("devices", uuid="gaiwan", name="Gaiwan", category="GAIWAN", kind="TEA", volumeMl="110")
    tgy = add("beans", uuid="tgy", name="Tie Guan Yin", kind="TEA", teaType="OOLONG",
              weightGrams=50, remainingGrams=50)
    add("brews", uuid="s1", beanUuid=tgy, deviceUuid=gaiwan, doseGrams=7, yieldGrams=110,
        brewTimeSeconds=20, waterTempCelsius=95, dateEpochMillis=now, rinses=1,
        infusions=[{"s": 20}, {"s": 10, "note": "Orchidee"}, {"s": 15, "thumb": 1}])
    row = conn.execute("SELECT infusions, rinses FROM brews WHERE uuid = 's1'").fetchone()
    check("Aufgüsse gespeichert", json.loads(row[0])[1]["note"] == "Orchidee" and row[1] == 1)
    vol = conn.execute("SELECT volumeMl FROM devices WHERE uuid = 'gaiwan'").fetchone()[0]
    check("Gefäßvolumen gespeichert", vol == 110)

    # --- Backup behält Tee, Sorte, Gear und Aufgüsse
    data = backup.export_all(conn, uid)
    bean = next(b for b in data["beans"] if b["uuid"] == tgy)
    dev = next(d for d in data["devices"] if d["uuid"] == gaiwan)
    brew = next(b for b in data["brews"] if b["uuid"] == "s1")
    check("Export: Tee und Sorte", bean["kind"] == "TEA" and bean["teaType"] == "OOLONG")
    check("Export: Gefäß", dev["kind"] == "TEA" and dev["volumeMl"] == 110)
    check("Export: Aufgüsse", len(json.loads(brew["infusions"])) == 3 and brew["rinses"] == 1)
    uid2 = auth.create_user("kopie", "kopie-passwort-123", conn)["id"]
    backup.import_all(conn, data, uid2)
    conn.commit()
    b2 = conn.execute("SELECT kind, teaType FROM beans WHERE ownerId = ? AND name = 'Tie Guan Yin'",
                      (uid2,)).fetchone()
    s2 = conn.execute("SELECT infusions, rinses FROM brews WHERE ownerId = ?", (uid2,)).fetchone()
    check("Import: bleibt Tee", b2 and b2[0] == "TEA" and b2[1] == "OOLONG", str(b2 and tuple(b2)))
    check("Import: Aufgüsse da", s2 and len(json.loads(s2[0])) == 3 and s2[1] == 1)

    # --- Connector
    caller = mcp.Caller(user_id=uid, can_write=True)
    got = mcp.tool_get_brew(conn, caller, {"brew_id": "s1"})
    got = got.get("brew", got)
    check("MCP liest Aufgüsse", [i["seconds"] for i in got.get("infusions", [])] == [20, 10, 15]
          and got["infusions"][2].get("verdict") == "good" and got.get("rinses") == 1, str(got.get("infusions")))
    overview = mcp.tool_get_overview(conn, caller, {}) if hasattr(mcp, "tool_get_overview") else {}
    devs = [d for d in overview.get("devices", []) if d["id"] == gaiwan]
    check("MCP: Gefäß mit Volumen, ohne Kaffee-Ratio",
          devs and devs[0].get("volume_ml") == 110 and "default_ratio" not in devs[0], str(devs))
    res = mcp._call_tool(db.get_connection, caller, {"name": "log_brew", "arguments": {
        "bean_id": tgy, "device_id": gaiwan, "dose_g": 7, "yield_g": 110, "water_temp_c": 95,
        "rinses": 1, "infusions": [{"seconds": 25}, {"seconds": 12, "verdict": "bad", "note": "bitter"}]}})
    check("MCP schreibt Sitzung", not res.get("isError"), res["content"][0]["text"][:200])
    row = conn.execute("SELECT infusions, brewTimeSeconds FROM brews WHERE ownerId = ? "
                       "AND uuid != 's1' ORDER BY updatedAtEpochMillis DESC LIMIT 1", (uid,)).fetchone()
    steps = json.loads(row[0]) if row and row[0] else []
    check("erster Aufguss wird time_s", row and row[1] == 25 and steps[1].get("thumb") == -1, str(row and tuple(row)))

    print()
    if failures:
        print(f"{len(failures)} fehlgeschlagen: {', '.join(failures)}")
        sys.exit(1)
    print("Alle Tee-Tests bestanden.")


if __name__ == "__main__":
    main()
