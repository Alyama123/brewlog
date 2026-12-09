"""Auswertungen für die Statistik-Seite.

Frei von FastAPI, damit sie sich ohne Server prüfen lassen. Gemittelt wird
überall nur über Werte, die tatsächlich eingetragen wurden - ein leeres
Feld ist keine Null.
"""

from __future__ import annotations


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def flavors_by_bean(brews: list[dict], bean_names: dict[str, str]) -> list[dict]:
    """Je Bohne: wie oft welches Aroma angekreuzt wurde, dazu Säure und Süße.

    Das ist die Vergleichsansicht für helle Kaffees - nebeneinander sieht man,
    welche Bohne nach Beeren und welche nach Zitrus schmeckt. Gemittelt wird
    nur über Brews, in denen der Wert tatsächlich beurteilt wurde; ein leeres
    Feld ist keine Null.
    """
    groups: dict[str, dict] = {}
    for b in brews:
        name = bean_names.get(b.get("beanUuid"))
        if not name:
            continue
        notes = [k for k in (b.get("flavorNotes") or "").split(",") if k]
        acid, sweet = b.get("acidity"), b.get("sweetness")
        if not notes and acid is None and sweet is None:
            continue
        g = groups.setdefault(name, {"name": name, "brews": 0, "notes": {},
                                     "acidity": [], "sweetness": []})
        g["brews"] += 1
        for k in notes:
            g["notes"][k] = g["notes"].get(k, 0) + 1
        if acid is not None:
            g["acidity"].append(acid)
        if sweet is not None:
            g["sweetness"].append(sweet)

    return sorted(
        ({
            "name": g["name"],
            "brews": g["brews"],
            "notes": sorted(({"key": k, "count": n} for k, n in g["notes"].items()),
                            key=lambda x: -x["count"]),
            "acidity": _mean(g["acidity"]),
            "sweetness": _mean(g["sweetness"]),
        } for g in groups.values()),
        key=lambda g: -g["brews"],
    )


def pressure_by_bean(brews: list[dict], bean_names: dict[str, str]) -> list[dict]:
    """Je Bohne: wie die Brews bei welchem Druck bewertet wurden.

    Auf halbe bar gerundet - genauer lässt sich ein Zeigermanometer während
    des Shots ohnehin nicht ablesen, und 5,9 neben 6,1 wären zwei Zeilen
    für dieselbe Einstellung. Nur Brews mit notiertem Druck zählen.
    """
    groups: dict[str, dict[float, list[dict]]] = {}
    for b in brews:
        name = bean_names.get(b.get("beanUuid"))
        bar = b.get("pressureBar")
        if not name or bar is None:
            continue
        step = round(float(bar) * 2) / 2
        groups.setdefault(name, {}).setdefault(step, []).append(b)

    result = []
    for name, steps in groups.items():
        rows = [{
            "bar": bar,
            "count": len(items),
            "rating": _mean([i["rating"] for i in items]),
            "sweetness": _mean([i["sweetness"] for i in items
                                if i.get("sweetness") is not None]),
        } for bar, items in sorted(steps.items())]
        result.append({"name": name, "brews": sum(r["count"] for r in rows),
                       "steps": rows})
    return sorted(result, key=lambda g: -g["brews"])


def milk_by_bean(brews: list[dict], bean_names: dict[str, str]) -> list[dict]:
    """Je Bohne: Bewertung pur gegen mit Milch.

    Nur Bohnen, die mindestens einmal mit Milch getrunken wurden - für alle
    anderen gäbe es nichts zu vergleichen.
    """
    groups: dict[str, dict[str, list[int]]] = {}
    for b in brews:
        name = bean_names.get(b.get("beanUuid"))
        if not name:
            continue
        side = "milk" if b.get("withMilk") else "straight"
        groups.setdefault(name, {"milk": [], "straight": []})[side].append(b["rating"])

    return sorted(
        ({
            "name": name,
            "straight": {"count": len(g["straight"]), "rating": _mean(g["straight"])},
            "milk": {"count": len(g["milk"]), "rating": _mean(g["milk"])},
        } for name, g in groups.items() if g["milk"]),
        key=lambda g: -(g["milk"]["count"] + g["straight"]["count"]),
    )
