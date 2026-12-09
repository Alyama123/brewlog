"""Zusammenführen der Änderungen von App und Server.

Bewusst frei von FastAPI-Abhängigkeiten, damit die Konfliktauflösung isoliert
getestet werden kann - sie ist der Teil, in dem Datenverlust entstehen könnte.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from . import db
from .db import TABLE_ORDER, changed_since, get_row_state, now_millis, upsert

# Schlüssel im JSON-Payload -> Tabellenname
PAYLOAD_TABLES = {
    "devices": "devices",
    "beans": "beans",
    "recipes": "recipes",
    "recipeSteps": "recipe_steps",
    "brews": "brews",
}
TABLE_TO_PAYLOAD = {v: k for k, v in PAYLOAD_TABLES.items()}


def collect_changes(conn: sqlite3.Connection, since: int,
                    owner_id: int) -> dict[str, list[dict]]:
    """Alles, was sich seit `since` an den Daten dieses Benutzers geändert hat."""
    return {
        key: changed_since(conn, table, since, owner_id)
        for key, table in PAYLOAD_TABLES.items()
    }


def apply_incoming(conn: sqlite3.Connection, table: str, row: dict[str, Any],
                   owner_id: int) -> bool:
    """Last-Write-Wins pro Datensatz, innerhalb eines Benutzers.

    Der Datensatz mit dem jüngeren `updatedAtEpochMillis` gewinnt; bei Gleichstand
    behält der Server seine Fassung. Gibt zurück, ob geschrieben wurde.

    Gehört die UUID bereits einem anderen Benutzer, wird nichts geschrieben -
    eine erratene oder abgeschriebene UUID ist kein Besitznachweis.
    """
    row_uuid = row.get("uuid")
    if not row_uuid:
        return False

    incoming_at = int(row.get("updatedAtEpochMillis") or 0)
    state = get_row_state(conn, table, row_uuid)
    if state is not None:
        existing_at, existing_owner = state
        if existing_owner is not None and existing_owner != owner_id:
            return False
        if incoming_at <= existing_at:
            return False

    known = set(db.columns(table))
    clean: dict[str, Any] = {k: v for k, v in row.items() if k in known}
    if state is not None:
        # Die App kennt nicht jede Spalte - Druck, Zeitbezug oder Säure gibt
        # es nur in der Weboberfläche. INSERT OR REPLACE setzte alles, was
        # sie nicht mitschickt, auf die Vorgabe zurück. Was fehlt, bleibt
        # deshalb, wie es auf dem Server steht.
        stored = conn.execute(f"SELECT * FROM {table} WHERE uuid = ?",
                              (row_uuid,)).fetchone()
        clean = {**dict(stored), **clean}
    clean["uuid"] = row_uuid
    # Der Eigentümer kommt vom angemeldeten Zugang, nie aus der Anfrage
    clean["ownerId"] = owner_id
    clean["updatedAtEpochMillis"] = incoming_at or now_millis()
    clean.setdefault("isDeleted", 0)

    # Pflichtfelder absichern, falls die App sie nicht mitschickt
    if "createdAtEpochMillis" in known:
        clean.setdefault("createdAtEpochMillis", clean["updatedAtEpochMillis"])
    if table == "brews":
        clean.setdefault("dateEpochMillis", clean["updatedAtEpochMillis"])
    if table == "recipe_steps" and not clean.get("recipeUuid"):
        return False  # Schritt ohne Rezept ist wertlos

    upsert(conn, table, clean)
    return True


def apply_all(conn: sqlite3.Connection, incoming: dict[str, list[dict]],
              owner_id: int) -> int:
    """Wendet eingehende Änderungen in Abhängigkeitsreihenfolge an."""
    applied = 0
    for table in TABLE_ORDER:
        for row in incoming.get(TABLE_TO_PAYLOAD[table]) or []:
            if apply_incoming(conn, table, row, owner_id):
                applied += 1
    return applied
