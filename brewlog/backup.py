"""Backup im selben JSON-Format wie die App.

Damit lässt sich eine Sicherung aus der App auf dem Server einspielen und
umgekehrt. Die App identifiziert Datensätze über eine lokale `id`; der Server
kennt nur `uuid`. Beim Export werden deshalb fortlaufende Ersatz-IDs vergeben,
beim Import werden sie ignoriert – maßgeblich ist immer die `uuid`.
"""

from __future__ import annotations

import sqlite3
import uuid as uuid_lib
from typing import Any

from . import db
from .db import now_millis, upsert

BACKUP_VERSION = 1


def export_all(conn: sqlite3.Connection, owner_id: int) -> dict[str, Any]:
    def rows(table: str) -> list[dict]:
        return [
            dict(r)
            for r in conn.execute(
                f"SELECT * FROM {table} WHERE isDeleted = 0 AND ownerId = ?",
                (owner_id,),
            )
        ]

    beans = rows("beans")
    devices = rows("devices")
    recipes = rows("recipes")
    brews = rows("brews")

    # Ersatz-IDs, damit das Format dem der App entspricht
    bean_ids = {b["uuid"]: i + 1 for i, b in enumerate(beans)}
    device_ids = {d["uuid"]: i + 1 for i, d in enumerate(devices)}
    recipe_ids = {r["uuid"]: i + 1 for i, r in enumerate(recipes)}

    def bean_json(b: dict) -> dict:
        return {
            "id": bean_ids[b["uuid"]],
            "uuid": b["uuid"],
            "name": b["name"],
            "kind": b.get("kind") or "COFFEE",
            "teaType": b.get("teaType"),
            "roaster": b["roaster"],
            "origin": b["origin"],
            "variety": b["variety"],
            "process": b["process"],
            "roastLevel": b["roastLevel"],
            "roastDateEpochDay": b["roastDateEpochDay"],
            "purchaseDateEpochDay": b["purchaseDateEpochDay"],
            "weightGrams": b["weightGrams"],
            "remainingGrams": b["remainingGrams"],
            "price": b["price"],
            "notes": b["notes"],
            "photoUri": b["photoUri"],
            "isArchived": bool(b["isArchived"]),
            "createdAtEpochMillis": b["createdAtEpochMillis"],
            "updatedAtEpochMillis": b["updatedAtEpochMillis"],
            "isDeleted": bool(b["isDeleted"]),
        }

    def device_json(d: dict) -> dict:
        return {
            "id": device_ids[d["uuid"]],
            "uuid": d["uuid"],
            "name": d["name"],
            "category": d["category"],
            "kind": d.get("kind") or "COFFEE",
            "isCustom": bool(d["isCustom"]),
            "defaultRatio": d["defaultRatio"],
            "model": d.get("model") or "",
            "tempOptions": d.get("tempOptions") or "",
            "pressureProfiling": bool(d.get("pressureProfiling")),
            "details": d.get("details") or "",
            "volumeMl": d.get("volumeMl"),
            "createdAtEpochMillis": d["createdAtEpochMillis"],
            "updatedAtEpochMillis": d["updatedAtEpochMillis"],
            "isDeleted": bool(d["isDeleted"]),
        }

    def recipe_json(r: dict) -> dict:
        steps = [
            dict(s)
            for s in conn.execute(
                "SELECT * FROM recipe_steps WHERE recipeUuid = ? AND isDeleted = 0 "
                "AND ownerId = ? ORDER BY `order` ASC",
                (r["uuid"], owner_id),
            )
        ]
        return {
            "id": recipe_ids[r["uuid"]],
            "uuid": r["uuid"],
            "name": r["name"],
            "deviceId": device_ids.get(r["deviceUuid"]),
            "doseGrams": r["doseGrams"],
            "targetYieldGrams": r["targetYieldGrams"],
            "waterTempCelsius": r["waterTempCelsius"],
            "grindSetting": r["grindSetting"],
            "pressureBar": r.get("pressureBar"),
            "isMilkDrink": bool(r.get("isMilkDrink")),
            "drink": r.get("drink") or "",
            "notes": r["notes"],
            "isFavorite": bool(r["isFavorite"]),
            "status": r.get("status") or "",
            "source": r.get("source") or "",
            "fitsProcess": r.get("fitsProcess") or "",
            "fitsRoast": r.get("fitsRoast") or "",
            "needsProfiling": bool(r.get("needsProfiling")),
            "suggestedBy": r.get("suggestedBy") or "",
            "createdAtEpochMillis": r["createdAtEpochMillis"],
            "updatedAtEpochMillis": r["updatedAtEpochMillis"],
            "isDeleted": bool(r["isDeleted"]),
            "steps": [
                {
                    "uuid": s["uuid"],
                    "order": s["order"],
                    "timeOffsetSeconds": s["timeOffsetSeconds"],
                    "instruction": s["instruction"],
                    "waterAmountGrams": s["waterAmountGrams"],
                }
                for s in steps
            ],
        }

    def brew_json(b: dict, index: int) -> dict:
        return {
            "id": index + 1,
            "uuid": b["uuid"],
            "dateEpochMillis": b["dateEpochMillis"],
            "beanId": bean_ids.get(b["beanUuid"]),
            "deviceId": device_ids.get(b["deviceUuid"]),
            "recipeId": recipe_ids.get(b["recipeUuid"]),
            "doseGrams": b["doseGrams"],
            "yieldGrams": b["yieldGrams"],
            "brewTimeSeconds": b["brewTimeSeconds"],
            "waterTempCelsius": b["waterTempCelsius"],
            "grindSetting": b["grindSetting"],
            "tds": b["tds"],
            "pressureBar": b.get("pressureBar"),
            "timedFrom": b.get("timedFrom"),
            "withMilk": bool(b.get("withMilk")),
            "drink": b.get("drink") or "",
            "milkGrams": b.get("milkGrams"),
            "infusions": b.get("infusions") or "",
            "rinses": b.get("rinses") or 0,
            "rating": b["rating"],
            "sourness": b["sourness"],
            "bitterness": b["bitterness"],
            "strength": b["strength"],
            "acidity": b.get("acidity"),
            "sweetness": b.get("sweetness"),
            "flavorNotes": b.get("flavorNotes") or "",
            "notes": b["notes"],
            "isDialIn": bool(b["isDialIn"]),
            "dialInRound": b["dialInRound"],
            "dialInDone": bool(b.get("dialInDone")),
            "updatedAtEpochMillis": b["updatedAtEpochMillis"],
            "isDeleted": bool(b["isDeleted"]),
        }

    return {
        "version": BACKUP_VERSION,
        "exportedAtEpochMillis": now_millis(),
        "beans": [bean_json(b) for b in beans],
        "devices": [device_json(d) for d in devices],
        "recipes": [recipe_json(r) for r in recipes],
        "brews": [brew_json(b, i) for i, b in enumerate(brews)],
    }


