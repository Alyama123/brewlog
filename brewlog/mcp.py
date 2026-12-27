"""MCP-Server: BrewLog als Werkzeugkasten für Claude, ChatGPT und andere KIs.

Gesprochen wird das Model Context Protocol über "Streamable HTTP" - ein
einzelner POST-Endpunkt, JSON-RPC hinein, JSON hinaus. Das offizielle SDK
brächte ein Dutzend Pakete mit sich (Streams, SSE, Pydantic-Modelle); für
eine Handvoll Werkzeuge ohne Rückkanal reicht das hier. Kein Zustand zwischen
Anfragen, also auch keine Sitzungs-IDs.

Die Werkzeuge sprechen bewusst nicht die Spaltennamen der Datenbank, sondern
kurze, sprechende Namen mit Einheit (``dose_g``, ``time_s``). Ein Sprachmodell
füllt ``doseGrams`` genauso aus - aber bei ``time_s`` gibt es keinen Zweifel,
ob Sekunden oder Minuten gemeint sind.

Gelöscht wird hier nichts. Eine KI, die einen Satz falsch versteht, soll
höchstens etwas Falsches eintragen - das lässt sich korrigieren.

Ohne FastAPI, damit es sich ohne den Server prüfen lässt.
"""

from __future__ import annotations

import json
import os
import sqlite3
import uuid as uuid_lib
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable

from . import brews as brew_ops
from . import auth, db, home, tea
from .db import now_millis, upsert
from .dialin import suggest as dialin_suggest

try:
    from zoneinfo import ZoneInfo
    LOCAL_TZ = ZoneInfo(os.environ.get("BREWLOG_TZ") or os.environ.get("TZ")
                        or "Europe/Berlin")
except Exception:  # Ohne Zeitzonendaten lieber UTC als gar nicht starten
    LOCAL_TZ = timezone.utc

SERVER_NAME = "BrewLog"
SERVER_VERSION = "1.0"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCTIONS = """\
BrewLog is the user's coffee and tea journal. Typical use: the user describes \
a brew in chat ("18 g in, 40 g out in 28 s, grind 20, sweet but a bit sour") \
and you log it.

- Call get_overview first. It lists beans, devices and recipes with their ids \
and the most recent brews. Use those ids; never invent one.
- Only fill fields the user actually gave you (or that clearly follow from the \
recipe). Do not guess ratings or tasting notes. If something essential is \
missing (which bean, dose, yield), ask.
- Taste: rating is the overall verdict 1-5 stars. too_sour / too_bitter are \
defects for dial-in (0 none, 1 some, 2 clearly). acidity and sweetness describe \
intensity 1-5, not quality - bright acidity is not a defect.
- Espresso time: say whether it was counted from pump start or from first drops \
(timed_from) if the user mentions it.
- After writing, tell the user briefly what was saved, including any values \
filled in automatically.
- Nothing can be deleted through this connector; the user can do that in the app.
- Devices are the user's gear profile. Respect it when suggesting recipes or \
dial-in changes: if water_temp_options_c is set, the machine can only brew at \
those temperatures, so adjust grind, ratio or pressure instead of temperature. \
Only suggest pressure or flow profiles when pressure_profiling is true. A \
device with category GRINDER is the grinder; its details explain the grind \
scale. Missing fields mean "not specified", not "not available".

Tea: a gongfu session (gaiwan, teapot, kyusu) is ONE brew with a list of \
infusions (every steep from the same leaves, in seconds) and rinses; dose_g is \
the leaf, yield_g the water per steep (vessel volume), time_s the first steep. \
Devices may carry volume_ml. Change one lever at a time (time first, then \
temperature, then leaf) and tell bitterness (taste) from astringency (drying \
feel).

Recipes form a catalog: catalog_status is idea (never brewed), tried, proven (a brew with 4+ stars) or discarded. When the user asks for new recipe ideas, use suggest_recipe: it lands in the idea inbox and the app offers it as "new" on the bean of the day where bean and gear fit. Never re-suggest a discarded recipe.
"""


ADVICE_MAX = 600


class ToolError(Exception):
    """Fachlicher Fehler, den das Modell lesen und beheben soll."""


@dataclass
class Caller:
    user_id: int
    can_write: bool
    first_drop_seconds: int = 0
    # Darf Ideen ins Rezept-Postfach legen (Schreiben schließt das ein)
    can_suggest: bool = False
    # Name der Verbindung oder des Tokens - steht an eingeworfenen Ideen
    name: str = ""


# ------------------------------------------------------------ Zeitangaben

def _local_iso(millis: int | None) -> str | None:
    if not millis:
        return None
    return datetime.fromtimestamp(millis / 1000, LOCAL_TZ).strftime("%Y-%m-%d %H:%M")


def _parse_datetime(text: Any) -> int:
    """ISO-Datum oder -Zeitpunkt; ohne Zeitzone gilt die örtliche."""
    raw = str(text or "").strip().replace(" ", "T")
    try:
        if len(raw) == 10:
            parsed = datetime.combine(date.fromisoformat(raw), datetime.min.time())
        else:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise ToolError(f"Datum nicht lesbar: {text!r}. Erwartet z. B. 2026-12-08T09:15")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    millis = int(parsed.timestamp() * 1000)
    if millis > now_millis() + 86_400_000:
        raise ToolError("Das Datum liegt in der Zukunft.")
    return millis


def _parse_day(text: Any) -> int:
    try:
        return date.fromisoformat(str(text).strip()[:10]).toordinal() - date(1970, 1, 1).toordinal()
    except ValueError:
        raise ToolError(f"Datum nicht lesbar: {text!r}. Erwartet JJJJ-MM-TT")


def _day_iso(epoch_day: int | None) -> str | None:
    if epoch_day is None:
        return None
    return date.fromordinal(date(1970, 1, 1).toordinal() + int(epoch_day)).isoformat()


# ------------------------------------------------------------ Datenzugriff

def _rows(conn: sqlite3.Connection, table: str, user_id: int,
          extra: str = "", params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(
        f"SELECT * FROM {table} WHERE ownerId = ? AND isDeleted = 0 {extra}",
        (user_id, *params))]


