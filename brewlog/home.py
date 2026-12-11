"""Daten für die Startseite.

Alles in einem Aufruf statt vier einzelnen – die Startseite ist das Erste, was
nach dem Öffnen erscheint, und soll nicht nacheinander zusammenlaufen.

Die Auswahl der "Bohne des Tages" ist bewusst eine schlichte Rangfolge und kein
Geschmacksmodell: Was leer ist, kommt nicht in Frage; was gerade im besten
Fenster liegt, kommt zuerst; bei Gleichstand entscheidet die bisherige
Bewertung. Der Grund wird als Schlüssel zurückgegeben, damit die Oberfläche ihn
in der eingestellten Sprache formulieren kann.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

# Frischestufen je Art. Muss mit der Frischeanzeige in web/app.js
# übereinstimmen - die Liste steht dort noch einmal, weil die Bohnenliste im
# Browser gerechnet wird und nicht für jede Zeile den Server fragt.
#
# Kaffee altert schnell und einsinnig: erst entgasen, dann ein kurzes Fenster,
# dann bergab. Tee ist das Gegenteil - je nach Sorte Monate bis Jahre, und
# Pu-Erh sowie gelagerter Weißtee werden mit den Jahren *besser*. Deshalb hat
# jede Art neben ihren Stufen auch eine eigene Aussage für "darüber hinaus":
# beim Kaffee "abgestanden", beim Pu-Erh "reift".
#
# Zahlen nach der gängigen Lagerempfehlung: Grüntee binnen sechs Monaten,
# haltbar bis etwa anderthalb Jahre; Oolong je nach Oxidation ein bis zwei
# Jahre; Schwarztee rund drei; Pu-Erh über Jahrzehnte.
#
#   Art: ([(Grenze in Tagen, Grund, Rang), ...], (Grund danach, Rang danach))
FRESHNESS: dict[str, tuple[list[tuple[int, str, int]], tuple[str, int]]] = {
    "COFFEE": ([(5, "degassing", 2), (21, "optimal", 0),
                (42, "good", 1), (56, "fading", 4)], ("stale", 6)),
    "GREEN":  ([(180, "optimal", 0), (540, "good", 1),
                (1095, "fading", 4)], ("stale", 6)),
    "YELLOW": ([(180, "optimal", 0), (540, "good", 1),
                (1095, "fading", 4)], ("stale", 6)),
    "HERBAL": ([(180, "optimal", 0), (365, "good", 1),
                (730, "fading", 4)], ("stale", 6)),
    "WHITE":  ([(365, "optimal", 0), (1095, "good", 1)], ("aged", 1)),
    "OOLONG": ([(365, "optimal", 0), (730, "good", 1),
                (1095, "fading", 4)], ("stale", 6)),
    "BLACK":  ([(730, "optimal", 0), (1095, "good", 1),
                (1460, "fading", 4)], ("stale", 6)),
    # Altert absichtlich; ein Datum weit in der Vergangenheit ist hier ein
    # Vorzug und kein Mangel.
    "PUERH":  ([], ("aging", 1)),
    # Tee ohne angegebene Sorte: mittlerer Weg zwischen Grün und Schwarz
    "TEA":    ([(365, "optimal", 0), (730, "good", 1),
                (1095, "fading", 4)], ("stale", 6)),
}


def _days_since_roast(roast_day: int | None) -> int | None:
    if not roast_day:
        return None
    return int(time.time() // 86400) - int(roast_day)


def freshness_key(kind: str | None, tea_type: str | None) -> str:
    """Welche Frischekurve für diesen Eintrag gilt."""
    if (kind or "COFFEE") != "TEA":
        return "COFFEE"
    return tea_type if tea_type in FRESHNESS else "TEA"


def freshness_rank(days: int | None, kind: str | None = "COFFEE",
                   tea_type: str | None = None) -> tuple[int, str]:
    """Kleinere Zahl ist besser. Gibt zusätzlich den Grund zurück."""
    if days is None:
        return 3, "noRoastDate"
    if days < 0:
        return 5, "future"
    stages, beyond = FRESHNESS[freshness_key(kind, tea_type)]
    for limit, reason, rank in stages:
        if days <= limit:
            return rank, reason
    reason, rank = beyond
    return rank, reason


# Worauf man Lust hat. Leer = keine Vorgabe, dann zählt nur die Frische.
MODES = ("straight", "milk", "surprise")
PROVEN_MIN_RATING = 4


def proven_brew(conn: sqlite3.Connection, owner_id: int, bean_uuid: str,
                milk: bool | None = None) -> dict | None:
    """Der beste bisherige Brew einer Bohne: höchste Bewertung, bei Gleichstand
    der jüngste. Mit `milk` nur Brews mit bzw. ohne Milch. Erst ab vier
    Sternen - ein mittelmäßiger Brew ist keine Empfehlung."""
    extra, params = "", [owner_id, bean_uuid, PROVEN_MIN_RATING]
    if milk is not None:
        extra = "AND b.withMilk = ? "
        params.append(1 if milk else 0)
    row = conn.execute(
        "SELECT b.*, d.name AS deviceName, r.name AS recipeName FROM brews b "
        "LEFT JOIN devices d ON d.uuid = b.deviceUuid AND d.isDeleted = 0 "
        "LEFT JOIN recipes r ON r.uuid = b.recipeUuid AND r.isDeleted = 0 "
        "WHERE b.ownerId = ? AND b.beanUuid = ? AND b.isDeleted = 0 AND b.rating >= ? "
        f"{extra}ORDER BY b.rating DESC, b.dateEpochMillis DESC LIMIT 1",
        params,
    ).fetchone()
    if row is None:
        return None
    keep = ("uuid", "dateEpochMillis", "rating", "deviceUuid", "deviceName", "recipeUuid",
            "recipeName", "doseGrams", "yieldGrams", "brewTimeSeconds", "waterTempCelsius",
            "grindSetting", "pressureBar", "timedFrom", "withMilk", "drink", "milkGrams")
    return {k: row[k] for k in keep}


def recipe_usage(conn: sqlite3.Connection, owner_id: int) -> dict[str, tuple[int, int | None]]:
    """Je Rezept: wie oft gebrüht und die beste Bewertung."""
    return {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT recipeUuid, COUNT(*), MAX(NULLIF(rating, 0)) FROM brews "
        "WHERE ownerId = ? AND isDeleted = 0 AND recipeUuid IS NOT NULL "
        "GROUP BY recipeUuid", (owner_id,))}


def catalog_state(recipe: dict, count: int, best: int | None) -> str:
    """idea, tried, proven oder discarded - verworfen ist eine Entscheidung,
    der Rest folgt aus den Brews."""
    if recipe.get("status") == "DISCARDED":
        return "discarded"
    if (best or 0) >= PROVEN_MIN_RATING:
        return "proven"
    if count:
        return "tried"
    return "idea" if recipe.get("status") == "IDEA" else "new"


def _temp_possible(temp, options: str) -> bool:
    """Ob eine Rezepttemperatur an einer Maschine mit festen Stufen geht.
    Ein Grad Spielraum; ohne Stufen-Angabe ist alles möglich."""
    steps = [float(x) for x in (options or "").split(",") if x.strip()]
    return not steps or temp is None or any(abs(float(temp) - s) <= 1 for s in steps)


def new_idea(conn: sqlite3.Connection, owner_id: int, bean: dict,
             mode: str | None = None) -> dict | None:
    """Ein Rezept aus dem Katalog, das mit dieser Bohne noch nie lief, zu ihr
    passt und mit der eigenen Ausrüstung machbar ist. Ideen zuerst, dann
    Rezepte, die nur mit anderen Bohnen liefen."""
    devices = {r["uuid"]: dict(r) for r in conn.execute(
        "SELECT uuid, name, tempOptions, pressureProfiling FROM devices "
        "WHERE ownerId = ? AND isDeleted = 0", (owner_id,))}
    used = {r[0] for r in conn.execute(
        "SELECT DISTINCT recipeUuid FROM brews WHERE ownerId = ? AND beanUuid = ? "
        "AND isDeleted = 0 AND recipeUuid IS NOT NULL", (owner_id, bean["uuid"]))}
    tried_any = {r[0] for r in conn.execute(
        "SELECT DISTINCT recipeUuid FROM brews WHERE ownerId = ? AND isDeleted = 0 "
        "AND recipeUuid IS NOT NULL", (owner_id,))}
    process, roast = bean.get("process") or "", bean.get("roastLevel") or ""
    from .db import MILK_DRINKS

    candidates = []
    for r in conn.execute(
            "SELECT * FROM recipes WHERE ownerId = ? AND isDeleted = 0 "
            "AND status != 'DISCARDED'", (owner_id,)):
        r = dict(r)
        if r["uuid"] in used:
            continue
        fits_p = [x for x in (r.get("fitsProcess") or "").split(",") if x]
        fits_r = [x for x in (r.get("fitsRoast") or "").split(",") if x]
        if (fits_p and process not in fits_p) or (fits_r and roast not in fits_r):
            continue
        milk = bool(r.get("isMilkDrink")) or (r.get("drink") or "") in MILK_DRINKS
        if (mode == "milk" and not milk) or (mode == "straight" and milk):
            continue
        device = devices.get(r.get("deviceUuid"))
        if r.get("deviceUuid") and device is None:
            continue
        if device and r.get("needsProfiling") and not device.get("pressureProfiling"):
            continue
        if device and not _temp_possible(r.get("waterTempCelsius"), device.get("tempOptions")):
            continue
        is_idea = r.get("status") == "IDEA" and r["uuid"] not in tried_any
        # Je genauer die Passung angegeben ist, desto eher gemeint
        specific = bool(fits_p) + bool(fits_r)
        candidates.append(((not is_idea, -specific, -(r.get("createdAtEpochMillis") or 0)),
                           r, device, is_idea))
    if not candidates:
        return None
    _, r, device, is_idea = sorted(candidates, key=lambda c: c[0])[0]
    keep = ("uuid", "name", "deviceUuid", "doseGrams", "targetYieldGrams", "waterTempCelsius",
            "grindSetting", "pressureBar", "drink", "isMilkDrink", "source", "suggestedBy",
            "fitsProcess", "fitsRoast")
    out = {k: r.get(k) for k in keep}
    out["deviceName"] = device["name"] if device else None
    out["isIdea"] = is_idea
    return out


def _fit(bean: dict, mode: str, has_proven: bool) -> int:
    """Wie gut eine Bohne zur Lust passt: 2 = schon bewährt, 1 = passt vom
    Profil, 0 = eher nicht. Bewusst grob - mehr gibt die Bohne nicht her."""
    if has_proven:
        return 2
    roast = bean.get("roastLevel") or "MEDIUM"
    if mode == "milk":
        # Helle Röstungen gehen in viel Milch unter
        return 0 if roast == "LIGHT" else 1
    if mode == "straight":
        return 1 if roast in ("LIGHT", "MEDIUM") else 0
    return 1


def bean_of_the_day(conn: sqlite3.Connection, owner_id: int,
                    mode: str | None = None) -> dict | None:
    """Die Bohne, zu der heute am ehesten zu greifen ist - auf Wunsch passend
    zur Lust ("straight", "milk", "surprise") - samt dem besten Brew mit ihr."""
    mode = mode if mode in MODES else None
    beans = [dict(r) for r in conn.execute(
        "SELECT * FROM beans WHERE ownerId = ? AND isDeleted = 0 "
        "AND isArchived = 0 AND remainingGrams > 0",
        (owner_id,),
    )]
    if mode:
        # Pur oder mit Milch ist eine Frage für Kaffee
        beans = [b for b in beans if (b.get("kind") or "COFFEE") == "COFFEE"]
    if not beans:
        return None

    ratings = {
        r["beanUuid"]: (r["avg"], r["n"])
        for r in conn.execute(
            "SELECT beanUuid, AVG(rating) AS avg, COUNT(*) AS n FROM brews "
            "WHERE ownerId = ? AND isDeleted = 0 AND beanUuid IS NOT NULL "
            "GROUP BY beanUuid",
            (owner_id,),
        )
    }

    milk = {"milk": True, "straight": False}.get(mode or "")
    proven = {b["uuid"]: proven_brew(conn, owner_id, b["uuid"], milk) for b in beans}
    last_brewed = {
        r["beanUuid"]: r["last"]
        for r in conn.execute(
            "SELECT beanUuid, MAX(dateEpochMillis) AS last FROM brews "
            "WHERE ownerId = ? AND isDeleted = 0 AND beanUuid IS NOT NULL "
            "GROUP BY beanUuid", (owner_id,))
    }

    def sort_key(b: dict):
        days = _days_since_roast(b["roastDateEpochDay"])
        rank, _ = freshness_rank(days, b.get("kind"), b.get("teaType"))
        avg, _n = ratings.get(b["uuid"], (0, 0))
        if mode is None:
            # Rang aufsteigend, dann bessere Bewertung, dann mehr Vorrat
            return (rank, -(avg or 0), -float(b["remainingGrams"]))
        # Mit Lust: nur Abgestandenes kommt bloß zum Zug, wenn nichts anderes
        # da ist. Verblassend ist noch gut trinkbar - helle Röstungen laufen
        # nach sechs Wochen oft noch mit fünf Sternen. Darunter entscheidet
        # die Passung vor der Frische.
        past_best = rank >= 6
        if mode == "surprise":
            # Die Bohne, die am längsten nicht dran war
            return (past_best, last_brewed.get(b["uuid"]) or 0, rank)
        return (past_best, -_fit(b, mode, proven[b["uuid"]] is not None), rank,
                -(avg or 0), -float(b["remainingGrams"]))

    best = sorted(beans, key=sort_key)[0]
    days = _days_since_roast(best["roastDateEpochDay"])
    _, reason = freshness_rank(days, best.get("kind"), best.get("teaType"))
    avg, n = ratings.get(best["uuid"], (None, 0))

    best_brew = proven[best["uuid"]]
    fallback = False
    if best_brew is None and milk is not None:
        # Mit dieser Bohne noch nichts Bewährtes in der gewünschten Art: der
        # beste Brew überhaupt ist dann der Ausgangspunkt.
        best_brew = proven_brew(conn, owner_id, best["uuid"])
        fallback = best_brew is not None

    return {
        "bean": best,
        "daysSinceRoast": days,
        "reason": reason,
        "averageRating": round(avg, 1) if avg else None,
        "brewCount": n,
        "mode": mode,
        "proven": best_brew,
        "provenFallback": fallback,
        # Tee hat (noch) keine Rezept-Passung
        "newIdea": new_idea(conn, owner_id, best, mode)
        if (best.get("kind") or "COFFEE") == "COFFEE" else None,
    }


def summary(conn: sqlite3.Connection, owner_id: int) -> dict[str, Any]:
    """Zahlen und Anknüpfpunkte für die Startseite."""
    brew_count = conn.execute(
        "SELECT COUNT(*) FROM brews WHERE ownerId = ? AND isDeleted = 0", (owner_id,)
    ).fetchone()[0]
    # Getrennt nach Art, damit die Startseite "Bohnen" oder "Tee" beschriften
    # kann - und beides zeigt, wer beides führt.
    by_kind = {
        (r["kind"] or "COFFEE"): r["n"]
        for r in conn.execute(
            "SELECT kind, COUNT(*) AS n FROM beans WHERE ownerId = ? "
            "AND isDeleted = 0 AND isArchived = 0 GROUP BY kind", (owner_id,)
        )
    }
    coffee_count = by_kind.get("COFFEE", 0)
    tea_count = by_kind.get("TEA", 0)
    bean_count = coffee_count + tea_count

    # Brews der letzten sieben Tage - sagt mehr als die Gesamtzahl
    week_ago = int(time.time() * 1000) - 7 * 86_400_000
    recent = conn.execute(
        "SELECT COUNT(*) FROM brews WHERE ownerId = ? AND isDeleted = 0 "
        "AND dateEpochMillis > ?", (owner_id, week_ago),
    ).fetchone()[0]

    last = conn.execute(
        "SELECT * FROM brews WHERE ownerId = ? AND isDeleted = 0 "
        "ORDER BY dateEpochMillis DESC LIMIT 1", (owner_id,),
    ).fetchone()

    return {
        "brewCount": brew_count,
        "beanCount": bean_count,
        "coffeeCount": coffee_count,
        "teaCount": tea_count,
        "brewsThisWeek": recent,
        "lastBrewAtEpochMillis": dict(last)["dateEpochMillis"] if last else None,
    }


def recent_brews(conn: sqlite3.Connection, owner_id: int,
                 limit: int = 5) -> list[dict]:
    """Die zuletzt gebrühten Kaffees, samt Namen von Bohne und Gerät.

    Gelöschte Bohnen und Geräte lassen nur ihre Namen fehlen - der Brew selbst
    bleibt sichtbar, denn getrunken wurde er trotzdem.

    Die Namen werden hier nachgeschlagen statt per JOIN: ein LEFT JOIN über
    zwei Tabellen mit gleichnamiger Spalte "name" bräuchte Aliasse in jeder
    Zeile, und bei fünf Zeilen ist der Unterschied nicht messbar.
    """
    rows = conn.execute(
        "SELECT * FROM brews WHERE ownerId = ? AND isDeleted = 0 "
        "ORDER BY dateEpochMillis DESC LIMIT ?", (owner_id, limit),
    ).fetchall()

    def name_of(table: str, uuid: str | None) -> str | None:
        if not uuid:
            return None
        found = conn.execute(
            f"SELECT name FROM {table} WHERE uuid = ? AND isDeleted = 0", (uuid,)
        ).fetchone()
        return found["name"] if found else None

    brews = []
    for row in rows:
        brew = dict(row)
        brew["beanName"] = name_of("beans", brew["beanUuid"])
        brew["deviceName"] = name_of("devices", brew["deviceUuid"])
        brews.append(brew)
    return brews


def open_dialin(conn: sqlite3.Connection, owner_id: int) -> dict | None:
    """Die zuletzt begonnene Dial-In-Sitzung.

    Auch eine bereits abgeschlossene taucht hier auf - "Dialed in!" ist eine
    nützliche Rückmeldung, und die Parameter lassen sich erneut brühen. Ob sie
    abgeschlossen ist, entscheidet erst die Empfehlung, die der Aufrufer dazu
    berechnet.

    Zeigt nichts an, wenn Bohne oder Gerät inzwischen gelöscht wurden - eine
    Sitzung ohne ihre Teile lässt sich nicht fortsetzen.
    """
    # Von Hand abgeschlossene Sitzungen (dialInDone am jüngsten Brew der
    # Kombination) zählen nicht mehr - dann rückt die nächste offene nach.
    rows = conn.execute(
        "SELECT * FROM brews WHERE ownerId = ? AND isDeleted = 0 AND isDialIn = 1 "
        "AND beanUuid IS NOT NULL AND deviceUuid IS NOT NULL "
        "ORDER BY dateEpochMillis DESC LIMIT 200",
        (owner_id,),
    ).fetchall()
    seen: set[tuple[str, str]] = set()
    row = None
    for candidate in rows:
        key = (candidate["beanUuid"], candidate["deviceUuid"])
        if key in seen:
            continue
        seen.add(key)
        if not candidate["dialInDone"]:
            row = candidate
            break
    if row is None:
        return None

    brew = dict(row)
    bean = conn.execute(
        "SELECT name FROM beans WHERE uuid = ? AND isDeleted = 0", (brew["beanUuid"],)
    ).fetchone()
    device = conn.execute(
        "SELECT name, category, kind FROM devices WHERE uuid = ? AND isDeleted = 0",
        (brew["deviceUuid"],),
    ).fetchone()
    if bean is None or device is None:
        return None
    # Dial-In rechnet vorerst nur Kaffee - eine Empfehlung über Mahlgrad und
    # Ratio ginge beim Tee ins Leere.
    if (device["kind"] or "COFFEE") == "TEA":
        return None

    return {
        "beanUuid": brew["beanUuid"],
        "beanName": bean["name"],
        "deviceUuid": brew["deviceUuid"],
        "deviceName": device["name"],
        "round": brew["dialInRound"],
        "lastBrew": brew,
        "deviceCategory": device["category"],
    }
