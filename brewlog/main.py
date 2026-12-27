"""BrewLog-Server: Synchronisation für die Android-App und REST-API für die Web-UI."""

from __future__ import annotations

import base64
import hashlib
import html
import json
import logging
import os
import uuid as uuid_lib
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote

from fastapi import Body, Cookie, Depends, FastAPI, Header, HTTPException, Request
from fastapi import Response
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import gear, db, tea
from .db import now_millis, transaction, upsert
from .sync import apply_all, collect_changes
from . import backup as backup_ops
from . import auth
from . import home as home_data
from . import stats as stats_data
from . import passkeys
from . import security
from . import brews as brew_ops
from . import mcp as mcp_server
from . import oauth

log = logging.getLogger("brewlog")
from .dialin import suggest as dialin_suggest

API_KEY = os.environ.get("BREWLOG_API_KEY", "")

app = FastAPI(title="BrewLog", docs_url="/api/docs", redoc_url=None)

WEB_DIR = Path(__file__).resolve().parent.parent / "web"


@app.exception_handler(db.OwnershipError)
def _ownership_error(request: Request, exc: db.OwnershipError) -> JSONResponse:
    """Fremde uuid beim Schreiben: Konflikt, ohne zu verraten, wem sie gehört."""
    log.warning("Rejected write to a record owned by another account: %s", exc)
    return JSONResponse({"detail": "Diese ID ist bereits vergeben."}, status_code=409)



@app.on_event("startup")
def _startup() -> None:
    # Lieber gar nicht starten als mit einem Platzhalter im Netz stehen
    # Der Altschlüssel ist jetzt optional - wer Benutzerkonten nutzt, braucht ihn nicht
    if API_KEY:
        security.check_key_strength(API_KEY)
    db.init_db()
    auth.init_auth()
    passkeys.init_passkeys()
    oauth.init_oauth()



def require_auth(
    request: Request,
    x_api_key: str = Header(default=""),
    brewlog_session: str = Cookie(default=""),
) -> auth.Principal:
    """Erlaubt zwei Wege: angemeldete Sitzung oder Gerätetoken.

    Menschen melden sich im Browser an und bekommen ein Sitzungs-Cookie. Geräte
    - allen voran die Android-App - schicken ihr Token im Header. Beide handeln
    im Namen genau eines Benutzers; daraus ergibt sich, welche Daten sie sehen.

    Fehlversuche werden gezählt und nach zu vielen gesperrt.
    """
    origin = security.client_origin(request)

    remaining = security.tracker.is_locked(origin)
    if remaining:
        raise HTTPException(
            status_code=429,
            detail="Zu viele Fehlversuche. Bitte später erneut versuchen.",
            headers={"Retry-After": str(int(remaining))},
        )

    principal = auth.session_principal(brewlog_session)
    if principal is None and x_api_key:
        principal = auth.device_principal(x_api_key, legacy_key=API_KEY)

    if principal is None:
        # Ein fehlendes Cookie ist Alltag (noch nicht angemeldet) und soll die
        # Sperre nicht auslösen; ein falsches Token dagegen schon.
        if x_api_key:
            security.tracker.record_failure(origin)
        raise HTTPException(status_code=401, detail="Nicht angemeldet")

    security.tracker.record_success(origin)

    # Lese-Tokens: nur lesende Methoden. Hier und nicht an den Endpunkten,
    # damit ein neuer Endpunkt den Schutz nicht vergessen kann. Kein
    # Fehlversuch für die Sperre - das Token selbst ist ja gültig.
    if principal.read_only and request.method not in ("GET", "HEAD", "OPTIONS"):
        raise HTTPException(status_code=403, detail="Dieses Token darf nur lesen.")
    return principal


# --------------------------------------------------------------------------
# Synchronisation
# --------------------------------------------------------------------------