def _resolve(conn: sqlite3.Connection, table: str, value: Any, user_id: int,
             label: str) -> dict | None:
    """Sucht per ID - und als Entgegenkommen auch per eindeutigem Namen.

    Modelle verwechseln gern die ID mit dem Namen. Ein eindeutiger Treffer
    ist harmlos; bei mehreren wird nachgefragt statt geraten.
    """
    if value in (None, ""):
        return None
    text = str(value).strip()
    rows = _rows(conn, table, user_id, "AND uuid = ?", (text,))
    if rows:
        return rows[0]
    candidates = [r for r in _rows(conn, table, user_id)
                  if text.lower() in (r.get("name") or "").lower()]
    exact = [r for r in candidates if r["name"].lower() == text.lower()]
    if len(exact) == 1:
        return exact[0]
    if len(candidates) == 1:
        return candidates[0]
    if candidates:
        names = ", ".join(f"{r['name']} ({r['uuid']})" for r in candidates[:8])
        raise ToolError(f"{label} {text!r} ist mehrdeutig: {names}")
    raise ToolError(f"{label} {text!r} nicht gefunden. get_overview listet alle IDs.")


def _names(conn: sqlite3.Connection, table: str, user_id: int) -> dict[str, str]:
    return {r["uuid"]: r["name"] for r in conn.execute(
        f"SELECT uuid, name FROM {table} WHERE ownerId = ?", (user_id,))}


def _clean(data: dict) -> dict:
    """Leere Angaben weglassen - jedes Feld kostet das Modell Aufmerksamkeit."""
    return {k: v for k, v in data.items() if v not in (None, "", [])}


# --------------------------------------------------------------- Ausgabe

FLAVORS = list(db.FLAVOR_NOTES)
PROCESSES = ["WASHED", "NATURAL", "HONEY", "ANAEROBIC", "OTHER"]
ROASTS = ["LIGHT", "MEDIUM_LIGHT", "MEDIUM", "MEDIUM_DARK", "DARK"]
TEA_TYPES = ["GREEN", "WHITE", "YELLOW", "OOLONG", "BLACK", "PUERH", "HERBAL"]


def _brew_out(b: dict, beans: dict, devices: dict, recipes: dict) -> dict:
    timed = {"PUMP": "pump", "FIRST_DROP": "first_drop"}.get(b.get("timedFrom") or "")
    ratio = (round(b["yieldGrams"] / b["doseGrams"], 2)
             if b.get("doseGrams") else None)
    return _clean({
        "id": b["uuid"],
        "date": _local_iso(b["dateEpochMillis"]),
        "bean": beans.get(b.get("beanUuid")),
        "bean_id": b.get("beanUuid"),
        "device": devices.get(b.get("deviceUuid")),
        "device_id": b.get("deviceUuid"),
        "recipe": recipes.get(b.get("recipeUuid")),
        "dose_g": b["doseGrams"],
        "yield_g": b["yieldGrams"],
        "ratio": ratio,
        "time_s": b["brewTimeSeconds"] or None,
        "timed_from": timed,
        "water_temp_c": b["waterTempCelsius"],
        "grind": b["grindSetting"],
        "pressure_bar": b.get("pressureBar"),
        "tds": b.get("tds"),
        "with_milk": bool(b.get("withMilk")) or None,
        "drink": (b.get("drink") or "").lower() or None,
        "milk_g": b.get("milkGrams"),
        "rating": b["rating"],
        "too_sour": b["sourness"] or None,
        "too_bitter": b["bitterness"] or None,
        "strength": b.get("strength"),
        "acidity": b.get("acidity"),
        "sweetness": b.get("sweetness"),
        "flavor_notes": [f for f in (b.get("flavorNotes") or "").split(",") if f],
        "notes": b.get("notes"),
        "dial_in_round": b["dialInRound"] if b.get("isDialIn") else None,
        "rinses": b.get("rinses") or None,
        "infusions": [_clean({"seconds": i["s"], "temp_c": i.get("tempC"),
                              "note": i.get("note"),
                              "verdict": {1: "good", -1: "bad"}.get(i.get("thumb"))})
                      for i in tea.parse_infusions(b.get("infusions"))] or None,
    })


def _bean_out(b: dict, full: bool = False) -> dict:
    out = {
        "id": b["uuid"], "name": b["name"], "kind": b.get("kind") or "COFFEE",
        "roaster": b["roaster"], "origin": b["origin"],
        "remaining_g": round(b["remainingGrams"], 1),
        "archived": bool(b["isArchived"]) or None,
    }
    if (b.get("kind") or "COFFEE") == "TEA":
        out["tea_type"] = b.get("teaType")
        out["harvest_date"] = _day_iso(b.get("roastDateEpochDay"))
    else:
        out.update(process=b["process"], roast_level=b["roastLevel"],
                   roast_date=_day_iso(b.get("roastDateEpochDay")))
    if full:
        out.update(variety=b["variety"], weight_g=b["weightGrams"],
                   price=b.get("price"), notes=b["notes"])
    return _clean(out)


def _recipe_out(r: dict, devices: dict, steps: list[dict] | None = None) -> dict:
    out = {
        "id": r["uuid"], "name": r["name"],
        "device": devices.get(r.get("deviceUuid")), "device_id": r.get("deviceUuid"),
        "dose_g": r["doseGrams"], "target_yield_g": r["targetYieldGrams"],
        "water_temp_c": r["waterTempCelsius"], "grind": r["grindSetting"],
        "pressure_bar": r.get("pressureBar"),
        "is_milk_drink": bool(r.get("isMilkDrink")) or None,
        "drink": (r.get("drink") or "").lower() or None,
        "favorite": bool(r.get("isFavorite")) or None,
        "notes": r["notes"],
        "catalog_status": r.get("_state"),
        "source": r.get("source") or None,
        "fits_process": [x.lower() for x in (r.get("fitsProcess") or "").split(",") if x] or None,
        "fits_roast": [x.lower() for x in (r.get("fitsRoast") or "").split(",") if x] or None,
        "needs_pressure_profiling": bool(r.get("needsProfiling")) or None,
        "suggested_by": r.get("suggestedBy") or None,
    }
    if steps is not None:
        out["steps"] = [_clean({"time_s": s["timeOffsetSeconds"],
                                "instruction": s["instruction"],
                                "water_g": s.get("waterAmountGrams")}) for s in steps]
    return _clean(out)


def _device_out(d: dict) -> dict:
    out = {"id": d["uuid"], "name": d["name"], "kind": d.get("kind") or "COFFEE",
           "category": d["category"], "model": d.get("model") or None,
           "details": d.get("details") or None}
    if d.get("volumeMl"):
        out["volume_ml"] = d["volumeMl"]
    # Ratio, Temperaturstufen und Druck sind Kaffeemaschinen-Angaben
    if d["category"] != "GRINDER" and (d.get("kind") or "COFFEE") != "TEA":
        out["default_ratio"] = d["defaultRatio"]
        temps = [float(t) for t in (d.get("tempOptions") or "").split(",") if t]
        if temps:
            out["water_temp_options_c"] = temps
        if d.get("pressureProfiling"):
            out["pressure_profiling"] = True
    return _clean(out)


