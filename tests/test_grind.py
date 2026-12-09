"""Einheitliche Schreibweise des Mahlgrads.

    python3 tests/test_grind.py

Der Mahlgrad ist Freitext. Ohne Vereinheitlichung lagen "8,5" und "8.5"
nebeneinander in der Datenbank - dieselbe Einstellung, für jeden Vergleich
aber zwei Werte. Geprüft wird, was umgeschrieben wird und vor allem, was
nicht angefasst werden darf.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from brewlog.db import normalize_grind  # noqa: E402

failures: list[str] = []


def check(name: str, got: str, expected: str) -> None:
    ok = got == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {name:44} {got!r}")
    if not ok:
        failures.append(f"{name}: {got!r} statt {expected!r}")


print("\nKomma wird zum Punkt")
check("deutsche Zahlentastatur", normalize_grind("8,5"), "8.5")
check("schon mit Punkt", normalize_grind("8.5"), "8.5")
check("zweistellig", normalize_grind("15,5"), "15.5")
check("mehrere Stellen (Klickzählung)", normalize_grind("1,2,3"), "1.2.3")

print("\nLeerraum")
check("außen gestutzt", normalize_grind("  22  "), "22")
check("innen zusammengefasst", normalize_grind("8,5   fein"), "8.5 fein")

print("\nBleibt, wie es ist")
check("Wort", normalize_grind("Fein"), "Fein")
check("Plus trägt Bedeutung", normalize_grind("12+"), "12+")
check("Bindestrich", normalize_grind("Mittel-Fein"), "Mittel-Fein")
check("Komma vor Leerzeichen ist kein Dezimalkomma", normalize_grind("12, fein"), "12, fein")

print("\nLeere Werte")
check("leer", normalize_grind(""), "")
check("None aus älteren Datensätzen", normalize_grind(None), "")

print()
if failures:
    print(f"FEHLGESCHLAGEN: {len(failures)}")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print("Alle Prüfungen bestanden.")