def import_all(conn: sqlite3.Connection, data: dict[str, Any],
               owner_id: int) -> dict[str, int]:
    """Ersetzt den Bestand *dieses Benutzers* – wie der Import in der App.

    Fremde Daten bleiben unangetastet; ein Import darf nur das eigene Tagebuch
    überschreiben.
    """
    now = now_millis()

    for table in ("brews", "recipe_steps", "recipes", "beans", "devices"):
        conn.execute(f"DELETE FROM {table} WHERE ownerId = ?", (owner_id,))

    beans = data.get("beans") or []
    devices = data.get("devices") or []
    recipes = data.get("recipes") or []
    brews = data.get("brews") or []

    # Aus der App stammende Sicherungen verweisen über lokale IDs
    bean_uuid_by_id: dict[Any, str] = {}
    device_uuid_by_id: dict[Any, str] = {}
    recipe_uuid_by_id: dict[Any, str] = {}

    # Eine Sicherung aus einem anderen Konto (etwa geteilt) trägt dessen
    # uuids. Die sind hier schon vergeben - dann bekommt der Eintrag eine
    # neue, und Verweise darauf werden mit umgebogen. Ohne das bräche der
    # Import ab (upsert weist fremde uuids ab).
    renamed: dict[str, str] = {}

    def uuid_of(entry: dict, table: str) -> str:
        u = entry.get("uuid")
        if not u:
            return str(uuid_lib.uuid4())
        if u in renamed:
            return renamed[u]
        row = conn.execute(f"SELECT ownerId FROM {table} WHERE uuid = ?", (u,)).fetchone()
        if row is not None and row[0] is not None and row[0] != owner_id:
            renamed[u] = str(uuid_lib.uuid4())
            return renamed[u]
        return u

    def ref(value: Any) -> Any:
        return renamed.get(value, value) if value else value

    for d in devices:
        u = uuid_of(d, "devices")
        device_uuid_by_id[d.get("id")] = u
        upsert(conn, "devices", {
            "uuid": u,
            "ownerId": owner_id,
            "name": d.get("name") or "",
            "category": d.get("category") or "OTHER",
            # Ältere Sicherungen kennen kein kind: dann ist es Kaffee
            "kind": d.get("kind") or "COFFEE",
            "isCustom": int(bool(d.get("isCustom", True))),
            "defaultRatio": d.get("defaultRatio") or 16.0,
            "model": d.get("model") or "",
            "tempOptions": d.get("tempOptions") or "",
            "pressureProfiling": int(bool(d.get("pressureProfiling", False))),
            "details": d.get("details") or "",
            "volumeMl": d.get("volumeMl"),
            "createdAtEpochMillis": d.get("createdAtEpochMillis") or now,
            "updatedAtEpochMillis": d.get("updatedAtEpochMillis") or now,
            "isDeleted": int(bool(d.get("isDeleted", False))),
        })

    for b in beans:
        u = uuid_of(b, "beans")
        bean_uuid_by_id[b.get("id")] = u
        upsert(conn, "beans", {
            "uuid": u,
            "ownerId": owner_id,
            "name": b.get("name") or "",
            "kind": b.get("kind") or "COFFEE",
            "teaType": b.get("teaType"),
            "roaster": b.get("roaster") or "",
            "origin": b.get("origin") or "",
            "variety": b.get("variety") or "",
            "process": b.get("process") or "WASHED",
            "roastLevel": b.get("roastLevel") or "MEDIUM",
            "roastDateEpochDay": b.get("roastDateEpochDay"),
            "purchaseDateEpochDay": b.get("purchaseDateEpochDay") or 0,
            "weightGrams": b.get("weightGrams") or 0,
            "remainingGrams": b.get("remainingGrams") or 0,
            "price": b.get("price"),
            "notes": b.get("notes") or "",
            "photoUri": b.get("photoUri"),
            "isArchived": int(bool(b.get("isArchived", False))),
            "createdAtEpochMillis": b.get("createdAtEpochMillis") or now,
            "updatedAtEpochMillis": b.get("updatedAtEpochMillis") or now,
            "isDeleted": int(bool(b.get("isDeleted", False))),
        })

    for r in recipes:
        u = uuid_of(r, "recipes")
        recipe_uuid_by_id[r.get("id")] = u
        upsert(conn, "recipes", {
            "uuid": u,
            "ownerId": owner_id,
            "name": r.get("name") or "",
            "deviceUuid": device_uuid_by_id.get(r.get("deviceId")) or ref(r.get("deviceUuid")),
            "doseGrams": r.get("doseGrams") or 15.0,
            "targetYieldGrams": r.get("targetYieldGrams") or 250.0,
            "waterTempCelsius": r.get("waterTempCelsius") or 94.0,
            "grindSetting": r.get("grindSetting") or "",
            "pressureBar": r.get("pressureBar"),
            "isMilkDrink": int(bool(r.get("isMilkDrink", False))),
            "drink": r.get("drink") or "",
            "notes": r.get("notes") or "",
            "isFavorite": int(bool(r.get("isFavorite", False))),
            "status": r.get("status") or "",
            "source": r.get("source") or "",
            "fitsProcess": r.get("fitsProcess") or "",
            "fitsRoast": r.get("fitsRoast") or "",
            "needsProfiling": int(bool(r.get("needsProfiling", False))),
            "suggestedBy": r.get("suggestedBy") or "",
            "createdAtEpochMillis": r.get("createdAtEpochMillis") or now,
            "updatedAtEpochMillis": r.get("updatedAtEpochMillis") or now,
            "isDeleted": int(bool(r.get("isDeleted", False))),
        })
        for index, s in enumerate(r.get("steps") or []):
            upsert(conn, "recipe_steps", {
                "uuid": uuid_of(s, "recipe_steps"),
                "ownerId": owner_id,
                "recipeUuid": u,
                "order": s.get("order", index),
                "timeOffsetSeconds": s.get("timeOffsetSeconds") or 0,
                "instruction": s.get("instruction") or "",
                "waterAmountGrams": s.get("waterAmountGrams"),
                "updatedAtEpochMillis": now,
                "isDeleted": 0,
            })

    for b in brews:
        upsert(conn, "brews", {
            "uuid": uuid_of(b, "brews"),
            "ownerId": owner_id,
            "dateEpochMillis": b.get("dateEpochMillis") or now,
            "beanUuid": bean_uuid_by_id.get(b.get("beanId")) or ref(b.get("beanUuid")),
            "deviceUuid": device_uuid_by_id.get(b.get("deviceId")) or ref(b.get("deviceUuid")),
            "recipeUuid": recipe_uuid_by_id.get(b.get("recipeId")) or ref(b.get("recipeUuid")),
            "doseGrams": b.get("doseGrams") or 0,
            "yieldGrams": b.get("yieldGrams") or 0,
            "brewTimeSeconds": b.get("brewTimeSeconds") or 0,
            "waterTempCelsius": b.get("waterTempCelsius") or 94.0,
            "grindSetting": b.get("grindSetting") or "",
            "tds": b.get("tds"),
            "pressureBar": b.get("pressureBar"),
            # Fehlt in Sicherungen von vor diesem Feld - leer heißt dann
            # "wie in den Einstellungen", genau wie im Bestand.
            "timedFrom": b.get("timedFrom"),
            "withMilk": int(bool(b.get("withMilk", False))),
            "drink": b.get("drink") or "",
            "milkGrams": b.get("milkGrams"),
            "infusions": b.get("infusions") or "",
            "rinses": b.get("rinses") or 0,
            "rating": b.get("rating") or 3,
            "sourness": b.get("sourness") or 0,
            "bitterness": b.get("bitterness") or 0,
            # Kein "or 0": eine fehlende Stärke heißt "nicht beurteilt" und
            # darf beim Einspielen nicht zu "passt" werden.
            "strength": b.get("strength"),
            "acidity": b.get("acidity"),
            "sweetness": b.get("sweetness"),
            "flavorNotes": b.get("flavorNotes") or "",
            "notes": b.get("notes") or "",
            "isDialIn": int(bool(b.get("isDialIn", False))),
            "dialInRound": b.get("dialInRound") or 0,
            "dialInDone": int(bool(b.get("dialInDone", False))),
            "updatedAtEpochMillis": b.get("updatedAtEpochMillis") or now,
            "isDeleted": int(bool(b.get("isDeleted", False))),
        })

    return {
        "beans": len(beans),
        "devices": len(devices),
        "recipes": len(recipes),
        "brews": len(brews),
    }