def _lookups(conn, user_id):
    return (_names(conn, "beans", user_id), _names(conn, "devices", user_id),
            _names(conn, "recipes", user_id))


# ------------------------------------------------------------ Lesewerkzeuge

def tool_get_overview(conn, caller: Caller, args: dict) -> dict:
    beans = _rows(conn, "beans", caller.user_id, "AND isArchived = 0 "
                  "ORDER BY createdAtEpochMillis DESC")
    devices = _rows(conn, "devices", caller.user_id, "ORDER BY name")
    recipes = _rows(conn, "recipes", caller.user_id,
                    "ORDER BY isFavorite DESC, name")
    device_names = {d["uuid"]: d["name"] for d in devices}
    recent = _rows(conn, "brews", caller.user_id,
                   "ORDER BY dateEpochMillis DESC LIMIT 5")
    lookups = _lookups(conn, caller.user_id)
    return {
        "now": _local_iso(now_millis()),
        "settings": {
            "default_timed_from": "first_drop" if caller.first_drop_seconds else "pump",
            "first_drop_after_s": caller.first_drop_seconds or None,
        },
        "can_write": caller.can_write,
        "beans": [_bean_out(b) for b in beans],
        "devices": [_device_out(d) for d in devices],
        "recipes": [_recipe_out(r, device_names) for r in recipes],
        "recent_brews": [_brew_out(b, *lookups) for b in recent],
    }


def tool_list_brews(conn, caller: Caller, args: dict) -> dict:
    where, params = "", []
    bean = _resolve(conn, "beans", args.get("bean_id"), caller.user_id, "Bohne")
    if bean:
        where += " AND beanUuid = ?"
        params.append(bean["uuid"])
    device = _resolve(conn, "devices", args.get("device_id"), caller.user_id, "Gerät")
    if device:
        where += " AND deviceUuid = ?"
        params.append(device["uuid"])
    if args.get("since"):
        where += " AND dateEpochMillis >= ?"
        params.append(_parse_datetime(args["since"]))
    limit = max(1, min(100, int(args.get("limit") or 20)))
    offset = max(0, int(args.get("offset") or 0))
    total = conn.execute(
        f"SELECT COUNT(*) FROM brews WHERE ownerId = ? AND isDeleted = 0 {where}",
        (caller.user_id, *params)).fetchone()[0]
    rows = _rows(conn, "brews", caller.user_id,
                 f"{where} ORDER BY dateEpochMillis DESC LIMIT ? OFFSET ?",
                 (*params, limit, offset))
    lookups = _lookups(conn, caller.user_id)
    return {"total": total, "offset": offset,
            "brews": [_brew_out(b, *lookups) for b in rows]}


def tool_get_brew(conn, caller: Caller, args: dict) -> dict:
    rows = _rows(conn, "brews", caller.user_id, "AND uuid = ?",
                 (str(args.get("brew_id") or ""),))
    if not rows:
        raise ToolError("Brew nicht gefunden.")
    return _brew_out(rows[0], *_lookups(conn, caller.user_id))


def tool_list_beans(conn, caller: Caller, args: dict) -> dict:
    extra = "" if args.get("include_archived") else "AND isArchived = 0 "
    beans = _rows(conn, "beans", caller.user_id, extra + "ORDER BY createdAtEpochMillis DESC")
    return {"beans": [_bean_out(b, full=True) for b in beans]}


def tool_list_recipes(conn, caller: Caller, args: dict) -> dict:
    devices = _names(conn, "devices", caller.user_id)
    usage = home.recipe_usage(conn, caller.user_id)
    out = []
    for r in _rows(conn, "recipes", caller.user_id, "ORDER BY isFavorite DESC, name"):
        r = dict(r)
        r["_state"] = home.catalog_state(r, *usage.get(r["uuid"], (0, None)))
        steps = _rows(conn, "recipe_steps", caller.user_id,
                      "AND recipeUuid = ? ORDER BY `order`", (r["uuid"],))
        out.append(_recipe_out(r, devices, steps))
    return {"recipes": out}


def tool_get_dialin_suggestion(conn, caller: Caller, args: dict) -> dict:
    bean = _resolve(conn, "beans", args.get("bean_id"), caller.user_id, "Bohne")
    device = _resolve(conn, "devices", args.get("device_id"), caller.user_id, "Gerät")
    if bean is None or device is None:
        raise ToolError("bean_id und device_id sind beide nötig.")
    last = _rows(conn, "brews", caller.user_id,
                 "AND beanUuid = ? AND deviceUuid = ? ORDER BY dateEpochMillis DESC LIMIT 1",
                 (bean["uuid"], device["uuid"]))
    if not last:
        return {"has_history": False,
                "hint": "Noch kein Brew mit dieser Kombination - erst einen loggen."}
    lang = "en" if str(args.get("language") or "").lower().startswith("en") else "de"
    lookups = _lookups(conn, caller.user_id)
    # Die Runden der laufenden Sitzung: alle Dial-In-Brews der Kombination
    # bis zur letzten abgeschlossenen Sitzung. So sieht die KI den Verlauf,
    # nicht nur den letzten Shot.
    rounds = []
    for row in _rows(conn, "brews", caller.user_id,
                     "AND beanUuid = ? AND deviceUuid = ? ORDER BY dateEpochMillis DESC LIMIT 12",
                     (bean["uuid"], device["uuid"])):
        if rounds and row.get("dialInDone"):
            break
        rounds.append(_brew_out(row, *lookups))
        if not row.get("isDialIn"):
            break
    grinders = _rows(conn, "devices", caller.user_id, "AND category = 'GRINDER' ORDER BY name")
    return {
        "has_history": True,
        "bean": _bean_out(bean),
        "device": _device_out(device),
        "grinders": [_device_out(g) for g in grinders] or None,
        "last_brew": rounds[0] if rounds else _brew_out(last[0], *lookups),
        "session_rounds_newest_first": rounds,
        "suggestion": dialin_suggest(last[0], device["category"], bean, lang,
                                     caller.first_drop_seconds),
        "assistant_enabled": auth.dialin_assistant(caller.user_id, conn),
        "assistant_advice": last[0].get("assistantAdvice") or None,
    }


