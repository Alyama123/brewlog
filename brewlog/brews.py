"""Brews schreiben – inklusive Verrechnung des Bohnenvorrats.

Spiegelt `data/repository/BrewRepository.kt` der App: Beim Loggen wird die Dosis
vom Vorrat abgezogen, beim Ändern die Differenz nachgeführt, beim Löschen wieder
gutgeschrieben. Ohne das driften Tablet und Web-UI im Bestand auseinander.
"""

from __future__ import annotations

import sqlite3
import uuid as uuid_lib
from typing import Any

from . import db
from .db import now_millis, upsert


def _bean(conn: sqlite3.Connection, bean_uuid: str | None,
          owner_id: int) -> dict | None:
    if not bean_uuid:
        return None
    row = conn.execute(
        "SELECT * FROM beans WHERE uuid = ? AND isDeleted = 0 AND ownerId = ?",
        (bean_uuid, owner_id),
    ).fetchone()
    return dict(row) if row else None


def _adjust_stock(
    conn: sqlite3.Connection, bean_uuid: str | None, delta_grams: float, now: int,
    owner_id: int,
) -> None:
    """Verändert den Vorrat einer Bohne. Negativ = verbrauchen."""
    bean = _bean(conn, bean_uuid, owner_id)
    if bean is None or delta_grams == 0:
        return
    new_amount = max(0.0, float(bean["remainingGrams"]) + delta_grams)
    conn.execute(
        "UPDATE beans SET remainingGrams = ?, updatedAtEpochMillis = ? "
        "WHERE uuid = ? AND ownerId = ?",
        (new_amount, now, bean_uuid, owner_id),
    )


def create(conn: sqlite3.Connection, payload: dict[str, Any],
           owner_id: int) -> dict:
    now = now_millis()
    known = db.columns("brews")
    row: dict[str, Any] = {
        "uuid": str(uuid_lib.uuid4()),
        "dateEpochMillis": now,
        **{k: v for k, v in payload.items() if k in known},
        "ownerId": owner_id,
        "updatedAtEpochMillis": now,
        "isDeleted": 0,
    }
    row.setdefault("dateEpochMillis", now)
    upsert(conn, "brews", row)
    _adjust_stock(conn, row.get("beanUuid"), -float(row.get("doseGrams") or 0), now,
                  owner_id)
    return row


def update(conn: sqlite3.Connection, brew_uuid: str, payload: dict[str, Any],
           owner_id: int) -> dict | None:
    existing = conn.execute(
        "SELECT * FROM brews WHERE uuid = ? AND ownerId = ?", (brew_uuid, owner_id)
    ).fetchone()
    if existing is None:
        return None

    now = now_millis()
    original = dict(existing)
    known = db.columns("brews")
    updated = {**original, **{k: v for k, v in payload.items() if k in known}}
    updated["uuid"] = brew_uuid
    updated["ownerId"] = owner_id
    updated["updatedAtEpochMillis"] = now

    old_bean = original.get("beanUuid")
    new_bean = updated.get("beanUuid")
    old_dose = float(original.get("doseGrams") or 0)
    new_dose = float(updated.get("doseGrams") or 0)

    if old_bean == new_bean:
        # Nur die Differenz nachführen
        _adjust_stock(conn, new_bean, -(new_dose - old_dose), now, owner_id)
    else:
        # Alte Bohne bekommt ihre Menge zurück, neue wird belastet
        _adjust_stock(conn, old_bean, old_dose, now, owner_id)
        _adjust_stock(conn, new_bean, -new_dose, now, owner_id)

    upsert(conn, "brews", updated)
    return updated


def delete(conn: sqlite3.Connection, brew_uuid: str, owner_id: int) -> bool:
    existing = conn.execute(
        "SELECT * FROM brews WHERE uuid = ? AND isDeleted = 0 AND ownerId = ?",
        (brew_uuid, owner_id),
    ).fetchone()
    if existing is None:
        return False

    now = now_millis()
    original = dict(existing)
    conn.execute(
        "UPDATE brews SET isDeleted = 1, updatedAtEpochMillis = ? "
        "WHERE uuid = ? AND ownerId = ?",
        (now, brew_uuid, owner_id),
    )
    # Verbrauchte Menge zurückbuchen
    _adjust_stock(conn, original.get("beanUuid"),
                  float(original.get("doseGrams") or 0), now, owner_id)
    return True
