"""Gear-Profil: Normalisierung der Eingaben und Ausgabe über den Connector.

    python3 tests/test_gear.py
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "gear.db")

from brewlog import db, mcp  # noqa: E402
from brewlog.gear import normalize as _normalize_gear  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"  {'OK  ' if condition else 'FAIL'} {name} {detail if not condition else ''}")
    if not condition:
        failures.append(name)


def main() -> None:
    db.init_db()
    cols = db.columns("devices")
    check("Spalten angelegt", all(c in cols for c in ("model", "tempOptions", "pressureProfiling", "details")))

    row = _normalize_gear({"tempOptions": "96, 92 °C; 94,  abc, 5", "pressureProfiling": "ja",
                           "model": "  Lelit Mara X  "})
    check("Temperaturen sortiert, Unsinn verworfen", row["tempOptions"] == "92,94,96", row["tempOptions"])
    check("Druckprofil als 0/1", row["pressureProfiling"] == 1)
    check("Modell getrimmt", row["model"] == "Lelit Mara X")
    check("Liste geht auch", _normalize_gear({"tempOptions": [93.5, 95]})["tempOptions"] == "93.5,95")
    check("leer bleibt leer", _normalize_gear({"tempOptions": ""})["tempOptions"] == "")
    check("fehlende Felder bleiben unberührt", _normalize_gear({"name": "x"}) == {"name": "x"})

    machine = mcp._device_out({"uuid": "m", "name": "Siebträger", "category": "ESPRESSO",
                               "defaultRatio": 2, "model": "Mara X", "tempOptions": "92,94,96",
                               "pressureProfiling": 1, "details": "IMS-Körbe"})
    check("Connector: Stufen als Zahlen", machine.get("water_temp_options_c") == [92.0, 94.0, 96.0], str(machine))
    check("Connector: Druckprofil", machine.get("pressure_profiling") is True)
    check("Connector: Modell und Details", machine.get("model") == "Mara X" and machine.get("details") == "IMS-Körbe")

    plain = mcp._device_out({"uuid": "v", "name": "V60", "category": "POUR_OVER", "defaultRatio": 16})
    check("Connector: ohne Gear keine leeren Felder",
          set(plain) == {"id", "name", "kind", "category", "default_ratio"}, str(plain))

    grinder = mcp._device_out({"uuid": "g", "name": "Mühle", "category": "GRINDER", "defaultRatio": 16,
                               "tempOptions": "93", "pressureProfiling": 1, "details": "8,5 pro Umdrehung"})
    check("Connector: Mühle ohne Ratio/Temperatur/Druck",
          "default_ratio" not in grinder and "water_temp_options_c" not in grinder
          and "pressure_profiling" not in grinder and grinder.get("details") == "8,5 pro Umdrehung", str(grinder))

    print()
    if failures:
        print(f"{len(failures)} fehlgeschlagen: {', '.join(failures)}")
        sys.exit(1)
    print("Alle Gear-Tests bestanden.")


if __name__ == "__main__":
    main()