def tool_save_dialin_advice(conn, caller: Caller, args: dict) -> dict:
    """Legt einen Tipp für die nächste Runde in der laufenden Sitzung ab."""
    if not auth.dialin_assistant(caller.user_id, conn):
        raise ToolError("Der Dial-In-Assistent ist in BrewLog ausgeschaltet. Der Nutzer kann "
                        "ihn unter Dial-In einschalten; bis dahin den Tipp nur im Chat geben.")
    bean = _resolve(conn, "beans", args.get("bean_id"), caller.user_id, "Bohne")
    device = _resolve(conn, "devices", args.get("device_id"), caller.user_id, "Gerät")
    if bean is None or device is None:
        raise ToolError("bean_id und device_id sind beide nötig.")
    advice = str(args.get("advice") or "").strip()
    if not advice:
        raise ToolError("advice ist leer.")
    if len(advice) > ADVICE_MAX:
        raise ToolError(f"advice ist zu lang (höchstens {ADVICE_MAX} Zeichen). Kürzer fassen.")
    row = conn.execute(
        "SELECT uuid, dialInDone FROM brews WHERE beanUuid = ? AND deviceUuid = ? "
        "AND isDialIn = 1 AND isDeleted = 0 AND ownerId = ? "
        "ORDER BY dateEpochMillis DESC LIMIT 1",
        (bean["uuid"], device["uuid"], caller.user_id)).fetchone()
    if row is None or row["dialInDone"]:
        raise ToolError("Keine laufende Dial-In-Sitzung für diese Kombination. Der Nutzer muss "
                        "Dial-In in der App starten.")
    # Wie beim Abschließen einer Sitzung bleibt updatedAt stehen: der Brew
    # selbst ändert sich nicht.
    conn.execute("UPDATE brews SET assistantAdvice = ? WHERE uuid = ?", (advice, row["uuid"]))
    return {"saved": True, "shown_in_app": "Dial-In, bei der laufenden Sitzung"}


# ----------------------------------------------------------- Schreibwerkzeuge

BREW_FIELDS = {
    # Eingabe -> Spalte
    "dose_g": "doseGrams", "yield_g": "yieldGrams", "time_s": "brewTimeSeconds",
    "water_temp_c": "waterTempCelsius", "grind": "grindSetting",
    "pressure_bar": "pressureBar", "tds": "tds", "rating": "rating",
    "too_sour": "sourness", "too_bitter": "bitterness", "strength": "strength",
    "acidity": "acidity", "sweetness": "sweetness", "notes": "notes",
}


def _brew_payload(conn, caller: Caller, args: dict) -> dict:
    """Übersetzt die Werkzeugangaben in Spalten. Nur was angegeben wurde."""
    out: dict[str, Any] = {}
    for key, column in BREW_FIELDS.items():
        if key in args and args[key] is not None:
            out[column] = args[key]
    if "grindSetting" in out:
        out["grindSetting"] = str(out["grindSetting"])
    for key, column, label in (("bean_id", "beanUuid", "Bohne"),
                               ("device_id", "deviceUuid", "Gerät"),
                               ("recipe_id", "recipeUuid", "Rezept")):
        if key in args:
            row = _resolve(conn, {"beanUuid": "beans", "deviceUuid": "devices",
                                  "recipeUuid": "recipes"}[column],
                           args[key], caller.user_id, label)
            out[column] = row["uuid"] if row else None
    if "timed_from" in args:
        out["timedFrom"] = {"pump": "PUMP", "first_drop": "FIRST_DROP"}.get(
            str(args["timed_from"] or "").lower())
    if "with_milk" in args:
        out["withMilk"] = 1 if args["with_milk"] else 0
    if "drink" in args:
        out["drink"] = args["drink"] or ""
    if "milk_g" in args:
        out["milkGrams"] = args["milk_g"]
    if "rinses" in args:
        out["rinses"] = args["rinses"] or 0
    if "infusions" in args:
        steps = [{"s": i.get("seconds"), "tempC": i.get("temp_c"), "note": i.get("note"),
                  "thumb": {"good": 1, "bad": -1}.get(i.get("verdict"))}
                 for i in (args["infusions"] or []) if isinstance(i, dict)]
        out["infusions"] = steps
        if steps and steps[0].get("s") and "brewTimeSeconds" not in out:
            out["brewTimeSeconds"] = steps[0]["s"]
    if "flavor_notes" in args:
        out["flavorNotes"] = args["flavor_notes"] or []
    if args.get("date"):
        out["dateEpochMillis"] = _parse_datetime(args["date"])
    if "dial_in" in args:
        out["isDialIn"] = 1 if args["dial_in"] else 0
    if args.get("dial_in_round") is not None:
        out["dialInRound"] = int(args["dial_in_round"])
        out.setdefault("isDialIn", 1)
    for column in ("doseGrams", "yieldGrams"):
        if column in out and not 0 < float(out[column]) <= 2000:
            raise ToolError(f"{column}: unplausibler Wert {out[column]}")
    if "rating" in out and not 1 <= int(out["rating"]) <= 5:
        raise ToolError("rating geht von 1 bis 5.")
    return out


