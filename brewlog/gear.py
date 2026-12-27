"""Gear-Profil der Geräte: Eingaben in eine feste Form bringen.

Liegt außerhalb von main.py, damit Tests und der Connector es ohne FastAPI
benutzen können.
"""

from __future__ import annotations


def normalize(row: dict) -> dict:
    """Gear-Felder in eine feste Form bringen, egal wie sie eingetippt wurden."""
    if "tempOptions" in row:
        raw = row.get("tempOptions")
        parts = raw if isinstance(raw, list) else str(raw or "").replace(";", ",").split(",")
        temps = set()
        for part in parts:
            try:
                value = float(str(part).strip().replace(",", ".").rstrip("°C ").strip())
            except ValueError:
                continue
            if 40 <= value <= 100:
                temps.add(value)
        row["tempOptions"] = ",".join(f"{t:g}" for t in sorted(temps))
    if "pressureProfiling" in row:
        row["pressureProfiling"] = 1 if row.get("pressureProfiling") else 0
    if "volumeMl" in row:
        from .tea import normalize_volume
        row["volumeMl"] = normalize_volume(row.get("volumeMl"))
    for key in ("model", "details"):
        if key in row:
            row[key] = str(row.get(key) or "").strip()
    return row
