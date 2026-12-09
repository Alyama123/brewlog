"""Prüft die überarbeitete Dial-In-Logik des Servers.

    python3 tests/test_dialin.py

Die Android-App nutzt noch die erste Fassung und wird gegen dialin-cases.json
geprüft. Solange sie nicht nachgezogen ist, können App und Web-UI bei sauren
Bezügen mit langer Durchlaufzeit unterschiedliche Empfehlungen geben.
"""

from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from brewlog.dialin import suggest  # noqa: E402

CASES = os.path.join(HERE, "..", "docs", "dialin-cases-v2.json")


def main() -> None:
    with open(CASES, encoding="utf-8") as fh:
        data = json.load(fh)

    failures: list[str] = []
    for case in data["cases"]:
        result = suggest(case["brew"], case["deviceCategory"])
        problems = []
        for key, expected in case["expect"].items():
            actual = result.get(key)
            if isinstance(expected, float) or isinstance(actual, float):
                same = abs(float(actual) - float(expected)) < 1e-9
            else:
                same = actual == expected
            if not same:
                problems.append(f"{key}: erwartet {expected!r}, war {actual!r}")

        if problems:
            failures.append(case["name"])
            print(f"  FAIL {case['name']}")
            for p in problems:
                print(f"        {p}")
        else:
            print(f"  OK   {case['name']}")

    # Die Entscheidung darf nicht von der Sprache abhängen - nur der Text.
    print("\nEnglisch trifft dieselben Entscheidungen:")
    decision_keys = ("grindDirection", "flowPhase", "isDialedIn",
                     "suggestedDoseGrams", "suggestedYieldGrams",
                     "suggestedTimeSeconds", "suggestedTempCelsius")
    for case in data["cases"]:
        de = suggest(case["brew"], case["deviceCategory"], lang="de")
        en = suggest(case["brew"], case["deviceCategory"], lang="en")

        same_decision = all(de[k] == en[k] for k in decision_keys)
        translated = de["title"] != en["title"] or de["title"] == "Dialed in! 🎯"
        same_count = len(de["bullets"]) == len(en["bullets"])

        problems = []
        if not same_decision:
            problems.append("Entscheidung weicht ab")
        if not translated:
            problems.append(f"Titel nicht übersetzt: {de['title']!r}")
        if not same_count:
            problems.append("unterschiedlich viele Hinweise")

        if problems:
            failures.append(case["name"] + " (en)")
            print(f"  FAIL {case['name']}: {', '.join(problems)}")
        else:
            print(f"  OK   {case['name']}")

    # Unbekannte oder regionale Sprachkennungen dürfen nicht umfallen
    print("\nSprachkennungen:")
    for tag, expect_en in [("en-GB", True), ("de-DE", False), ("fr", False), (None, False)]:
        r = suggest(data["cases"][1]["brew"], "ESPRESSO", lang=tag)
        is_en = r["title"].startswith("Too sour")
        ok = is_en == expect_en
        if not ok:
            failures.append(f"Sprachkennung {tag}")
        print(f"  {'OK  ' if ok else 'FAIL'} {tag!r:8} -> {r['title']!r}")

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print(f"Alle {len(data['cases'])} Fälle bestanden, in beiden Sprachen.")


if __name__ == "__main__":
    main()