def tool_log_brew(conn, caller: Caller, args: dict) -> dict:
    payload = _brew_payload(conn, caller, args)
    filled: dict[str, Any] = {}

    # Vorgaben aus dem Rezept, wie es auch das Formular macht
    recipe = None
    if payload.get("recipeUuid"):
        recipe = _rows(conn, "recipes", caller.user_id, "AND uuid = ?",
                       (payload["recipeUuid"],))[0]
        for column, source, label in (
                ("deviceUuid", "deviceUuid", "device_id"),
                ("doseGrams", "doseGrams", "dose_g"),
                ("yieldGrams", "targetYieldGrams", "yield_g"),
                ("waterTempCelsius", "waterTempCelsius", "water_temp_c"),
                ("grindSetting", "grindSetting", "grind"),
                ("pressureBar", "pressureBar", "pressure_bar"),
                ("withMilk", "isMilkDrink", "with_milk"),
                ("drink", "drink", "drink")):
            if column not in payload and recipe.get(source) not in (None, ""):
                payload[column] = recipe[source]
                filled[label] = f"{recipe[source]} (Rezept)"

    if not payload.get("beanUuid"):
        raise ToolError("bean_id fehlt - welche Bohne bzw. welcher Tee war es?")
    missing = [k for k, c in (("dose_g", "doseGrams"), ("yield_g", "yieldGrams"))
               if c not in payload]
    if missing:
        raise ToolError(", ".join(missing) + " fehlt. Bitte beim Nutzer nachfragen "
                        "oder ein Rezept angeben.")

    # Die Temperatur steht selten im Satz, ist aber an der Maschine meist
    # dieselbe wie beim letzten Mal. Die 94 der Datenbank wäre geraten.
    if "waterTempCelsius" not in payload and payload.get("deviceUuid"):
        last = _rows(conn, "brews", caller.user_id,
                     "AND deviceUuid = ? ORDER BY dateEpochMillis DESC LIMIT 1",
                     (payload["deviceUuid"],))
        if last:
            payload["waterTempCelsius"] = last[0]["waterTempCelsius"]
            filled["water_temp_c"] = f"{last[0]['waterTempCelsius']} (letzter Brew am Gerät)"

    if payload.get("isDialIn") and "dialInRound" not in payload:
        # Weiterzählen ab dem jüngsten Dial-In-Brew der Kombination; war die
        # Sitzung abgeschlossen, beginnt eine neue bei Runde 1.
        prev = conn.execute(
            "SELECT dialInRound, dialInDone FROM brews WHERE ownerId = ? AND isDeleted = 0 "
            "AND isDialIn = 1 AND beanUuid = ? AND deviceUuid IS ? "
            "ORDER BY dateEpochMillis DESC LIMIT 1",
            (caller.user_id, payload["beanUuid"], payload.get("deviceUuid"))).fetchone()
        payload["dialInRound"] = 1 if not prev or prev[1] else (prev[0] or 0) + 1
        filled["dial_in_round"] = payload["dialInRound"]

    if "rating" not in payload:
        filled["rating"] = "3 (Vorgabe, nicht vom Nutzer)"

    row = brew_ops.create(conn, payload, caller.user_id)
    saved = _rows(conn, "brews", caller.user_id, "AND uuid = ?", (row["uuid"],))[0]
    return {"saved": _brew_out(saved, *_lookups(conn, caller.user_id)),
            "filled_in_automatically": filled or None}


def tool_update_brew(conn, caller: Caller, args: dict) -> dict:
    brew_id = str(args.get("brew_id") or "")
    if not _rows(conn, "brews", caller.user_id, "AND uuid = ?", (brew_id,)):
        raise ToolError("Brew nicht gefunden.")
    payload = _brew_payload(conn, caller, {k: v for k, v in args.items() if k != "brew_id"})
    if not payload:
        raise ToolError("Keine Änderung angegeben.")
    brew_ops.update(conn, brew_id, payload, caller.user_id)
    saved = _rows(conn, "brews", caller.user_id, "AND uuid = ?", (brew_id,))[0]
    return {"saved": _brew_out(saved, *_lookups(conn, caller.user_id))}


BEAN_FIELDS = {
    "name": "name", "roaster": "roaster", "origin": "origin", "variety": "variety",
    "process": "process", "roast_level": "roastLevel", "weight_g": "weightGrams",
    "remaining_g": "remainingGrams", "price": "price", "notes": "notes",
    "kind": "kind", "tea_type": "teaType",
}


def _bean_payload(args: dict) -> dict:
    out = {c: args[k] for k, c in BEAN_FIELDS.items() if k in args and args[k] is not None}
    for date_key in ("roast_date", "harvest_date"):
        if args.get(date_key):
            out["roastDateEpochDay"] = _parse_day(args[date_key])
    if "archived" in args:
        out["isArchived"] = 1 if args["archived"] else 0
    if "name" in out and not str(out["name"]).strip():
        raise ToolError("name darf nicht leer sein.")
    return out


def tool_add_bean(conn, caller: Caller, args: dict) -> dict:
    payload = _bean_payload(args)
    if not payload.get("name"):
        raise ToolError("name fehlt.")
    now = now_millis()
    payload.setdefault("weightGrams", 250)
    payload.setdefault("remainingGrams", payload["weightGrams"])
    if payload.get("kind") == "TEA":
        payload.setdefault("teaType", "GREEN")
    row = {"uuid": str(uuid_lib.uuid4()), "createdAtEpochMillis": now,
           "purchaseDateEpochDay": now // 86_400_000, **payload,
           "ownerId": caller.user_id, "updatedAtEpochMillis": now, "isDeleted": 0}
    upsert(conn, "beans", row)
    saved = _rows(conn, "beans", caller.user_id, "AND uuid = ?", (row["uuid"],))[0]
    return {"saved": _bean_out(saved, full=True)}


def tool_update_bean(conn, caller: Caller, args: dict) -> dict:
    bean = _resolve(conn, "beans", args.get("bean_id"), caller.user_id, "Bohne")
    if bean is None:
        raise ToolError("bean_id fehlt.")
    payload = _bean_payload({k: v for k, v in args.items() if k != "bean_id"})
    if not payload:
        raise ToolError("Keine Änderung angegeben.")
    upsert(conn, "beans", {**bean, **payload, "updatedAtEpochMillis": now_millis()})
    saved = _rows(conn, "beans", caller.user_id, "AND uuid = ?", (bean["uuid"],))[0]
    return {"saved": _bean_out(saved, full=True)}


RECIPE_FIELDS = {
    "name": "name", "dose_g": "doseGrams", "target_yield_g": "targetYieldGrams",
    "water_temp_c": "waterTempCelsius", "grind": "grindSetting",
    "pressure_bar": "pressureBar", "notes": "notes",
}


def _recipe_payload(conn, caller: Caller, args: dict) -> dict:
    out = {c: args[k] for k, c in RECIPE_FIELDS.items() if k in args and args[k] is not None}
    if "grindSetting" in out:
        out["grindSetting"] = str(out["grindSetting"])
    if "device_id" in args:
        row = _resolve(conn, "devices", args["device_id"], caller.user_id, "Gerät")
        out["deviceUuid"] = row["uuid"] if row else None
    if "is_milk_drink" in args:
        out["isMilkDrink"] = 1 if args["is_milk_drink"] else 0
    if "drink" in args:
        out["drink"] = args["drink"] or ""
    if "favorite" in args:
        out["isFavorite"] = 1 if args["favorite"] else 0
    if "status" in args:
        out["status"] = {"idea": "IDEA", "discarded": "DISCARDED"}.get(args["status"] or "", "")
    for key, col in (("source", "source"), ("fits_process", "fitsProcess"),
                     ("fits_roast", "fitsRoast")):
        if key in args:
            out[col] = args[key] or ""
    if "needs_pressure_profiling" in args:
        out["needsProfiling"] = 1 if args["needs_pressure_profiling"] else 0
    return out


IDEAS_MAX_OPEN = 30


