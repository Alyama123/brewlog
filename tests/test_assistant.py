"""Dial-In-Assistent: Schalter, Tipp ablegen, Verlauf für die KI.

    python3 tests/test_assistant.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "assistant.db")

from brewlog import auth, brews, db, mcp  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


def tool_error(fn) -> str:
    try:
        fn()
    except mcp.ToolError as e:
        return str(e)
    return ""


def main() -> None:
    db.init_db()
    auth.init_auth()
    conn = db.get_connection()
    uid = auth.create_user("anna", "anna-passwort-123", conn)["id"]
    caller = mcp.Caller(user_id=uid, can_write=True)
    now = db.now_millis()

    def add(table, **row):
        row.setdefault("uuid", f"{table}-{len(row)}-{now}")
        row.update(ownerId=uid, createdAtEpochMillis=now, updatedAtEpochMillis=now)
        with db.transaction() as tx:
            db.upsert(tx, table, row)
        return row["uuid"]

    dev = add("devices", uuid="dev", name="Siebträger", category="ESPRESSO", defaultRatio=2,
              tempOptions="92,94,96", pressureProfiling=1)
    add("devices", uuid="mill", name="Mühle", category="GRINDER", details="8,5 pro Umdrehung")
    bean = add("beans", uuid="bean", name="Guji", process="NATURAL", roastLevel="MEDIUM")
    for i, (grind, t) in enumerate((("8.5", 22), ("8.2", 27)), start=1):
        with db.transaction() as tx:
            brews.create(tx, {"beanUuid": bean, "deviceUuid": dev, "doseGrams": 18, "yieldGrams": 40,
                              "brewTimeSeconds": t, "grindSetting": grind, "rating": 3,
                              "isDialIn": 1, "dialInRound": i,
                              "dateEpochMillis": now + i * 1000}, uid)

    args = {"bean_id": bean, "device_id": dev, "advice": "Eine Stufe feiner, 94 °C lassen."}
    err = tool_error(lambda: mcp.tool_save_dialin_advice(conn, caller, args))
    check("Schalter aus: Tipp abgelehnt", "ausgeschaltet" in err, err)

    auth.set_dialin_assistant(uid, True, conn)
    check("Schalter an", auth.dialin_assistant(uid, conn))
    res = mcp.tool_save_dialin_advice(conn, caller, args)
    check("Tipp gespeichert", res.get("saved") is True)

    s = mcp.tool_get_dialin_suggestion(conn, caller, {"bean_id": bean, "device_id": dev})
    check("Verlauf: beide Runden, neueste zuerst",
          [r["grind"] for r in s["session_rounds_newest_first"]] == ["8.2", "8.5"], str(s.get("session_rounds_newest_first")))
    check("Gear im Dial-In", s["device"].get("water_temp_options_c") == [92.0, 94.0, 96.0]
          and s["grinders"][0]["details"] == "8,5 pro Umdrehung")
    check("Tipp und Schalter im Dial-In", s["assistant_advice"] == args["advice"] and s["assistant_enabled"] is True)

    too_long = dict(args, advice="x" * (mcp.ADVICE_MAX + 1))
    check("Zu lang abgelehnt", "zu lang" in tool_error(lambda: mcp.tool_save_dialin_advice(conn, caller, too_long)))

    conn.execute("UPDATE brews SET dialInDone = 1 WHERE beanUuid = ?", (bean,))
    err = tool_error(lambda: mcp.tool_save_dialin_advice(conn, caller, args))
    check("Abgeschlossene Sitzung: abgelehnt", "Keine laufende" in err, err)

    reader = mcp.Caller(user_id=uid, can_write=False)
    check("Nur-Lese-Token sieht das Werkzeug nicht",
          "save_dialin_advice" not in [t.name for t in mcp._visible_tools(reader)])

    print()
    if failures:
        print(f"{len(failures)} fehlgeschlagen: {', '.join(failures)}")
        sys.exit(1)
    print("Alle Assistenten-Tests bestanden.")


if __name__ == "__main__":
    main()