@app.post("/api/sync")
def sync(payload: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict[str, Any]:
    """Ein Durchgang Push + Pull.

    Die serverseitigen Änderungen werden *vor* dem Anwenden der Client-Änderungen
    gelesen. Sonst bekäme der Client seine eigenen, gerade hochgeladenen Daten
    sofort wieder zurück.
    """
    since = int(payload.get("since") or 0)
    incoming = payload.get("changes") or {}
    server_time = now_millis()

    with transaction() as conn:
        # Erst lesen, dann schreiben - sonst bekäme der Client seine eigenen
        # gerade hochgeladenen Daten sofort wieder zurück.
        outgoing = collect_changes(conn, since, me.user_id)
        applied = apply_all(conn, incoming, me.user_id)

    return {"serverTime": server_time, "applied": applied, "changes": outgoing}



# --------------------------------------------------------------------------
# REST-API für die Web-UI
# --------------------------------------------------------------------------

def _rows(table: str, owner_id: int, include_deleted: bool = False) -> list[dict]:
    """Immer nur die Daten eines Benutzers - der Eigentümer ist Pflichtangabe."""
    conn = db.get_connection()
    where = "WHERE ownerId = ?" if include_deleted else "WHERE ownerId = ? AND isDeleted = 0"
    order = {
        "beans": "ORDER BY createdAtEpochMillis DESC",
        "devices": "ORDER BY name ASC",
        "recipes": "ORDER BY createdAtEpochMillis DESC",
        "brews": "ORDER BY dateEpochMillis DESC",
        "recipe_steps": "ORDER BY `order` ASC",
    }[table]
    return [dict(r) for r in conn.execute(
        f"SELECT * FROM {table} {where} {order}", (owner_id,))]


def _owned(table: str, uuid: str, owner_id: int) -> dict | None:
    """Holt einen Datensatz nur, wenn er diesem Benutzer gehört."""
    row = db.get_connection().execute(
        f"SELECT * FROM {table} WHERE uuid = ? AND ownerId = ?", (uuid, owner_id)
    ).fetchone()
    return dict(row) if row else None


@app.get("/api/beans")
def list_beans(me: auth.Principal = Depends(require_auth)) -> list[dict]:
    return _rows("beans", me.user_id)


@app.post("/api/beans")
def create_bean(bean: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    if not (bean.get("name") or "").strip():
        raise HTTPException(status_code=400, detail="Name darf nicht leer sein")
    now = now_millis()
    row = {
        "uuid": str(uuid_lib.uuid4()),
        "createdAtEpochMillis": now,
        "purchaseDateEpochDay": now // 86_400_000,
        **{k: v for k, v in bean.items() if k in db.columns("beans")},
        "ownerId": me.user_id,
        "updatedAtEpochMillis": now,
        "isDeleted": 0,
    }
    row["uuid"] = row.get("uuid") or str(uuid_lib.uuid4())
    with transaction() as conn:
        upsert(conn, "beans", row)
    return row


@app.put("/api/beans/{bean_uuid}")
def update_bean(bean_uuid: str, bean: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    existing = _owned("beans", bean_uuid, me.user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Bohne nicht gefunden")
    row = dict(existing)
    row.update({k: v for k, v in bean.items() if k in db.columns("beans")})
    row["uuid"] = bean_uuid
    row["updatedAtEpochMillis"] = now_millis()
    with transaction() as conn:
        upsert(conn, "beans", row)
    return row


@app.delete("/api/beans/{bean_uuid}")
def delete_bean(bean_uuid: str, me: auth.Principal = Depends(require_auth)) -> dict:
    """Verweise werden gelöst, damit die Brew-Historie erhalten bleibt."""
    now = now_millis()
    with transaction() as conn:
        cur = conn.execute(
            "UPDATE beans SET isDeleted = 1, updatedAtEpochMillis = ? "
            "WHERE uuid = ? AND ownerId = ?",
            (now, bean_uuid, me.user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Bohne nicht gefunden")
        conn.execute(
            "UPDATE brews SET beanUuid = NULL, updatedAtEpochMillis = ? "
            "WHERE beanUuid = ? AND ownerId = ?",
            (now, bean_uuid, me.user_id),
        )
    return {"ok": True}


@app.get("/api/devices")
def list_devices(me: auth.Principal = Depends(require_auth)) -> list[dict]:
    return _rows("devices", me.user_id)


@app.post("/api/devices")
def create_device(device: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    if not (device.get("name") or "").strip():
        raise HTTPException(status_code=400, detail="Name darf nicht leer sein")
    now = now_millis()
    row = {
        "uuid": str(uuid_lib.uuid4()),
        "category": "OTHER",
        "isCustom": 1,
        "defaultRatio": 16.0,
        "createdAtEpochMillis": now,
        **{k: v for k, v in device.items() if k in db.columns("devices")},
        "ownerId": me.user_id,
        "updatedAtEpochMillis": now,
        "isDeleted": 0,
    }
    gear.normalize(row)
    with transaction() as conn:
        upsert(conn, "devices", row)
    return row


@app.put("/api/devices/{device_uuid}")
def update_device(device_uuid: str, device: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    existing = _owned("devices", device_uuid, me.user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Gerät nicht gefunden")
    row = dict(existing)
    row.update({k: v for k, v in device.items() if k in db.columns("devices")})
    gear.normalize(row)
    row["uuid"] = device_uuid
    row["updatedAtEpochMillis"] = now_millis()
    with transaction() as conn:
        upsert(conn, "devices", row)
    return row


@app.delete("/api/devices/{device_uuid}")
def delete_device(device_uuid: str, me: auth.Principal = Depends(require_auth)) -> dict:
    """Verweise werden gelöst statt die betroffenen Brews mitzunehmen."""
    now = now_millis()
    with transaction() as conn:
        cur = conn.execute(
            "UPDATE devices SET isDeleted = 1, updatedAtEpochMillis = ? "
            "WHERE uuid = ? AND ownerId = ?",
            (now, device_uuid, me.user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Gerät nicht gefunden")
        conn.execute(
            "UPDATE brews SET deviceUuid = NULL, updatedAtEpochMillis = ? "
            "WHERE deviceUuid = ? AND ownerId = ?",
            (now, device_uuid, me.user_id),
        )
        conn.execute(
            "UPDATE recipes SET deviceUuid = NULL, updatedAtEpochMillis = ? "
            "WHERE deviceUuid = ? AND ownerId = ?",
            (now, device_uuid, me.user_id),
        )
    return {"ok": True}


@app.get("/api/recipes")
def list_recipes(me: auth.Principal = Depends(require_auth)) -> list[dict]:
    conn = db.get_connection()
    recipes = _rows("recipes", me.user_id)
    usage = home_data.recipe_usage(conn, me.user_id)
    for r in recipes:
        r["brewCount"], r["bestRating"] = usage.get(r["uuid"], (0, None))
        r["steps"] = [
            dict(s)
            for s in conn.execute(
                "SELECT * FROM recipe_steps WHERE recipeUuid = ? AND isDeleted = 0 "
                "AND ownerId = ? ORDER BY `order` ASC",
                (r["uuid"], me.user_id),
            )
        ]
    return recipes


@app.post("/api/recipes")
def create_recipe(recipe: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    if not (recipe.get("name") or "").strip():
        raise HTTPException(status_code=400, detail="Name darf nicht leer sein")
    now = now_millis()
    row = {
        "uuid": str(uuid_lib.uuid4()),
        "createdAtEpochMillis": now,
        **{k: v for k, v in recipe.items() if k in db.columns("recipes")},
        "ownerId": me.user_id,
        "updatedAtEpochMillis": now,
        "isDeleted": 0,
    }
    with transaction() as conn:
        upsert(conn, "recipes", row)
        _replace_steps(conn, row["uuid"], recipe.get("steps") or [], now, me.user_id)
    return row


@app.put("/api/recipes/{recipe_uuid}")
def update_recipe(recipe_uuid: str, recipe: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    existing = _owned("recipes", recipe_uuid, me.user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Rezept nicht gefunden")
    now = now_millis()
    row = dict(existing)
    row.update({k: v for k, v in recipe.items() if k in db.columns("recipes")})
    row["uuid"] = recipe_uuid
    row["updatedAtEpochMillis"] = now
    with transaction() as conn:
        upsert(conn, "recipes", row)
        _replace_steps(conn, recipe_uuid, recipe.get("steps") or [], now, me.user_id)
    return row


def _replace_steps(conn, recipe_uuid: str, steps: list[dict], now: int,
                   owner_id: int) -> None:
    """Alte Schritte als gelöscht markieren, damit die Löschung synchronisiert wird."""
    conn.execute(
        "UPDATE recipe_steps SET isDeleted = 1, updatedAtEpochMillis = ? "
        "WHERE recipeUuid = ? AND ownerId = ?",
        (now, recipe_uuid, owner_id),
    )
    for index, step in enumerate(steps):
        upsert(
            conn,
            "recipe_steps",
            {
                "uuid": step.get("uuid") or str(uuid_lib.uuid4()),
                "recipeUuid": recipe_uuid,
                "ownerId": owner_id,
                "order": index,
                "timeOffsetSeconds": int(step.get("timeOffsetSeconds") or 0),
                "instruction": step.get("instruction") or "",
                "waterAmountGrams": step.get("waterAmountGrams"),
                "updatedAtEpochMillis": now,
                "isDeleted": 0,
            },
        )


@app.delete("/api/recipes/{recipe_uuid}")
def delete_recipe(recipe_uuid: str, me: auth.Principal = Depends(require_auth)) -> dict:
    now = now_millis()
    with transaction() as conn:
        cur = conn.execute(
            "UPDATE recipes SET isDeleted = 1, updatedAtEpochMillis = ? "
            "WHERE uuid = ? AND ownerId = ?",
            (now, recipe_uuid, me.user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Rezept nicht gefunden")
        conn.execute(
            "UPDATE recipe_steps SET isDeleted = 1, updatedAtEpochMillis = ? "
            "WHERE recipeUuid = ? AND ownerId = ?",
            (now, recipe_uuid, me.user_id),
        )
    return {"ok": True}


@app.get("/api/brews")
def list_brews(me: auth.Principal = Depends(require_auth)) -> list[dict]:
    return _rows("brews", me.user_id)


@app.post("/api/brews")
def create_brew(brew: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    with transaction() as conn:
        return brew_ops.create(conn, brew, me.user_id)


@app.put("/api/brews/{brew_uuid}")
def update_brew(brew_uuid: str, brew: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    with transaction() as conn:
        updated = brew_ops.update(conn, brew_uuid, brew, me.user_id)
    if updated is None:
        raise HTTPException(status_code=404, detail="Brew nicht gefunden")
    return updated


@app.delete("/api/brews/{brew_uuid}")
def delete_brew(brew_uuid: str, me: auth.Principal = Depends(require_auth)) -> dict:
    with transaction() as conn:
        ok = brew_ops.delete(conn, brew_uuid, me.user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Brew nicht gefunden")
    return {"ok": True}


# --------------------------------------------------------------------------
# Dial-In
# --------------------------------------------------------------------------

@app.get("/api/dialin/sessions")
def dialin_sessions(lang: str = "de", me: auth.Principal = Depends(require_auth)) -> list[dict]:
    """Laufende Sitzungen: je Kombination aus Bohne und Gerät der letzte Brew."""
    conn = db.get_connection()
    beans = {b["uuid"]: b for b in _rows("beans", me.user_id)}
    devices = {d["uuid"]: d for d in _rows("devices", me.user_id)}

    sessions: dict[tuple[str, str], dict] = {}
    for brew in _rows("brews", me.user_id):
        if not brew["isDialIn"] or not brew["beanUuid"] or not brew["deviceUuid"]:
            continue
        key = (brew["beanUuid"], brew["deviceUuid"])
        # _rows liefert absteigend nach Datum, der erste Treffer ist der jüngste
        if key in sessions:
            continue
        if brew.get("dialInDone"):
            # Abgeschlossen: der Schlüssel bleibt belegt, damit ältere Brews
            # derselben Kombination die Sitzung nicht wieder aufleben lassen.
            sessions[key] = None
            continue
        bean = beans.get(brew["beanUuid"])
        device = devices.get(brew["deviceUuid"])
        if bean is None or device is None:
            continue
        # Dial-In rechnet vorerst nur Kaffee. Eine Sitzung mit Tee - sei es die
        # Bohne oder das Gerät - bekäme eine Empfehlung über Mahlgrad und Ratio,
        # die sich nicht umsetzen lässt.
        if "TEA" in ((bean["kind"] or "COFFEE"), (device["kind"] or "COFFEE")):
            continue
        sessions[key] = {
            "beanUuid": bean["uuid"],
            "beanName": bean["name"],
            "deviceUuid": device["uuid"],
            "deviceName": device["name"],
            "round": brew["dialInRound"],
            "lastBrew": brew,
            "suggestion": dialin_suggest(brew, device["category"], bean, lang,
                                         auth.first_drop_seconds(me.user_id)),
        }
    return [s for s in sessions.values() if s is not None]


@app.post("/api/dialin/close")
def dialin_close(payload: dict[str, Any] = Body(...),
                 me: auth.Principal = Depends(require_auth)) -> dict:
    """Schließt eine Sitzung ab - oder öffnet sie wieder (done = false).

    Markiert wird der jüngste Dial-In-Brew der Kombination. Ein neuer
    Dial-In-Brew danach ist wieder der jüngste und eröffnet damit eine
    frische Sitzung, ohne dass jemand etwas zurücksetzen muss.
    """
    bean_uuid = payload.get("beanUuid")
    device_uuid = payload.get("deviceUuid")
    if not isinstance(bean_uuid, str) or not isinstance(device_uuid, str):
        raise HTTPException(status_code=400, detail="beanUuid und deviceUuid fehlen")
    done = 1 if payload.get("done", True) else 0
    with transaction() as conn:
        row = conn.execute(
            "SELECT uuid FROM brews WHERE beanUuid = ? AND deviceUuid = ? "
            "AND isDialIn = 1 AND isDeleted = 0 AND ownerId = ? "
            "ORDER BY dateEpochMillis DESC LIMIT 1",
            (bean_uuid, device_uuid, me.user_id),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Keine Dial-In-Sitzung gefunden")
        # updatedAt bleibt: abschließen ändert nichts am Brew selbst, und die
        # App soll ihn deswegen nicht neu laden.
        conn.execute("UPDATE brews SET dialInDone = ? WHERE uuid = ?", (done, row["uuid"]))
    return {"ok": True, "done": bool(done)}


@app.get("/api/dialin/suggest")
def dialin_suggestion(beanUuid: str, deviceUuid: str, lang: str = "de", me: auth.Principal = Depends(require_auth)) -> dict:
    """Empfehlung für die nächste Runde einer Bohne/Gerät-Kombination."""
    conn = db.get_connection()
    device = conn.execute(
        "SELECT * FROM devices WHERE uuid = ? AND isDeleted = 0 AND ownerId = ?",
        (deviceUuid, me.user_id),
    ).fetchone()
    if device is None:
        raise HTTPException(status_code=404, detail="Gerät nicht gefunden")

    last = conn.execute(
        "SELECT * FROM brews WHERE beanUuid = ? AND deviceUuid = ? AND isDeleted = 0 "
        "AND ownerId = ? ORDER BY dateEpochMillis DESC LIMIT 1",
        (beanUuid, deviceUuid, me.user_id),
    ).fetchone()
    if last is None:
        return {"hasHistory": False, "round": 0}

    brew = dict(last)
    bean_row = conn.execute(
        "SELECT * FROM beans WHERE uuid = ? AND ownerId = ?", (beanUuid, me.user_id)
    ).fetchone()
    return {
        "hasHistory": True,
        "round": brew["dialInRound"],
        "lastBrew": brew,
        "bean": dict(bean_row) if bean_row else None,
        "suggestion": dialin_suggest(brew, dict(device)["category"],
                                     dict(bean_row) if bean_row else None, lang,
                                     auth.first_drop_seconds(me.user_id)),
    }


# --------------------------------------------------------------------------
# Backup
# --------------------------------------------------------------------------

@app.get("/api/backup")
def backup_export(me: auth.Principal = Depends(require_auth)) -> dict:
    """Gleiches Format wie der Export der App - Sicherungen sind austauschbar."""
    conn = db.get_connection()
    return backup_ops.export_all(conn, me.user_id)


@app.post("/api/backup")
def backup_import(data: dict[str, Any] = Body(...), me: auth.Principal = Depends(require_auth)) -> dict:
    if "beans" not in data and "brews" not in data:
        raise HTTPException(status_code=400, detail="Das sieht nicht nach einem Backup aus")
    with transaction() as conn:
        counts = backup_ops.import_all(conn, data, me.user_id)
    return {"ok": True, "imported": counts}


@app.get("/api/stats")
def stats(me: auth.Principal = Depends(require_auth)) -> dict:
    conn = db.get_connection()
    brews = _rows("brews", me.user_id)
    devices = {d["uuid"]: d["name"] for d in _rows("devices", me.user_id)}
    bean_rows = _rows("beans", me.user_id)
    beans = {b["uuid"]: b["name"] for b in bean_rows}
    # Art je Eintrag, um die Nutzung getrennt nach Kaffee und Tee zu zählen
    kinds = {b["uuid"]: (b.get("kind") or "COFFEE") for b in bean_rows}

    by_device: dict[str, int] = {}
    by_bean: dict[str, int] = {}
    by_tea: dict[str, int] = {}
    for b in brews:
        by_device[devices.get(b["deviceUuid"], "Unbekannt")] = (
            by_device.get(devices.get(b["deviceUuid"], "Unbekannt"), 0) + 1
        )
        name = beans.get(b["beanUuid"], "Unbekannt")
        # Unbekannt heißt gelöschte Bohne - die zählt zum Kaffee, weil die
        # Art mit der Zeile verschwunden ist.
        target = by_tea if kinds.get(b["beanUuid"]) == "TEA" else by_bean
        target[name] = target.get(name, 0) + 1

    ratings = [b["rating"] for b in brews]
    def ranked(counts: dict[str, int]) -> list[dict]:
        return sorted(({"name": k, "count": v} for k, v in counts.items()),
                      key=lambda x: -x["count"])

    return {
        "brewCount": len(brews),
        "dialInCount": sum(1 for b in brews if b["isDialIn"]),
        "averageRating": round(sum(ratings) / len(ratings), 1) if ratings else None,
        "beanCount": sum(1 for k in kinds.values() if k != "TEA"),
        "teaCount": sum(1 for k in kinds.values() if k == "TEA"),
        "byDevice": ranked(by_device),
        "byBean": ranked(by_bean),
        "byTea": ranked(by_tea),
        "flavorsByBean": stats_data.flavors_by_bean(brews, beans),
        "pressureByBean": stats_data.pressure_by_bean(brews, beans),
        "milkByBean": stats_data.milk_by_bean(brews, beans),
        "ratingTrend": [
            {"date": b["dateEpochMillis"], "rating": b["rating"]}
            for b in sorted(brews, key=lambda x: x["dateEpochMillis"])
        ],
    }



# --------------------------------------------------------------------------
# Anmeldung und Konten
# --------------------------------------------------------------------------

def _set_session_cookie(response: Response, token: str, request: Request) -> None:
    """Sitzungs-Cookie setzen.

    ``secure`` nur bei HTTPS - im Heimnetz über HTTP würde ein Secure-Cookie
    gar nicht erst gespeichert. Hinter einem Proxy verrät X-Forwarded-Proto das
    ursprüngliche Schema, aber nur wenn wir dem Proxy vertrauen.
    """
    proto = request.url.scheme
    if security.proxy_trusted(request):
        proto = request.headers.get("x-forwarded-proto", proto)
    response.set_cookie(
        auth.SESSION_COOKIE, token,
        max_age=auth.SESSION_DAYS * 86_400,
        httponly=True,          # für JavaScript unsichtbar
        samesite="lax",         # kein Mitsenden bei fremden Formularen
        secure=(proto == "https"),
        path="/",
    )


@app.get("/api/auth/state")
def auth_state(brewlog_session: str = Cookie(default="")) -> dict:
    """Offen zugänglich: Sagt der Oberfläche, was als Nächstes zu tun ist."""
    principal = auth.session_principal(brewlog_session)
    return {
        "needsSetup": auth.user_count() == 0,
        "signedIn": principal is not None,
        "username": principal.username if principal else None,
        "isAdmin": principal.is_admin if principal else False,
    }


@app.post("/api/auth/setup")
def auth_setup(request: Request, response: Response,
               payload: dict[str, Any] = Body(...)) -> dict:
    """Legt den ersten Benutzer an - nur solange es keinen gibt.

    Dabei wird der vorhandene Datenbestand übernommen: Wer die Instanz
    einrichtet, ist der Eigentümer dessen, was vor den Konten entstanden ist.
    """
    if auth.user_count() > 0:
        raise HTTPException(status_code=409, detail="Es gibt bereits ein Konto.")
    try:
        with transaction() as conn:
            user = auth.create_user(payload.get("username", ""),
                                    payload.get("password", ""), conn)
            claimed = db.claim_orphaned_rows(conn, user["id"])
            token = auth.create_session(user["id"],
                                        request.headers.get("user-agent", ""), conn)
    except auth.AuthError as e:
        raise HTTPException(status_code=400, detail=str(e))

    _set_session_cookie(response, token, request)
    return {"username": user["username"], "isAdmin": True, "claimedRows": claimed}


@app.post("/api/auth/login")
def auth_login(request: Request, response: Response,
               payload: dict[str, Any] = Body(...)) -> dict:
    origin = security.client_origin(request)
    remaining = security.tracker.is_locked(origin)
    if remaining:
        raise HTTPException(
            status_code=429,
            detail="Zu viele Fehlversuche. Bitte später erneut versuchen.",
            headers={"Retry-After": str(int(remaining))},
        )

    user = auth.find_user(payload.get("username", ""))
    password = payload.get("password", "")
    # Auch ohne Treffer wird gerechnet, damit die Antwortzeit nicht verrät,
    # ob es den Benutzernamen gibt.
    stored = user["passwordHash"] if user else auth.hash_password("platzhalter")
    if not auth.verify_password(password, stored) or user is None:
        security.tracker.record_failure(origin)
        raise HTTPException(status_code=401, detail="Benutzername oder Passwort falsch.")

    security.tracker.record_success(origin)
    with transaction() as conn:
        token = auth.create_session(user["id"],
                                    request.headers.get("user-agent", ""), conn)
    _set_session_cookie(response, token, request)
    return {"username": user["username"], "isAdmin": bool(user["isAdmin"])}


@app.post("/api/auth/logout")
def auth_logout(response: Response, brewlog_session: str = Cookie(default="")) -> dict:
    if brewlog_session:
        with transaction() as conn:
            auth.revoke_session(brewlog_session, conn)
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(me: auth.Principal = Depends(require_auth)) -> dict:
    return {
        "username": me.username,
        "isAdmin": me.is_admin,
        "kind": me.kind,
        "deviceName": me.device_name,
        "firstDropSeconds": auth.first_drop_seconds(me.user_id),
        "dialInAssistant": auth.dialin_assistant(me.user_id),
        **auth.onboarding_state(me.user_id),
    }


@app.put("/api/auth/preferences")
def auth_preferences(payload: dict[str, Any] = Body(...),
                     me: auth.Principal = Depends(require_auth)) -> dict:
    """Persönliche Einstellungen, die auch der Server kennen muss.

    Die Messweise der Brühzeit gehört hierher und nicht in den Browser:
    die Dial-In-Empfehlung rechnet der Server, und sie soll auf dem Handy
    dieselbe sein wie am Rechner. Gerätetokens dürfen das nicht ändern -
    ein weitergegebenes Token soll keine Kontoeinstellungen verstellen.
    """
    if not me.is_user:
        raise HTTPException(status_code=403, detail="Nur mit Anmeldung möglich")
    result: dict[str, Any] = {}
    if "firstDropSeconds" in payload:
        result["firstDropSeconds"] = auth.set_first_drop_seconds(
            me.user_id, payload.get("firstDropSeconds"))
    if "dialInAssistant" in payload:
        result["dialInAssistant"] = auth.set_dialin_assistant(
            me.user_id, payload.get("dialInAssistant"))
    try:
        result.update(auth.set_onboarding_state(me.user_id, payload))
    except ValueError:
        raise HTTPException(status_code=400, detail="Ungültige Version")
    return result


@app.post("/api/auth/password")
def auth_change_password(payload: dict[str, Any] = Body(...),
                         me: auth.Principal = Depends(require_auth)) -> dict:
    """Passwort ändern. Geräte dürfen das nicht - sie kennen das alte nicht."""
    if not me.is_user:
        raise HTTPException(status_code=403, detail="Nur für angemeldete Benutzer.")
    user = auth.find_user(me.username or "")
    if user is None or not auth.verify_password(payload.get("current", ""),
                                                user["passwordHash"]):
        # 403 statt 401: die Sitzung ist gültig, nur das Passwort nicht.
        # Bei 401 meldet die Oberfläche den Nutzer ab.
        raise HTTPException(status_code=403, detail="Aktuelles Passwort ist falsch.")
    try:
        with transaction() as conn:
            auth.set_password(me.user_id, payload.get("new", ""), conn)
            # Alle anderen Sitzungen beenden - ein Passwortwechsel soll wirken
            auth.revoke_all_sessions(me.user_id, conn)
    except auth.AuthError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"ok": True, "sessionsRevoked": True}


# --------------------------------------------------------------- Gerätetokens

@app.get("/api/auth/devices")
def list_devices_tokens(me: auth.Principal = Depends(require_auth)) -> list[dict]:
    return auth.list_device_tokens(me.user_id)


@app.post("/api/auth/devices")
def create_device_token(payload: dict[str, Any] = Body(default={}),
                        me: auth.Principal = Depends(require_auth)) -> dict:
    """Das Token wird genau einmal zurückgegeben - danach nur noch sein Hash."""
    if not me.is_user:
        raise HTTPException(status_code=403, detail="Nur für angemeldete Benutzer.")
    if "scope" in payload and payload["scope"] not in auth.SCOPES:
        raise HTTPException(status_code=400, detail="Unbekannter Umfang")
    scope = payload.get("scope") or ("read" if payload.get("readOnly") else "full")
    with transaction() as conn:
        token, meta = auth.create_device_token(me.user_id, payload.get("name", ""), conn,
                                               scope=scope)
    return {"token": token, **meta}


@app.delete("/api/auth/devices/{token_hash}")
def revoke_device_token(token_hash: str,
                        me: auth.Principal = Depends(require_auth)) -> dict:
    # Wie beim Anlegen nur mit Anmeldung: ein Gerät soll nicht andere Geräte
    # aussperren können. Bisher durfte das jedes Token mit vollem Zugriff.
    if not me.is_user:
        raise HTTPException(status_code=403, detail="Nur für angemeldete Benutzer.")
    with transaction() as conn:
        if not auth.revoke_device_token(token_hash, me.user_id, conn):
            raise HTTPException(status_code=404, detail="Token nicht gefunden")
    return {"ok": True}


# ------------------------------------------------------------ Benutzerverwaltung

@app.get("/api/auth/users")
def list_users(me: auth.Principal = Depends(require_auth)) -> list[dict]:
    if not me.is_admin:
        raise HTTPException(status_code=403, detail="Nur für Verwalter.")
    conn = db.get_connection()
    return [dict(r) for r in conn.execute(
        "SELECT id, username, isAdmin, createdAtEpochMillis FROM users ORDER BY id"
    )]


@app.post("/api/auth/users")
def create_additional_user(payload: dict[str, Any] = Body(...),
                           me: auth.Principal = Depends(require_auth)) -> dict:
    """Konten legt ein Verwalter an.

    Offene Registrierung wäre gefährlich: Wer den Server ohne Cloudflare Access
    betreibt, bekäme sonst fremde Konten auf seiner Instanz.
    """
    if not me.is_admin:
        raise HTTPException(status_code=403, detail="Nur für Verwalter.")
    try:
        with transaction() as conn:
            user = auth.create_user(payload.get("username", ""),
                                    payload.get("password", ""), conn)
    except auth.AuthError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"id": user["id"], "username": user["username"]}


@app.post("/api/auth/users/{user_id}/password")
def reset_user_password(user_id: int, me: auth.Principal = Depends(require_auth)) -> dict:
    """Passwort vergessen: der Verwalter vergibt ein Einmal-Passwort.

    Es wird hier erzeugt und genau einmal zurückgegeben, gespeichert ist nur
    sein Hash. Alle Sitzungen des Kontos enden - wer das alte Passwort
    kannte, ist damit draußen. Gerätetokens und Passkeys bleiben: die App
    soll weiter abgleichen, und ein Passkey ist kein Passwort.
    Das eigene Konto ist ausgenommen; dafür gibt es "Passwort ändern".
    """
    if not me.is_admin:
        raise HTTPException(status_code=403, detail="Nur für Verwalter.")
    if user_id == me.user_id:
        raise HTTPException(status_code=400,
                            detail="Das eigene Passwort bitte unter Konto ändern.")
    with transaction() as conn:
        if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Konto nicht gefunden")
        password = auth.reset_password(user_id, conn)
    log.info("Admin %s reset the password of account %s", me.user_id, user_id)
    return {"password": password}


@app.delete("/api/auth/users/{user_id}")
def delete_user(user_id: int, me: auth.Principal = Depends(require_auth)) -> dict:
    """Löscht Konto samt Daten. Das eigene Konto ist ausgenommen."""
    if not me.is_admin:
        raise HTTPException(status_code=403, detail="Nur für Verwalter.")
    if user_id == me.user_id:
        raise HTTPException(status_code=400,
                            detail="Das eigene Konto lässt sich nicht löschen.")
    with transaction() as conn:
        if conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="Konto nicht gefunden")
        for table in db.SCHEMA:
            conn.execute(f"DELETE FROM {table} WHERE ownerId = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return {"ok": True}



# --------------------------------------------------------------------------
# Passkeys
# --------------------------------------------------------------------------

PASSKEY_COOKIE = "brewlog_wa"


def _passkey_context(request: Request) -> tuple[str, str]:
    rp_id, origin = passkeys.relying_party(request)
    if not passkeys.is_secure_context(origin):
        raise HTTPException(
            status_code=400,
            detail="Passkeys brauchen HTTPS. Über eine unverschlüsselte "
                   "Verbindung bleibt die Passwortanmeldung der einzige Weg.",
        )
    return rp_id, origin


@app.get("/api/passkeys")
def list_passkeys(request: Request,
                  me: auth.Principal = Depends(require_auth)) -> dict:
    """Vorhandene Passkeys samt Angabe, ob hier überhaupt welche möglich sind."""
    _, origin = passkeys.relying_party(request)
    return {
        "available": passkeys.is_secure_context(origin),
        "credentials": auth.list_credentials(me.user_id),
    }


@app.post("/api/passkeys/register/start")
def passkey_register_start(request: Request, response: Response,
                           me: auth.Principal = Depends(require_auth)) -> dict:
    if not me.is_user:
        raise HTTPException(status_code=403, detail="Nur für angemeldete Benutzer.")
    rp_id, _ = _passkey_context(request)
    options, challenge = passkeys.registration_options(
        me.user_id, me.username or "", rp_id, auth.list_credentials(me.user_id)
    )
    with transaction() as conn:
        handle = passkeys.store_challenge(challenge, "register", me.user_id, conn)
    response.set_cookie(PASSKEY_COOKIE, handle, httponly=True, samesite="lax",
                        max_age=passkeys.CHALLENGE_TTL_SECONDS, path="/")
    return options


@app.post("/api/passkeys/register/finish")
def passkey_register_finish(request: Request, response: Response,
                            payload: dict[str, Any] = Body(...),
                            brewlog_wa: str = Cookie(default=""),
                            me: auth.Principal = Depends(require_auth)) -> dict:
    rp_id, origin = _passkey_context(request)
    with transaction() as conn:
        taken = passkeys.take_challenge(brewlog_wa, "register", conn)
    if taken is None:
        raise HTTPException(status_code=400, detail="Die Anfrage ist abgelaufen.")

    challenge, _ = taken
    try:
        cred_id, public_key, count = passkeys.verify_registration(
            payload.get("credential") or {}, challenge, rp_id, origin
        )
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Passkey abgelehnt: {e}")

    with transaction() as conn:
        auth.add_credential(me.user_id, cred_id, public_key, count,
                            payload.get("name", ""), conn)
    response.delete_cookie(PASSKEY_COOKIE, path="/")
    return {"ok": True, "credentialId": cred_id}


@app.delete("/api/passkeys/{credential_id}")
def passkey_delete(credential_id: str,
                   me: auth.Principal = Depends(require_auth)) -> dict:
    with transaction() as conn:
        if not auth.delete_credential(credential_id, me.user_id, conn):
            raise HTTPException(status_code=404, detail="Passkey nicht gefunden")
    return {"ok": True}


@app.post("/api/passkeys/login/start")
def passkey_login_start(request: Request, response: Response) -> dict:
    """Offen zugänglich - hier meldet sich ja gerade jemand erst an."""
    rp_id, _ = _passkey_context(request)
    # Keine Vorauswahl: Das Gerät bietet an, was es für diese Domain hat.
    # So verrät die Antwort auch nicht, welche Konten es gibt.
    options, challenge = passkeys.authentication_options(rp_id, [])
    with transaction() as conn:
        handle = passkeys.store_challenge(challenge, "login", None, conn)
    response.set_cookie(PASSKEY_COOKIE, handle, httponly=True, samesite="lax",
                        max_age=passkeys.CHALLENGE_TTL_SECONDS, path="/")
    return options


@app.post("/api/passkeys/login/finish")
def passkey_login_finish(request: Request, response: Response,
                         payload: dict[str, Any] = Body(...),
                         brewlog_wa: str = Cookie(default="")) -> dict:
    origin_name = security.client_origin(request)
    remaining = security.tracker.is_locked(origin_name)
    if remaining:
        raise HTTPException(
            status_code=429,
            detail="Zu viele Fehlversuche. Bitte später erneut versuchen.",
            headers={"Retry-After": str(int(remaining))},
        )

    rp_id, origin = _passkey_context(request)
    with transaction() as conn:
        taken = passkeys.take_challenge(brewlog_wa, "login", conn)
    if taken is None:
        raise HTTPException(status_code=400, detail="Die Anfrage ist abgelaufen.")
    challenge, _ = taken

    credential = payload.get("credential") or {}
    stored = auth.get_credential(credential.get("id", ""))
    if stored is None:
        security.tracker.record_failure(origin_name)
        raise HTTPException(status_code=401, detail="Unbekannter Passkey.")

    try:
        new_count = passkeys.verify_authentication(
            credential, challenge, rp_id, origin,
            stored["publicKey"], stored["signCount"],
        )
    except Exception:
        security.tracker.record_failure(origin_name)
        raise HTTPException(status_code=401, detail="Passkey abgelehnt.")

    security.tracker.record_success(origin_name)
    with transaction() as conn:
        auth.touch_credential(credential["id"], new_count, conn)
        token = auth.create_session(stored["userId"],
                                    request.headers.get("user-agent", ""), conn)
    _set_session_cookie(response, token, request)
    response.delete_cookie(PASSKEY_COOKIE, path="/")
    return {"username": stored["username"]}



@app.get("/api/tea/presets")
def tea_presets(me: auth.Principal = Depends(require_auth)) -> dict:
    """Gongfu-Startwerte je Teesorte - eine Quelle für Web und Connector."""
    return {"presets": tea.PRESETS, "vessels": list(tea.GONGFU_VESSELS)}


@app.get("/api/home")
def home_summary(lang: str = "de", mode: str = "",
                 me: auth.Principal = Depends(require_auth)) -> dict:
    """Alles für die Startseite in einem Aufruf. `mode` ist die Lust:
    straight, milk oder surprise; leer = nur nach Frische."""
    conn = db.get_connection()
    recommended = home_data.bean_of_the_day(conn, me.user_id, mode or None)
    session = home_data.open_dialin(conn, me.user_id)
    if session is not None:
        session["suggestion"] = dialin_suggest(
            session.pop("lastBrew"), session.pop("deviceCategory"), None, lang,
            auth.first_drop_seconds(me.user_id),
        )
    return {
        "username": me.username,
        "summary": home_data.summary(conn, me.user_id),
        "recentBrews": home_data.recent_brews(conn, me.user_id),
        "recommendedBean": recommended,
        "dialIn": session,
    }


# --------------------------------------------------------------------------
# KI-Apps: MCP-Endpunkt und OAuth-Anmeldung
# --------------------------------------------------------------------------
#
# Claude, ChatGPT und andere sprechen BrewLog über /mcp an. Anmelden tun sie
# sich per OAuth: Sie registrieren sich selbst, der Nutzer erlaubt den Zugriff
# einmal im Browser, danach haben sie ein Token. Die eigentliche Logik steht
# in oauth.py und mcp.py; hier nur die HTTP-Hülle.

def _public_base(request: Request) -> str:
    """Die Adresse, unter der Claude & Co. den Server erreichen.

    Fest einstellbar, sonst aus der Anfrage. X-Forwarded-Proto wird hier auch
    ohne BREWLOG_TRUST_PROXY gelesen: Wer den Kopf fälscht, verbiegt nur die
    Adressen in der Antwort an sich selbst.
    """
    fixed = os.environ.get("BREWLOG_PUBLIC_URL", "").rstrip("/")
    if fixed:
        return fixed
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"


def _oauth_error(exc: oauth.OAuthError) -> Response:
    headers = {"Cache-Control": "no-store"}
    if exc.status == 401:
        headers["WWW-Authenticate"] = 'Basic realm="BrewLog"'
    return Response(json.dumps(exc.body()), status_code=exc.status,
                    media_type="application/json", headers=headers)


def _protected_resource(request: Request) -> dict:
    base = _public_base(request)
    return {
        "resource": f"{base}/mcp",
        "authorization_servers": [base],
        "scopes_supported": list(oauth.SCOPES),
        "bearer_methods_supported": ["header"],
        "resource_name": "BrewLog",
    }


@app.get("/.well-known/oauth-protected-resource", include_in_schema=False)
def oauth_protected_resource(request: Request) -> dict:
    return _protected_resource(request)


@app.get("/.well-known/oauth-protected-resource/mcp", include_in_schema=False)
def oauth_protected_resource_mcp(request: Request) -> dict:
    return _protected_resource(request)


@app.get("/.well-known/oauth-authorization-server", include_in_schema=False)
def oauth_metadata(request: Request) -> dict:
    base = _public_base(request)
    return {
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "registration_endpoint": f"{base}/oauth/register",
        "scopes_supported": list(oauth.SCOPES),
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": list(oauth.AUTH_METHODS),
    }


@app.post("/oauth/register", include_in_schema=False)
async def oauth_register(request: Request) -> Response:
    try:
        meta = json.loads(await request.body() or b"{}")
    except ValueError:
        return _oauth_error(oauth.OAuthError("invalid_client_metadata", "Kein JSON"))
    try:
        with transaction() as conn:
            out = oauth.register_client(meta, conn)
    except oauth.OAuthError as exc:
        return _oauth_error(exc)
    return Response(json.dumps(out), status_code=201, media_type="application/json",
                    headers={"Cache-Control": "no-store"})


def _oauth_page(request: Request, **values: str) -> Response:
    page = OAUTH_HTML
    for key, value in values.items():
        page = page.replace("{{" + key + "}}", value)
    return Response(page, media_type="text/html; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


def _oauth_error_page(text: str, status: int = 400) -> Response:
    body = ("<!doctype html><meta charset='utf-8'><title>BrewLog</title>"
            "<link rel='stylesheet' href='/static/style.css'>"
            "<main class='oauth'><section class='card'><h2>Verbindung nicht möglich</h2>"
            f"<p>{html.escape(text)}</p></section></main>")
    return Response(body, status_code=status, media_type="text/html; charset=utf-8")


SCOPE_TEXT = {
    oauth.SCOPE_READ: "Bohnen, Geräte, Rezepte und Brews lesen",
    oauth.SCOPE_WRITE: "Brews, Bohnen und Rezepte anlegen und ändern",
    oauth.SCOPE_IDEAS: "Rezeptideen in dein Ideen-Postfach legen",
}


@app.get("/oauth/authorize", include_in_schema=False)
def oauth_authorize_page(request: Request,
                         brewlog_session: str = Cookie(default="")) -> Response:
    try:
        req = oauth.validate_authorize(dict(request.query_params))
    except oauth.OAuthError as exc:
        return _oauth_error_page(exc.description or exc.error)
    me = auth.session_principal(brewlog_session)
    items = "".join(f"<li>{html.escape(SCOPE_TEXT[s])}</li>" for s in req.scope.split())
    return _oauth_page(
        request,
        client_name=html.escape(req.client["name"]),
        redirect_host=html.escape(oauth.redirect_host(req.redirect_uri)),
        scope_items=items,
        username=html.escape(me.username if me else ""),
        hide_signed_in="" if me else "hidden",
        hide_signed_out="hidden" if me else "",
    )


@app.post("/oauth/authorize", include_in_schema=False)
def oauth_authorize_decision(request: Request, payload: dict[str, Any] = Body(...),
                             brewlog_session: str = Cookie(default="")) -> dict:
    """Erlauben oder Ablehnen von der Freigabeseite.

    Nur mit Sitzung und nur von der eigenen Seite: Das Cookie ist SameSite=Lax
    und reist bei fremden POSTs nicht mit, und der JSON-Inhaltstyp erzwingt
    beim Browser ohnehin eine Vorabanfrage. Die Herkunftsprüfung ist der
    Gürtel zu diesen Hosenträgern.
    """
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != _public_base(request):
        raise HTTPException(status_code=403, detail="Fremde Herkunft")
    me = auth.session_principal(brewlog_session)
    if me is None:
        raise HTTPException(status_code=401, detail="Nicht angemeldet")
    params = {k: str(v) for k, v in payload.items() if isinstance(v, (str, int))}
    try:
        req = oauth.validate_authorize(params)
    except oauth.OAuthError as exc:
        raise HTTPException(status_code=400, detail=exc.description or exc.error)
    if payload.get("decision") != "allow":
        return {"redirect": oauth.denial_redirect(req)}
    with transaction() as conn:
        target = oauth.issue_code(req, me.user_id, conn)
    return {"redirect": target}


@app.post("/oauth/token", include_in_schema=False)
async def oauth_token(request: Request) -> Response:
    """Formularkodiert laut RFC 6749 - ohne python-multipart von Hand gelesen."""
    origin = security.client_origin(request)
    if security.tracker.is_locked(origin):
        return _oauth_error(oauth.OAuthError("slow_down", "Zu viele Fehlversuche", 429))
    raw = (await request.body()).decode("utf-8", "replace")
    form = dict(parse_qsl(raw, keep_blank_values=True))
    basic = None
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            user, _, pw = base64.b64decode(header[6:]).decode().partition(":")
            basic = (unquote(user), unquote(pw))
        except ValueError:
            pass
    try:
        # Ohne umschließende Transaktion: Ein verbrauchter Code und eine wegen
        # Wiederverwendung gekappte Verbindung müssen auch dann bleiben, wenn
        # die Anfrage danach mit einem Fehler endet.
        tokens = oauth.exchange(form, basic, db.get_connection())
    except oauth.OAuthError as exc:
        if exc.error in ("invalid_grant", "invalid_client"):
            security.tracker.record_failure(origin)
        return _oauth_error(exc)
    return Response(json.dumps(tokens), media_type="application/json",
                    headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


def _mcp_caller(request: Request) -> mcp_server.Caller | Response:
    origin = security.client_origin(request)
    base = _public_base(request)
    challenge = {"WWW-Authenticate": (
        f'Bearer resource_metadata="{base}/.well-known/oauth-protected-resource"')}
    if security.tracker.is_locked(origin):
        return Response(status_code=429, headers={"Retry-After": "900"})

    header = request.headers.get("authorization", "")
    token = header[7:].strip() if header.lower().startswith("bearer ") else ""
    token = token or request.headers.get("x-api-key", "")
    if not token:
        return Response(json.dumps({"error": "invalid_token"}), status_code=401,
                        media_type="application/json", headers=challenge)

    with transaction() as conn:
        info = oauth.check_access_token(token, conn)
        if info is not None:
            security.tracker.record_success(origin)
            return mcp_server.Caller(user_id=info.user_id, can_write=info.can_write,
                                     can_suggest=info.can_suggest, name=info.client_name,
                                     first_drop_seconds=auth.first_drop_seconds(info.user_id, conn))
        # Gerätetokens gehen auch - praktisch für Claude Code oder Skripte,
        # die schon eins haben. Lese-Tokens sehen nur die Lesewerkzeuge.
        device = auth.device_principal(token, legacy_key=API_KEY, conn=conn)
        if device is not None:
            security.tracker.record_success(origin)
            return mcp_server.Caller(user_id=device.user_id, can_write=not device.read_only,
                                     can_suggest=device.can_suggest,
                                     name=device.device_name or "",
                                     first_drop_seconds=auth.first_drop_seconds(device.user_id, conn))
    security.tracker.record_failure(origin)
    return Response(json.dumps({"error": "invalid_token"}), status_code=401,
                    media_type="application/json", headers=challenge)


@app.post("/mcp", include_in_schema=False)
async def mcp_endpoint(request: Request) -> Response:
    caller = _mcp_caller(request)
    if isinstance(caller, Response):
        return caller
    try:
        body = json.loads(await request.body())
    except ValueError:
        return Response(json.dumps({"jsonrpc": "2.0", "id": None, "error": {
            "code": -32700, "message": "Parse error"}}), status_code=400,
            media_type="application/json")
    # Die Werkzeuge greifen synchron auf SQLite zu; im Thread-Pool blockieren
    # sie die Ereignisschleife nicht.
    result = await run_in_threadpool(mcp_server.handle_body, body, caller)
    if result is None:
        return Response(status_code=202)
    return Response(json.dumps(result, ensure_ascii=False), media_type="application/json")


@app.get("/mcp", include_in_schema=False)
@app.delete("/mcp", include_in_schema=False)
def mcp_no_stream() -> Response:
    """Kein Rückkanal per SSE und keine Sitzungen - das sagt 405 dem Client."""
    return Response(status_code=405, headers={"Allow": "POST"})


@app.get("/api/auth/connections")
def list_ai_connections(me: auth.Principal = Depends(require_auth)) -> list[dict]:
    out = []
    for g in oauth.list_grants(me.user_id):
        uris = json.loads(g.pop("redirectUris") or "[]")
        g["host"] = oauth.redirect_host(uris[0]) if uris else ""
        g["canWrite"] = oauth.SCOPE_WRITE in g["scope"].split()
        g["canSuggest"] = oauth.SCOPE_IDEAS in g["scope"].split()
        out.append(g)
    return out


@app.delete("/api/auth/connections/{grant_id}")
def revoke_ai_connection(grant_id: int, me: auth.Principal = Depends(require_auth)) -> dict:
    if not me.is_user:
        raise HTTPException(status_code=403, detail="Nur für angemeldete Benutzer.")
    with transaction() as conn:
        if not oauth.revoke_grant(grant_id, me.user_id, conn):
            raise HTTPException(status_code=404, detail="Verbindung nicht gefunden")
    return {"ok": True}


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


@app.middleware("http")
async def no_stale_frontend(request, call_next):
    """Verhindert, dass der Browser eine veraltete Oberfläche ausliefert.

    Ohne Cache-Control entscheidet der Browser selbst, ob er nachfragt - nach
    einem Update des Containers klebt dann die alte app.js im Cache und ein
    normales Neuladen hilft nicht. Mit "no-cache" wird über ETag revalidiert:
    unverändert kostet weiterhin nur ein 304.
    """
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    for name, value in security.SECURITY_HEADERS.items():
        response.headers.setdefault(name, value)
    return response


# --------------------------------------------------------------------------
# Web-UI
# --------------------------------------------------------------------------

def _asset_version() -> str:
    """Fingerabdruck der Oberflächendateien, als Anhängsel an ihre Adressen.

    `Cache-Control: no-cache` lässt den Browser zwar nachfragen, aber jede
    Datei für sich. Eine als App gespeicherte Seite kann deshalb ein frisches
    index.html mit einer alten app.js mischen: Die Knöpfe stehen da, ihr Code
    ist ein anderer, und beim Tippen passiert schlicht nichts - ohne
    Fehlermeldung, weil ja nichts abstürzt.

    Mit dem Fingerabdruck in der Adresse kann das nicht passieren: ändert
    sich eine der Dateien, ändern sich alle drei Adressen, und der Browser
    muss sie neu holen. Bleibt alles gleich, bleibt auch die Adresse gleich
    und der Cache greift weiter.
    """
    digest = hashlib.sha256()
    for name in ("app.js", "i18n.js", "style.css", "oauth.js", "onboarding.js",
                 "changelog.json"):
        path = WEB_DIR / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


ASSET_VERSION = _asset_version()
INDEX_HTML = (WEB_DIR / "index.html").read_text(encoding="utf-8").replace(
    "__ASSET_VERSION__", ASSET_VERSION
)


OAUTH_HTML = (WEB_DIR / "oauth.html").read_text(encoding="utf-8").replace(
    "__ASSET_VERSION__", ASSET_VERSION
)


@app.get("/")
def index() -> Response:
    return Response(INDEX_HTML, media_type="text/html; charset=utf-8")


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> FileResponse:
    """Browser fragen diesen Pfad von sich aus an, unabhängig von den Link-Tags."""
    return FileResponse(WEB_DIR / "icons" / "favicon.ico")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