def tool_suggest_recipe(conn, caller: Caller, args: dict) -> dict:
    """Ins Ideen-Postfach: immer als Idee, nie als fertiges Rezept."""
    payload = _recipe_payload(conn, caller, {k: v for k, v in args.items()
                                             if k not in ("status", "favorite")})
    if not str(payload.get("name") or "").strip():
        raise ToolError("name fehlt.")
    if not str(payload.get("source") or "").strip() and not str(payload.get("notes") or "").strip():
        raise ToolError("Gib source oder notes an: woher die Idee stammt und warum sie passt.")
    open_ideas = conn.execute(
        "SELECT COUNT(*) FROM recipes WHERE ownerId = ? AND isDeleted = 0 AND status = 'IDEA' "
        "AND suggestedBy != '' AND uuid NOT IN (SELECT recipeUuid FROM brews WHERE ownerId = ? "
        "AND isDeleted = 0 AND recipeUuid IS NOT NULL)", (caller.user_id, caller.user_id),
    ).fetchone()[0]
    if open_ideas >= IDEAS_MAX_OPEN:
        raise ToolError(f"Das Postfach ist voll ({IDEAS_MAX_OPEN} offene Ideen). "
                        "Der Nutzer soll erst welche ausprobieren oder verwerfen.")
    now = now_millis()
    row = {"uuid": str(uuid_lib.uuid4()), "createdAtEpochMillis": now, **payload,
           "status": "IDEA", "isFavorite": 0, "suggestedBy": caller.name or "KI",
           "ownerId": caller.user_id, "updatedAtEpochMillis": now, "isDeleted": 0}
    upsert(conn, "recipes", row)
    _write_steps(conn, row["uuid"], args.get("steps") or [], caller.user_id, now)
    return _recipe_result(conn, caller, row["uuid"])


def _write_steps(conn, recipe_uuid: str, steps: list, user_id: int, now: int) -> None:
    conn.execute("UPDATE recipe_steps SET isDeleted = 1, updatedAtEpochMillis = ? "
                 "WHERE recipeUuid = ? AND ownerId = ?", (now, recipe_uuid, user_id))
    for index, step in enumerate(steps or []):
        upsert(conn, "recipe_steps", {
            "uuid": str(uuid_lib.uuid4()), "recipeUuid": recipe_uuid,
            "ownerId": user_id, "order": index,
            "timeOffsetSeconds": int(step.get("time_s") or 0),
            "instruction": str(step.get("instruction") or ""),
            "waterAmountGrams": step.get("water_g"),
            "updatedAtEpochMillis": now, "isDeleted": 0,
        })


def _recipe_result(conn, caller, recipe_uuid):
    saved = _rows(conn, "recipes", caller.user_id, "AND uuid = ?", (recipe_uuid,))[0]
    steps = _rows(conn, "recipe_steps", caller.user_id,
                  "AND recipeUuid = ? ORDER BY `order`", (recipe_uuid,))
    return {"saved": _recipe_out(saved, _names(conn, "devices", caller.user_id), steps)}


def tool_add_recipe(conn, caller: Caller, args: dict) -> dict:
    payload = _recipe_payload(conn, caller, args)
    if not str(payload.get("name") or "").strip():
        raise ToolError("name fehlt.")
    now = now_millis()
    row = {"uuid": str(uuid_lib.uuid4()), "createdAtEpochMillis": now, **payload,
           "ownerId": caller.user_id, "updatedAtEpochMillis": now, "isDeleted": 0}
    upsert(conn, "recipes", row)
    _write_steps(conn, row["uuid"], args.get("steps") or [], caller.user_id, now)
    return _recipe_result(conn, caller, row["uuid"])


def tool_update_recipe(conn, caller: Caller, args: dict) -> dict:
    recipe = _resolve(conn, "recipes", args.get("recipe_id"), caller.user_id, "Rezept")
    if recipe is None:
        raise ToolError("recipe_id fehlt.")
    payload = _recipe_payload(conn, caller, {k: v for k, v in args.items()
                                             if k != "recipe_id"})
    if not payload and "steps" not in args:
        raise ToolError("Keine Änderung angegeben.")
    now = now_millis()
    upsert(conn, "recipes", {**recipe, **payload, "updatedAtEpochMillis": now})
    # Schritte nur ersetzen, wenn welche mitkommen - sonst wären sie weg,
    # sobald jemand nur die Temperatur ändert
    if "steps" in args:
        _write_steps(conn, recipe["uuid"], args.get("steps") or [], caller.user_id, now)
    return _recipe_result(conn, caller, recipe["uuid"])


# ------------------------------------------------------------ Beschreibung

def _id(desc: str) -> dict:
    return {"type": "string", "description": desc}


_RATING_5 = {"type": "integer", "minimum": 1, "maximum": 5}
_DEFECT = {"type": "integer", "minimum": 0, "maximum": 2,
           "description": "Defect for dial-in: 0 none, 1 some, 2 clearly"}

# Was aus dem Brew im Glas wurde. "milk" = mit Milch, ohne genauere Angabe.
_DRINK = {"type": "string", "enum": [d.lower() for d in db.DRINKS] + [""],
          "description": "What the brew became: cortado, piccolo, flat_white, cappuccino, "
                         "latte, iced_latte, milk (milk, unspecified), americano, "
                         "espresso_tonic. Empty = drunk straight. Milk drinks imply with_milk."}

