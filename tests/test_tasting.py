"""Geschmacksbeschreibung: Aromen und Bewertungen.

    python3 tests/test_tasting.py

Die Aromen kommen als kommagetrennte Schlüssel von mehreren Clients. Damit
zwei Brews mit denselben Aromen auch denselben Text tragen, werden sie beim
Speichern sortiert, entdoppelt und auf bekannte Schlüssel beschränkt.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brewlog.db import _normalize_row, _rating_or_none, normalize_flavor_notes  # noqa: E402

failures: list[str] = []


def check(name: str, got, expected) -> None:
    ok = got == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {name:46} {got!r}")
    if not ok:
        failures.append(f"{name}: {got!r} statt {expected!r}")


print("\nAromen")
check("feste Reihenfolge", normalize_flavor_notes("CITRUS,BERRY"), "BERRY,CITRUS")
check("Doppelte fallen weg", normalize_flavor_notes("BERRY,BERRY"), "BERRY")
check("Unbekanntes fällt weg", normalize_flavor_notes("BERRY,KATZE"), "BERRY")
check("Kleinschreibung und Leerraum", normalize_flavor_notes(" berry , citrus "), "BERRY,CITRUS")
check("als Liste", normalize_flavor_notes(["FLORAL", "BERRY"]), "BERRY,FLORAL")
check("leer", normalize_flavor_notes(""), "")
check("None", normalize_flavor_notes(None), "")

print("\nBewertungen")
check("im Bereich", _rating_or_none(3, 1, 5), 3)
check("darüber wird begrenzt", _rating_or_none(9, 1, 5), 5)
check("darunter wird begrenzt", _rating_or_none(0, 1, 5), 1)
check("leerer Text ist nicht beurteilt", _rating_or_none("", 1, 5), None)
check("None ist nicht beurteilt", _rating_or_none(None, 1, 5), None)
check("Unsinn ist nicht beurteilt", _rating_or_none("viel", 1, 5), None)
check("Text mit Zahl", _rating_or_none("4", 1, 5), 4)

print("\nZeile beim Speichern")
row = _normalize_row({"strength": None, "acidity": "4", "sweetness": "",
                      "flavorNotes": "citrus,berry"})
check("Stärke bleibt leer", row["strength"], None)
check("Säure wird Zahl", row["acidity"], 4)
check("Süße bleibt leer", row["sweetness"], None)
check("Aromen vereinheitlicht", row["flavorNotes"], "BERRY,CITRUS")
check("0 bei Stärke heißt passt, nicht leer", _normalize_row({"strength": 0})["strength"], 0)
check("fehlende Felder bleiben weg", "acidity" in _normalize_row({"rating": 4}), False)

print()
if failures:
    print(f"FEHLGESCHLAGEN: {len(failures)}")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("Alle Prüfungen bestanden.")