BREW_PROPS: dict[str, Any] = {
    "bean_id": _id("Bean or tea id from get_overview"),
    "device_id": _id("Device id from get_overview (machine, V60, ...)"),
    "recipe_id": _id("Recipe id; missing dose/yield/temp/grind/pressure are taken from it"),
    "date": {"type": "string",
             "description": "When it was brewed, ISO 8601 local time, e.g. 2026-12-08T09:15. Default: now"},
    "dose_g": {"type": "number", "description": "Coffee/tea in, grams"},
    "yield_g": {"type": "number", "description": "Beverage out, grams (espresso) or water (filter)"},
    "time_s": {"type": "integer", "minimum": 0, "description": "Brew/shot time in seconds"},
    "timed_from": {"type": "string", "enum": ["pump", "first_drop"],
                   "description": "Espresso only: timer started at pump start or at first drops"},
    "water_temp_c": {"type": "number", "description": "Water/boiler temperature °C"},
    "grind": {"type": "string", "description": "Grinder setting as the user says it, e.g. '20' or '8.5'"},
    "pressure_bar": {"type": "number", "minimum": 0, "maximum": 20,
                     "description": "Pressure read from the gauge, bar"},
    "tds": {"type": "number", "description": "Measured TDS in %"},
    "with_milk": {"type": "boolean", "description": "Drunk with milk. Prefer drink when the user names it."},
    "drink": _DRINK,
    "milk_g": {"type": "number", "minimum": 0, "maximum": 1000,
               "description": "Milk added, grams (≈ ml). Only if the user says so."},
    "rating": {**_RATING_5, "description": "Overall verdict, stars 1-5"},
    "too_sour": _DEFECT,
    "too_bitter": _DEFECT,
    "strength": {"type": "integer", "minimum": -1, "maximum": 1,
                 "description": "Body/strength: -1 watery, 0 right, 1 too strong"},
    "acidity": {**_RATING_5, "description": "Acidity intensity 1-5 (not a defect)"},
    "sweetness": {**_RATING_5, "description": "Sweetness intensity 1-5"},
    "flavor_notes": {"type": "array", "items": {"type": "string", "enum": FLAVORS},
                     "description": "Flavor wheel categories the user tasted"},
    "notes": {"type": "string", "description": "Free text, in the user's words"},
    "dial_in": {"type": "boolean",
                "description": "Part of dialing in this bean on this device. Round counts up automatically"},
    "dial_in_round": {"type": "integer", "minimum": 1},
    "rinses": {"type": "integer", "minimum": 0, "maximum": 5,
               "description": "Tea: how often the leaves were rinsed before the first steep"},
    "infusions": {"type": "array", "maxItems": 30,
                  "description": "Tea gongfu session: every steep from the same leaves, in order. "
                                 "time_s is then the first steep. Replaces the whole list.",
                  "items": {"type": "object", "properties": {
                      "seconds": {"type": "integer", "minimum": 1},
                      "temp_c": {"type": "number"},
                      "note": {"type": "string", "maxLength": 200},
                      "verdict": {"type": "string", "enum": ["good", "bad"]},
                  }, "required": ["seconds"]}},
}

BEAN_PROPS: dict[str, Any] = {
    "name": {"type": "string"},
    "kind": {"type": "string", "enum": ["COFFEE", "TEA"], "description": "Default COFFEE"},
    "roaster": {"type": "string", "description": "Roaster, or for tea the vendor"},
    "origin": {"type": "string"},
    "variety": {"type": "string"},
    "process": {"type": "string", "enum": PROCESSES, "description": "Coffee only"},
    "roast_level": {"type": "string", "enum": ROASTS, "description": "Coffee only"},
    "roast_date": {"type": "string", "description": "Coffee roast date YYYY-MM-DD"},
    "harvest_date": {"type": "string", "description": "Tea harvest date YYYY-MM-DD"},
    "tea_type": {"type": "string", "enum": TEA_TYPES, "description": "Tea only"},
    "weight_g": {"type": "number", "description": "Bag size in grams, default 250"},
    "remaining_g": {"type": "number", "description": "Grams left; default = weight_g"},
    "price": {"type": "number"},
    "notes": {"type": "string", "description": "e.g. the roaster's tasting notes"},
    "archived": {"type": "boolean", "description": "Hide a finished bag"},
}

RECIPE_PROPS: dict[str, Any] = {
    "name": {"type": "string"},
    "device_id": _id("Device id from get_overview"),
    "dose_g": {"type": "number"},
    "target_yield_g": {"type": "number"},
    "water_temp_c": {"type": "number"},
    "grind": {"type": "string"},
    "pressure_bar": {"type": "number", "minimum": 0, "maximum": 20},
    "is_milk_drink": {"type": "boolean"},
    "drink": _DRINK,
    "favorite": {"type": "boolean"},
    "notes": {"type": "string"},
    "status": {"type": "string", "enum": ["", "idea", "discarded"],
               "description": "Catalog: idea = not tried yet, discarded = user dropped it, "
                              "empty = in use. Tried/proven follow from the brews."},
    "source": {"type": "string", "description": "Where the recipe comes from: URL or text"},
    "fits_process": {"type": "array", "items": {"type": "string", "enum": [p.lower() for p in PROCESSES]},
                     "description": "Bean processes it suits. Empty = any"},
    "fits_roast": {"type": "array", "items": {"type": "string", "enum":
                   ["light", "medium_light", "medium", "medium_dark", "dark"]},
                   "description": "Roast levels it suits. Empty = any"},
    "needs_pressure_profiling": {"type": "boolean",
                                 "description": "Only doable on a machine with pressure profiling"},
    "steps": {"type": "array", "description": "Replaces all steps",
              "items": {"type": "object", "properties": {
                  "time_s": {"type": "integer", "description": "Offset from start"},
                  "instruction": {"type": "string"},
                  "water_g": {"type": "number", "description": "Total water by this step"},
              }, "required": ["instruction"]}},
}


@dataclass
class Tool:
    name: str
    title: str
    description: str
    properties: dict
    required: list[str]
    handler: Callable[[sqlite3.Connection, Caller, dict], dict]
    writes: bool = False
    # Schreibt nur ins Ideen-Postfach - dafür reicht der Umfang "ideas"
    suggests: bool = False

    @property
    def changes_data(self) -> bool:
        return self.writes or self.suggests

    def describe(self) -> dict:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": {"type": "object", "properties": self.properties,
                            "required": self.required},
            "annotations": {
                "title": self.title,
                "readOnlyHint": not self.writes,
                "destructiveHint": False,
                "idempotentHint": not self.writes or self.name.startswith("update_"),
                "openWorldHint": False,
            },
        }


TOOLS: list[Tool] = [
    Tool("get_overview", "BrewLog overview",
         "Start here. Lists active beans/teas, devices and recipes with their ids, "
         "the user's timing setting and the 5 most recent brews.",
         {}, [], tool_get_overview),
    Tool("list_brews", "List brews",
         "Brews newest first, optionally for one bean and/or device.",
         {"bean_id": _id("Filter by bean id"), "device_id": _id("Filter by device id"),
          "since": {"type": "string", "description": "Only brews from this date on, YYYY-MM-DD"},
          "limit": {"type": "integer", "minimum": 1, "maximum": 100, "description": "Default 20"},
          "offset": {"type": "integer", "minimum": 0}},
         [], tool_list_brews),
    Tool("get_brew", "Get brew", "One brew with all details.",
         {"brew_id": _id("Brew id")}, ["brew_id"], tool_get_brew),
    Tool("list_beans", "List beans",
         "All beans/teas with full details (notes, price, bag size).",
         {"include_archived": {"type": "boolean"}}, [], tool_list_beans),
    Tool("list_recipes", "List recipes", "All recipes including their steps.",
         {}, [], tool_list_recipes),
    Tool("get_dialin_suggestion", "Dial-in suggestion",
         "Everything for helping the user dial in a bean on a device: the rounds of the "
         "running session (newest first), bean, device gear profile and grinder, and "
         "BrewLog's own rule-based suggestion. Use the gear profile: suggest only what the "
         "machine can do.",
         {"bean_id": _id("Bean id"), "device_id": _id("Device id"),
          "language": {"type": "string", "enum": ["de", "en"]}},
         ["bean_id", "device_id"], tool_get_dialin_suggestion),
    Tool("save_dialin_advice", "Save dial-in advice",
         "Store your advice for the next round in the running dial-in session, so the "
         "user sees it in BrewLog next to the machine. Only works if the user switched on "
         "the dial-in assistant in the app. Keep it short and concrete: what to change "
         "(grind, dose, yield, temperature step, pressure profile) and why. Replaces the "
         "previous advice of that session.",
         {"bean_id": _id("Bean id"), "device_id": _id("Device id"),
          "advice": {"type": "string", "maxLength": 600,
                     "description": "Plain text in the user's language, 1-4 sentences"}},
         ["bean_id", "device_id", "advice"], tool_save_dialin_advice, writes=True),
    Tool("log_brew", "Log a brew",
         "Save a new brew. Deducts the dose from the bean's remaining stock. "
         "Only pass what the user told you; the response says which values were "
         "filled in automatically.",
         BREW_PROPS, ["bean_id"], tool_log_brew, writes=True),
    Tool("update_brew", "Update a brew",
         "Change fields of an existing brew. Only the given fields change.",
         {"brew_id": _id("Brew id"), **BREW_PROPS}, ["brew_id"], tool_update_brew,
         writes=True),
    Tool("add_bean", "Add a bean or tea", "Add a new bag of coffee or tea.",
         BEAN_PROPS, ["name"], tool_add_bean, writes=True),
    Tool("update_bean", "Update a bean or tea",
         "Change fields of a bean/tea, e.g. remaining_g or archived. Only given fields change.",
         {"bean_id": _id("Bean id"), **BEAN_PROPS}, ["bean_id"], tool_update_bean,
         writes=True),
    Tool("add_recipe", "Add a recipe", "Save a new recipe.",
         RECIPE_PROPS, ["name"], tool_add_recipe, writes=True),
    Tool("suggest_recipe", "Suggest a recipe idea",
         "Put a recipe idea into the user's idea inbox. It shows up as 'new' on the bean of "
         "the day when it fits the bean and the gear. Check get_overview first: respect the "
         "machine's water_temp_options_c and pressure_profiling, and set device_id, "
         "fits_process / fits_roast and needs_pressure_profiling so it is only offered where "
         "it works. Always give source (URL or where it comes from) or notes (why it fits). "
         "Don't suggest what list_recipes already has.",
         {k: v for k, v in RECIPE_PROPS.items() if k not in ("status", "favorite")},
         ["name"], tool_suggest_recipe, suggests=True),
    Tool("update_recipe", "Update a recipe",
         "Change fields of a recipe. Steps are only replaced if 'steps' is given.",
         {"recipe_id": _id("Recipe id"), **RECIPE_PROPS}, ["recipe_id"],
         tool_update_recipe, writes=True),
]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}


# -------------------------------------------------------------- JSON-RPC

def _error(msg_id: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _result(msg_id: Any, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _visible_tools(caller: Caller) -> list[Tool]:
    return [t for t in TOOLS if _allowed(t, caller)]


def _allowed(tool: Tool, caller: Caller) -> bool:
    if tool.writes:
        return caller.can_write
    if tool.suggests:
        return caller.can_write or caller.can_suggest
    return True


def _call_tool(conn_factory, caller: Caller, params: dict) -> dict:
    name = params.get("name")
    args = params.get("arguments") or {}
    tool = TOOLS_BY_NAME.get(name)

    def fail(text: str) -> dict:
        # Werkzeugfehler gehören ins Ergebnis, nicht in den Protokollfehler:
        # nur so sieht das Modell sie und kann es neu versuchen.
        return {"content": [{"type": "text", "text": text}], "isError": True}

    if tool is None:
        return fail(f"Unbekanntes Werkzeug: {name}")
    if not isinstance(args, dict):
        return fail("arguments muss ein Objekt sein.")
    if not _allowed(tool, caller):
        return fail("Diese Verbindung darf nur lesen.")
    unknown = sorted(set(args) - set(tool.properties))
    if unknown:
        return fail("Unbekannte Felder: " + ", ".join(unknown))

    conn = conn_factory()
    try:
        if tool.changes_data:
            conn.execute("BEGIN")
            try:
                data = tool.handler(conn, caller, args)
            except Exception:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")
        else:
            data = tool.handler(conn, caller, args)
    except ToolError as exc:
        return fail(str(exc))
    except (TypeError, ValueError) as exc:
        return fail(f"Ungültige Angabe: {exc}")
    return {"content": [{"type": "text",
                         "text": json.dumps(data, ensure_ascii=False, default=str)}],
            "isError": False}


def handle_message(msg: Any, caller: Caller, conn_factory=db.get_connection) -> dict | None:
    """Eine JSON-RPC-Nachricht. None für Benachrichtigungen ohne Antwort."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request")
    method = msg.get("method")
    msg_id = msg.get("id")
    if "id" not in msg:
        return None          # Benachrichtigung, z. B. notifications/initialized
    params = msg.get("params") or {}

    if method == "initialize":
        requested = params.get("protocolVersion")
        version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        return _result(msg_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "title": "BrewLog",
                           "version": SERVER_VERSION},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(msg_id, {})
    if method == "tools/list":
        return _result(msg_id, {"tools": [t.describe() for t in _visible_tools(caller)]})
    if method == "tools/call":
        return _result(msg_id, _call_tool(conn_factory, caller, params))
    if method in ("resources/list", "prompts/list"):
        return _result(msg_id, {method.split("/")[0]: []})
    return _error(msg_id, -32601, f"Method not found: {method}")


def handle_body(body: Any, caller: Caller, conn_factory=db.get_connection
                ) -> Any | None:
    """Einzelne Nachricht oder (ältere Protokolle) eine Liste davon."""
    if isinstance(body, list):
        if not body:
            return _error(None, -32600, "Invalid Request")
        out = [r for r in (handle_message(m, caller, conn_factory) for m in body) if r]
        return out or None
    return handle_message(body, caller, conn_factory)
