"""Ruft jeden Endpunkt einmal auf – gegen einen laufenden Server.

    python3 tests/test_endpoints.py http://localhost:8000

Die übrigen Tests prüfen die Module einzeln. Ein Handler, der eine Funktion mit
einem fehlenden Argument aufruft, fällt dort nicht auf – genau so ist ein
`_rows()` ohne Eigentümer bis in den Betrieb gelangt. Dieser Test geht deshalb
den Weg durch HTTP und meldet jeden Fehler ab 500 aufwärts.

Erwartet einen frischen Server ohne Konto.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from urllib.parse import parse_qs, urlencode, urlsplit

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"

failures: list[str] = []
opener = urllib.request.build_opener(
    urllib.request.HTTPCookieProcessor(CookieJar())
)


def call(method: str, path: str, body=None, headers=None) -> tuple[int, object]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with opener.open(req, timeout=15) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw


def raw(method: str, path: str, data: str | None = None, headers=None):
    """Ohne JSON-Annahmen: für Formulare, HTML und Antwortköpfe."""
    req = urllib.request.Request(BASE + path, data=data.encode() if data else None,
                                 method=method)
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with opener.open(req, timeout=15) as r:
            return r.status, dict(r.headers), r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()


def check(name: str, status: int, expected=(200,)) -> object:
    ok = status in expected
    print(f"  {'OK  ' if ok else 'FAIL'} {name:52} {status}")
    if not ok:
        failures.append(f"{name} -> {status}")
    return ok


def main() -> None:
    print(f"\nServer: {BASE}")

    print("\nOhne Anmeldung")
    st, _ = call("GET", "/api/health");              check("health ist offen", st)
    st, state = call("GET", "/api/auth/state");      check("auth/state ist offen", st)
    st, _ = call("GET", "/api/beans");               check("beans verlangt Anmeldung", st, (401,))

    if not state or not state.get("needsSetup"):
        print("\n  Server hat bereits ein Konto - dieser Test braucht einen frischen.")
        sys.exit(1)

    print("\nEinrichtung und Anmeldung")
    st, _ = call("POST", "/api/auth/setup",
                 {"username": "pruefer", "password": "pruef-passwort-123"})
    check("erstes Konto anlegen", st)
    st, _ = call("POST", "/api/auth/setup",
                 {"username": "zweiter", "password": "pruef-passwort-123"})
    check("zweite Einrichtung abgelehnt", st, (409,))
    st, _ = call("GET", "/api/auth/me");              check("auth/me", st)

    print("\nGeräte")
    st, dev = call("POST", "/api/devices",
                   {"name": "Prüfgerät", "category": "ESPRESSO", "defaultRatio": 2})
    check("Gerät anlegen", st)
    dev_uuid = dev["uuid"] if isinstance(dev, dict) else ""
    st, _ = call("GET", "/api/devices");              check("Geräte auflisten", st)
    st, _ = call("PUT", f"/api/devices/{dev_uuid}", {"name": "Prüfgerät 2"})
    check("Gerät ändern", st)
    st, geared = call("PUT", f"/api/devices/{dev_uuid}",
                      {"model": " Mara X ", "tempOptions": "96, 92; 94", "pressureProfiling": True})
    check("Gear-Profil speichern", st)
    good = isinstance(geared, dict) and geared.get("tempOptions") == "92,94,96" \
        and geared.get("pressureProfiling") == 1 and geared.get("model") == "Mara X"
    check("Gear-Profil vereinheitlicht", 200 if good else 500)
    st, mill = call("POST", "/api/devices", {"name": "Prüfmühle", "category": "GRINDER",
                                              "details": "8,5 Einheiten pro Umdrehung"})
    check("Mühle anlegen", st)
    if isinstance(mill, dict):
        st, _ = call("DELETE", f"/api/devices/{mill['uuid']}"); check("Mühle löschen", st)

    print("\nBohnen")
    st, bean = call("POST", "/api/beans",
                    {"name": "Prüfbohne", "weightGrams": 250, "remainingGrams": 250,
                     "roastDateEpochDay": 20700})
    check("Bohne anlegen", st)
    bean_uuid = bean["uuid"] if isinstance(bean, dict) else ""
    st, _ = call("GET", "/api/beans");                check("Bohnen auflisten", st)
    st, _ = call("PUT", f"/api/beans/{bean_uuid}", {"notes": "geändert"})
    check("Bohne ändern", st)

    print("\nTee")
    st, tea = call("POST", "/api/beans",
                   {"name": "Prüftee", "kind": "TEA", "teaType": "PUERH",
                    "weightGrams": 100, "remainingGrams": 100,
                    "roastDateEpochDay": 19000})
    check("Tee anlegen", st)
    tea_uuid = tea["uuid"] if isinstance(tea, dict) else ""
    check("Art wurde übernommen", 200 if tea.get("kind") == "TEA" else 500)
    st, gaiwan = call("POST", "/api/devices",
                      {"name": "Prüf-Gaiwan", "kind": "TEA", "category": "GAIWAN"})
    check("Tee-Gerät anlegen", st)
    gaiwan_uuid = gaiwan["uuid"] if isinstance(gaiwan, dict) else ""

    print("\nRezepte")
    st, rec = call("POST", "/api/recipes",
                   {"name": "Prüfrezept", "deviceUuid": dev_uuid, "doseGrams": 18,
                    "targetYieldGrams": 36,
                    "steps": [{"timeOffsetSeconds": 0, "instruction": "Tampen"}]})
    check("Rezept anlegen", st)
    rec_uuid = rec["uuid"] if isinstance(rec, dict) else ""
    st, recipes = call("GET", "/api/recipes");        check("Rezepte auflisten", st)
    if isinstance(recipes, list) and recipes:
        check("Schritt ist enthalten", 200 if recipes[0].get("steps") else 500)
    st, _ = call("PUT", f"/api/recipes/{rec_uuid}",
                 {"name": "Prüfrezept 2", "steps": []})
    check("Rezept ändern", st)

    print("\nBrews")
    st, brew = call("POST", "/api/brews",
                    {"beanUuid": bean_uuid, "deviceUuid": dev_uuid, "doseGrams": 18,
                     "yieldGrams": 36, "brewTimeSeconds": 35, "waterTempCelsius": 92,
                     "grindSetting": "6", "rating": 2, "sourness": 2,
                     "isDialIn": 1, "dialInRound": 1})
    check("Brew anlegen", st)
    brew_uuid = brew["uuid"] if isinstance(brew, dict) else ""
    st, listed = call("GET", "/api/brews");           check("Brews auflisten", st)

    # Mahlgrad mit deutschem Dezimalkomma muss vereinheitlicht ankommen -
    # über die Weboberfläche ebenso wie über Sync und Backup, die alle durch
    # dieselbe Schreibstelle laufen.
    st, komma = call("POST", "/api/brews",
                     {"beanUuid": bean_uuid, "deviceUuid": dev_uuid, "grindSetting": " 7,5 "})
    komma_uuid = komma["uuid"] if isinstance(komma, dict) else ""
    st, liste = call("GET", "/api/brews")
    gespeichert = next((b["grindSetting"] for b in liste if b["uuid"] == komma_uuid), None) \
        if isinstance(liste, list) else None
    check("Mahlgrad 7,5 kommt als 7.5 an", 200 if gespeichert == "7.5" else 500)
    call("DELETE", f"/api/brews/{komma_uuid}")

    # Geschmacksbeschreibung: Felder kommen an, leere Stärke bleibt leer
    st, besch = call("POST", "/api/brews",
                     {"beanUuid": bean_uuid, "deviceUuid": dev_uuid, "rating": 4,
                      "acidity": 4, "sweetness": 3, "flavorNotes": "CITRUS,BERRY",
                      "strength": None})
    besch_uuid = besch["uuid"] if isinstance(besch, dict) else ""
    st, liste = call("GET", "/api/brews")
    b = next((x for x in liste if x["uuid"] == besch_uuid), {}) if isinstance(liste, list) else {}
    check("Säure und Süße kommen an",
          200 if (b.get("acidity"), b.get("sweetness")) == (4, 3) else 500)
    check("Aromen kommen sortiert an", 200 if b.get("flavorNotes") == "BERRY,CITRUS" else 500)
    check("leere Stärke bleibt leer", 200 if b.get("strength") is None else 500)
    st, stat = call("GET", "/api/stats")
    gruppen = stat.get("flavorsByBean", []) if isinstance(stat, dict) else []
    pruef = next((g for g in gruppen if g["name"] == "Prüfbohne"), None)
    check("Statistik vergleicht Aromen je Bohne",
          200 if pruef and {n["key"] for n in pruef["notes"]} == {"BERRY", "CITRUS"} else 500)
    call("DELETE", f"/api/brews/{besch_uuid}")

    # Druck, Zeitbezug und Milch: am Brew, am Rezept, in der Statistik
    st, druck = call("POST", "/api/brews",
                     {"beanUuid": bean_uuid, "deviceUuid": dev_uuid, "rating": 5,
                      "pressureBar": "6,0", "timedFrom": "FIRST_DROP", "withMilk": 1})
    druck_uuid = druck["uuid"] if isinstance(druck, dict) else ""
    st, liste = call("GET", "/api/brews")
    b = next((x for x in liste if x["uuid"] == druck_uuid), {}) if isinstance(liste, list) else {}
    check("Druck, Zeitbezug und Milch kommen an",
          200 if (b.get("pressureBar"), b.get("timedFrom"), b.get("withMilk"))
          == (6.0, "FIRST_DROP", 1) else 500)
    st, _ = call("PUT", f"/api/brews/{druck_uuid}", {"timedFrom": "PUMP", "pressureBar": None})
    st, liste = call("GET", "/api/brews")
    b = next((x for x in liste if x["uuid"] == druck_uuid), {}) if isinstance(liste, list) else {}
    check("umschalten und leeren beim Ändern",
          200 if (b.get("timedFrom"), b.get("pressureBar")) == ("PUMP", None) else 500)
    st, _ = call("PUT", f"/api/brews/{druck_uuid}", {"pressureBar": 6})
    st, stat = call("GET", "/api/stats")
    druckstat = stat.get("pressureByBean", []) if isinstance(stat, dict) else []
    milchstat = stat.get("milkByBean", []) if isinstance(stat, dict) else []
    check("Statistik: Druck je Bohne",
          200 if any(g["name"] == "Prüfbohne" for g in druckstat) else 500)
    check("Statistik: pur gegen Milch",
          200 if any(g["name"] == "Prüfbohne" and g["milk"]["count"] == 1
                     for g in milchstat) else 500)
    st, _ = call("PUT", f"/api/brews/{druck_uuid}",
                 {"drink": "flat white", "withMilk": 0, "milkGrams": "120"})
    st, liste = call("GET", "/api/brews")
    b = next((x for x in liste if x["uuid"] == druck_uuid), {}) if isinstance(liste, list) else {}
    check("Getränk: Flat White mit 120 g, setzt Milch",
          200 if (b.get("drink"), b.get("withMilk"), b.get("milkGrams"))
          == ("FLAT_WHITE", 1, 120.0) else 500)
    st, _ = call("PUT", f"/api/brews/{druck_uuid}", {"drink": "Kakao", "milkGrams": -3})
    st, liste = call("GET", "/api/brews")
    b = next((x for x in liste if x["uuid"] == druck_uuid), {}) if isinstance(liste, list) else {}
    check("Getränk: Unbekanntes wird leer",
          200 if (b.get("drink"), b.get("milkGrams")) == ("", None) else 500)
    call("DELETE", f"/api/brews/{druck_uuid}")
    st, _ = call("PUT", f"/api/recipes/{rec_uuid}", {"drink": "CORTADO"})
    st, rezepte = call("GET", "/api/recipes")
    r = next((x for x in rezepte if x["uuid"] == rec_uuid), {}) if isinstance(rezepte, list) else {}
    check("Rezept: Cortado ist Milchgetränk",
          200 if (r.get("drink"), r.get("isMilkDrink")) == ("CORTADO", 1) else 500)
    st, _ = call("PUT", f"/api/recipes/{rec_uuid}", {"isMilkDrink": 1, "pressureBar": 9})
    st, rezepte = call("GET", "/api/recipes")
    r = next((x for x in rezepte if x["uuid"] == rec_uuid), {}) if isinstance(rezepte, list) else {}
    check("Rezept als Milchgetränk mit Druck",
          200 if (r.get("isMilkDrink"), r.get("pressureBar")) == (1, 9.0) else 500)

    st, _ = call("PUT", f"/api/brews/{brew_uuid}", {"doseGrams": 19})
    check("Brew ändern", st)

    print("\nStartseite")
    st, home = call("GET", "/api/home?lang=de");      check("Startseite", st)
    st, pre = call("GET", "/api/tea/presets")
    check("Tee-Startwerte", st if "OOLONG" in pre.get("presets", {}) else 0)
    st, gw = call("POST", "/api/devices", {"name": "Gaiwan", "category": "GAIWAN", "kind": "TEA",
                                          "volumeMl": "105"})
    check("Gaiwan mit Volumen", st)
    st, tee = call("POST", "/api/beans", {"name": "TGY", "kind": "TEA", "teaType": "OOLONG",
                                         "weightGrams": 50, "remainingGrams": 50})
    st, ses = call("POST", "/api/brews", {"beanUuid": tee.get("uuid"), "deviceUuid": gw.get("uuid"),
                   "doseGrams": 6, "yieldGrams": 105, "brewTimeSeconds": 20, "waterTempCelsius": 95,
                   "rating": 4, "rinses": 1, "infusions": [{"s": 20}, {"s": 10, "note": "Orchidee"}]})
    check("Gongfu-Sitzung speichern", st)
    st, lst = call("GET", "/api/brews")
    saved = next((b for b in lst if b.get("uuid") == ses.get("uuid")), {})
    check("Sitzung mit Aufgüssen gelesen", st if '"Orchidee"' in (saved.get("infusions") or "")
          and saved.get("rinses") == 1 else 0)
    st, devs = call("GET", "/api/devices")
    check("Gefäßvolumen gelesen", st if any(d.get("volumeMl") == 105 for d in devs) else 0)
    call("DELETE", f"/api/brews/{ses.get('uuid')}")
    call("DELETE", f"/api/beans/{tee.get('uuid')}")
    call("DELETE", f"/api/devices/{gw.get('uuid')}")
    st, rec = call("POST", "/api/recipes", {"name": "Katalog-Idee", "status": "idea",
                   "fitsProcess": "natural,kakao", "source": "https://example.org"})
    st, lst = call("GET", "/api/recipes")
    saved = next((r for r in lst if r["uuid"] == rec.get("uuid")), {})
    check("Rezept als Idee", st if saved.get("status") == "IDEA" and saved.get("fitsProcess") == "NATURAL" else 0)
    check("Rezeptliste mit Nutzung", st if all("brewCount" in r for r in lst) else 0)
    call("DELETE", f"/api/recipes/{rec.get('uuid')}")
    st, tok = call("POST", "/api/auth/devices", {"name": "ideen", "scope": "ideas"})
    check("Token nur Ideen", st if tok.get("scope") == "ideas" else 0)
    st, _ = call("POST", "/api/auth/devices", {"name": "x", "scope": "admin"})
    check("Unbekannter Umfang abgelehnt", st, (400,))
    for mode in ("straight", "milk", "surprise", "unsinn"):
        st, _ = call("GET", f"/api/home?lang=de&mode={mode}"); check(f"Startseite mit Lust {mode}", st)
    if isinstance(home, dict):
        check("Zahlen sind dabei", 200 if home.get("summary") else 500)
        recent = home.get("recentBrews") or []
        check("letzte Brews sind dabei",
              200 if recent and recent[0].get("beanName") == "Prüfbohne" else 500)
        check("Bohne des Tages ist dabei", 200 if home.get("recommendedBean") else 500)
        # Pu-Erh von 2022 darf nicht als "abgestanden" gelten - er reift
        check("Zahlen trennen Kaffee und Tee",
              200 if home["summary"].get("teaCount") == 1
              and home["summary"].get("coffeeCount") == 1 else 500)
        check("Dial-In hat eine Empfehlung",
              200 if (home.get("dialIn") or {}).get("suggestion") else 500)

    print("\nDial-In, Statistik, Backup")
    st, _ = call("GET", "/api/dialin/sessions?lang=de")
    check("Dial-In-Sitzungen (deutsch)", st)
    st, _ = call("GET", "/api/dialin/sessions?lang=en")
    check("Dial-In-Sitzungen (englisch)", st)
    st, sug = call("GET", f"/api/dialin/suggest?beanUuid={bean_uuid}&deviceUuid={dev_uuid}&lang=de")
    check("Dial-In-Empfehlung", st)
    if isinstance(sug, dict) and sug.get("suggestion"):
        check("Empfehlung hat einen Titel",
              200 if sug["suggestion"].get("title") else 500)
    print("\nZeitmessung ab den ersten Tropfen")
    st, ich = call("GET", "/api/auth/me")
    check("Konto misst anfangs ab Pumpe", 200 if ich.get("firstDropSeconds") == 0 else 500)
    st, vorher = call("GET", f"/api/dialin/suggest?beanUuid={bean_uuid}&deviceUuid={dev_uuid}&lang=de")
    st, gesetzt = call("PUT", "/api/auth/preferences", {"firstDropSeconds": 8})
    check("Vorlauf speichern", 200 if gesetzt.get("firstDropSeconds") == 8 else 500)
    st, nachher = call("GET", f"/api/dialin/suggest?beanUuid={bean_uuid}&deviceUuid={dev_uuid}&lang=de")
    fv = (vorher.get("suggestion") or {}).get("targetWindowSeconds") if isinstance(vorher, dict) else None
    fn = (nachher.get("suggestion") or {}).get("targetWindowSeconds") if isinstance(nachher, dict) else None
    check("Zielfenster wandert um 8 s nach vorn",
          200 if fv and fn and [a - b for a, b in zip(fv, fn)] == [8, 8] else 500)
    call("PUT", "/api/auth/preferences", {"firstDropSeconds": 0})

    print("\nDial-In abschließen")
    def offene():
        st, s = call("GET", "/api/dialin/sessions?lang=de")
        return [x for x in (s or []) if x.get("beanUuid") == bean_uuid
                and x.get("deviceUuid") == dev_uuid]
    vorher_offen = len(offene())
    st, _ = call("POST", "/api/dialin/close",
                 {"beanUuid": bean_uuid, "deviceUuid": dev_uuid, "done": True})
    check("Sitzung abschließen", st)
    check("Abgeschlossene Sitzung verschwindet",
          200 if vorher_offen == 1 and not offene() else 500)
    st, _ = call("POST", "/api/dialin/close",
                 {"beanUuid": bean_uuid, "deviceUuid": dev_uuid, "done": False})
    check("Wieder öffnen (Rückgängig)", 200 if st == 200 and offene() else 500)
    st, _ = call("POST", "/api/dialin/close", {"beanUuid": "gibt-es-nicht", "deviceUuid": dev_uuid})
    check("Unbekannte Sitzung ist 404", 200 if st == 404 else 500)
    st, _ = call("POST", "/api/dialin/close", {"beanUuid": 5})
    check("Kaputte Anfrage ist 400", 200 if st == 400 else 500)

    print("\nFalsches Passwort meldet nicht ab")
    st, _ = call("POST", "/api/auth/password", {"current": "falsch-falsch", "new": "egal-egal-egal"})
    check("falsches aktuelles Passwort ist 403", 200 if st == 403 else 500)
    st, _ = call("GET", "/api/auth/me")
    check("danach weiter angemeldet", st)

    print("\nWillkommen und Was ist neu")
    st, ich = call("GET", "/api/auth/me")
    check("Neues Konto hat keine Version gesehen",
          200 if ich.get("seenVersion") is None and ich.get("checklistHidden") is False else 500)
    st, r = call("PUT", "/api/auth/preferences", {"seenVersion": "1.4.0", "checklistHidden": True})
    check("Version und Liste speichern",
          200 if r.get("seenVersion") == "1.4.0" and r.get("checklistHidden") is True else 500)
    st, ich = call("GET", "/api/auth/me")
    check("Zustand bleibt am Konto",
          200 if ich.get("seenVersion") == "1.4.0" and ich.get("firstDropSeconds") == 0 else 500)
    st, _ = call("PUT", "/api/auth/preferences", {"seenVersion": "<script>"})
    check("Unsinnige Version wird abgelehnt", 200 if st == 400 else 500)
    call("PUT", "/api/auth/preferences", {"checklistHidden": False})

    st, stats = call("GET", "/api/stats");            check("Statistik", st)
    if isinstance(stats, dict):
        check("Statistik trennt Tee", 200 if "byTea" in stats else 500)
    st, backup = call("GET", "/api/backup");          check("Backup lesen", st)
    st, _ = call("POST", "/api/backup", backup);      check("Backup einspielen", st)

    print("\nKonten und Tokens")
    st, _ = call("GET", "/api/auth/users");           check("Konten auflisten", st)
    st, zweit = call("POST", "/api/auth/users",
                     {"username": "zweitkonto", "password": "zweit-passwort-123"})
    check("Konto anlegen", st)

    print("\nPasswort durch Verwalter zurücksetzen")
    # Eigene Sitzung für das zweite Konto, getrennt von der des Verwalters
    other = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))

    def as_other(method, path, body=None):
        req = urllib.request.Request(BASE + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Content-Type": "application/json"})
        try:
            with other.open(req, timeout=15) as r:
                raw_body = r.read().decode()
                return r.status, (json.loads(raw_body) if raw_body else None)
        except urllib.error.HTTPError as e:
            return e.code, None

    st, _ = as_other("POST", "/api/auth/login", {"username": "zweitkonto", "password": "zweit-passwort-123"})
    check("zweites Konto meldet sich an", st)
    zid = zweit.get("id") if isinstance(zweit, dict) else None
    st, r = call("POST", f"/api/auth/users/{zid}/password")
    neu = r.get("password") if isinstance(r, dict) else None
    check("Verwalter setzt zurück", 200 if st == 200 and neu and len(neu) >= 16 else 500)
    st, _ = as_other("GET", "/api/auth/me")
    check("alte Sitzung ist beendet", 200 if st == 401 else 500)
    st, _ = as_other("POST", "/api/auth/login", {"username": "zweitkonto", "password": "zweit-passwort-123"})
    check("altes Passwort gilt nicht mehr", 200 if st == 401 else 500)
    st, _ = as_other("POST", "/api/auth/login", {"username": "zweitkonto", "password": neu or ""})
    check("Einmal-Passwort meldet an", st)
    st, _ = as_other("POST", f"/api/auth/users/{zid}/password")
    check("nur Verwalter dürfen zurücksetzen", 200 if st == 403 else 500)

    print("\nFremde Datensätze")
    st, eigene_bohne = call("POST", "/api/beans", {"name": "Prüf-Eigentum"})
    fremd_uuid = eigene_bohne.get("uuid") if isinstance(eigene_bohne, dict) else ""
    st, _ = as_other("POST", "/api/beans", {"name": "übernommen", "uuid": fremd_uuid})
    check("fremde uuid beim Anlegen ist 409", 200 if st == 409 else 500)
    st, bohnen = call("GET", "/api/beans")
    check("eigene Bohne bleibt erhalten",
          200 if any(b.get("uuid") == fremd_uuid and b.get("name") == "Prüf-Eigentum"
                     for b in (bohnen or [])) else 500)
    call("DELETE", f"/api/beans/{fremd_uuid}")
    st, ich = call("GET", "/api/auth/me")
    st, alle = call("GET", "/api/auth/users")
    eigene = next((u["id"] for u in (alle or []) if u["username"] == "pruefer"), None)
    st, _ = call("POST", f"/api/auth/users/{eigene}/password")
    check("eigenes Konto nicht über diesen Weg", 200 if st == 400 else 500)
    st, _ = call("POST", "/api/auth/users/99999/password")
    check("unbekanntes Konto ist 404", 200 if st == 404 else 500)
    st, tok = call("POST", "/api/auth/devices", {"name": "Prüf-Token"})
    check("Token erzeugen", st)
    st, tokens = call("GET", "/api/auth/devices");    check("Tokens auflisten", st)

    if isinstance(tok, dict) and tok.get("token"):
        # Leeres Cookie: sonst schickt der Client seine Sitzung mit, der Server
        # nimmt die zuerst - und der Test prüfte gar nicht das Token.
        st, _ = call("GET", "/api/beans", headers={"X-API-Key": tok["token"], "Cookie": ""})
        check("Zugriff mit Gerätetoken", st)
        st, _ = call("PUT", "/api/auth/preferences", {"firstDropSeconds": 5},
                     headers={"X-API-Key": tok["token"], "Cookie": ""})
        check("Gerätetoken ändert keine Einstellungen", st, (403,))

    print("\nToken mit Leserecht")
    st, lese = call("POST", "/api/auth/devices", {"name": "Homepage", "readOnly": True})
    check("Lese-Token erzeugen", st)
    check("als nur lesend gemeldet", 200 if isinstance(lese, dict) and lese.get("scope") == "read" else 500)
    st, _ = call("POST", "/api/auth/devices", {"name": "Tippfehler", "scope": "reed"})
    check("unbekannter Umfang wird abgelehnt", st, (400,))
    if isinstance(lese, dict) and lese.get("token"):
        L = {"X-API-Key": lese["token"], "Cookie": ""}
        st, _ = call("GET", "/api/home?lang=de", headers=L);  check("liest Startseite", st)
        st, _ = call("GET", "/api/beans", headers=L);         check("liest Bohnen", st)
        st, _ = call("GET", "/api/stats", headers=L);         check("liest Statistik", st)
        # Jeder schreibende Weg - auch Sync und Backup-Import spielen Daten ein
        for method, path, body, name in [
            ("POST", "/api/beans", {"name": "Eindringling"}, "Bohne anlegen"),
            ("PUT", f"/api/beans/{bean_uuid}", {"name": "überschrieben"}, "Bohne ändern"),
            ("DELETE", f"/api/beans/{bean_uuid}", None, "Bohne löschen"),
            ("POST", "/api/brews", {"beanUuid": bean_uuid}, "Brew anlegen"),
            ("POST", "/api/sync", {"since": 0, "changes": {}}, "Sync"),
            ("POST", "/api/backup", {"beans": [], "brews": []}, "Backup einspielen"),
            ("PUT", "/api/auth/preferences", {"firstDropSeconds": 3}, "Einstellung ändern"),
            ("POST", "/api/auth/devices", {"name": "Nachschub"}, "weiteres Token erzeugen"),
        ]:
            st, _ = call(method, path, body, headers=L)
            check(f"verweigert: {name}", st, (403,))
        st, beans_nach = call("GET", "/api/beans")
        check("Bohne ist unverändert",
              200 if any(b["uuid"] == bean_uuid and b["name"] != "überschrieben" for b in beans_nach) else 500)
    if isinstance(tokens, list) and tokens:
        st, _ = call("DELETE", f"/api/auth/devices/{tokens[0]['tokenHash']}")
        check("Token widerrufen", st)

    ro_token = lese.get("token") if isinstance(lese, dict) else None
    print("\nKI-Apps (OAuth und MCP)")
    st, prm = call("GET", "/.well-known/oauth-protected-resource")
    check("Ressourcen-Metadaten offen", st)
    st, asm = call("GET", "/.well-known/oauth-authorization-server")
    check("Server-Metadaten offen", st)
    st, _ = call("GET", "/.well-known/oauth-protected-resource/mcp")
    check("Ressourcen-Metadaten unter /mcp", st)
    if isinstance(prm, dict) and isinstance(asm, dict):
        check("resource endet auf /mcp", 200 if prm["resource"].endswith("/mcp") else 500)
        check("S256 angekündigt",
              200 if asm.get("code_challenge_methods_supported") == ["S256"] else 500)

    st, hdrs, _ = raw("POST", "/mcp", json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
                      {"Content-Type": "application/json"})
    check("MCP ohne Token -> 401", st, (401,))
    check("401 zeigt auf die Metadaten",
          200 if "resource_metadata=" in {k.lower(): v for k, v in hdrs.items()}.get("www-authenticate", "") else 500)

    redirect = "https://claude.ai/api/mcp/auth_callback"
    st, reg = call("POST", "/oauth/register",
                   {"redirect_uris": [redirect], "client_name": "Prüf-KI",
                    "token_endpoint_auth_method": "none"})
    check("Client registrieren", st, (201,))
    st, _ = call("POST", "/oauth/register", {"redirect_uris": ["http://evil.example/cb"]})
    check("unsichere Rücksprungadresse abgelehnt", st, (400,))
    client_id = reg.get("client_id", "") if isinstance(reg, dict) else ""

    verifier = base64.urlsafe_b64encode(os.urandom(40)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    query = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
             "code_challenge": challenge, "code_challenge_method": "S256",
             "state": "s1", "scope": "brewlog:read brewlog:write"}
    st, _, page = raw("GET", "/oauth/authorize?" + urlencode(query))
    check("Freigabeseite", st)
    check("Freigabeseite nennt die App", 200 if "Prüf-KI" in page else 500)
    check("Freigabeseite: angemeldet", 200 if "Erlauben" in page and 'id="signedIn" >' in page else 500)
    st, _, page = raw("GET", "/oauth/authorize?" + urlencode({**query, "redirect_uri": "https://evil.example/"}))
    check("fremde Rücksprungadresse -> Fehlerseite", st, (400,))

    st, dec = call("POST", "/oauth/authorize", {**query, "decision": "allow"},
                   {"Origin": "https://evil.example"})
    check("Erlauben von fremder Herkunft abgelehnt", st, (403,))
    st, dec = call("POST", "/oauth/authorize", {**query, "decision": "deny"})
    check("Ablehnen leitet mit Fehler zurück",
          200 if isinstance(dec, dict) and "error=access_denied" in dec.get("redirect", "") else 500)
    st, dec = call("POST", "/oauth/authorize", {**query, "decision": "allow"})
    check("Erlauben", st)
    target = dec.get("redirect", "") if isinstance(dec, dict) else ""
    code = parse_qs(urlsplit(target).query).get("code", [""])[0]
    check("Code und state im Rücksprung",
          200 if code and "state=s1" in target and target.startswith(redirect) else 500)

    form = {"grant_type": "authorization_code", "code": code, "client_id": client_id,
            "redirect_uri": redirect, "code_verifier": verifier}
    st, _, body = raw("POST", "/oauth/token", urlencode(form),
                      {"Content-Type": "application/x-www-form-urlencoded"})
    check("Code gegen Token", st)
    oa = json.loads(body) if st == 200 else {}
    st, _, _ = raw("POST", "/oauth/token", urlencode(form),
                   {"Content-Type": "application/x-www-form-urlencoded"})
    check("Code zweimal -> abgelehnt", st, (400,))

    bearer = {"Authorization": "Bearer " + oa.get("access_token", ""),
              "Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

    def mcp_call(method, params=None, msg_id=1):
        msg = {"jsonrpc": "2.0", "method": method}
        if msg_id is not None:
            msg["id"] = msg_id
        if params is not None:
            msg["params"] = params
        st, _, body = raw("POST", "/mcp", json.dumps(msg), bearer)
        return st, (json.loads(body) if body else None)

    st, init = mcp_call("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "pruef", "version": "1"}})
    check("MCP initialize", st)
    st, _ = mcp_call("notifications/initialized", msg_id=None)
    check("MCP Benachrichtigung -> 202", st, (202,))
    st, tl = mcp_call("tools/list")
    names = [t["name"] for t in tl["result"]["tools"]] if st == 200 else []
    check("MCP tools/list mit log_brew", 200 if "log_brew" in names else 500)
    st, res = mcp_call("tools/call", {"name": "get_overview", "arguments": {}})
    check("MCP get_overview", 200 if st == 200 and not res["result"]["isError"] else 500)
    st, res = mcp_call("tools/call", {"name": "log_brew", "arguments": {
        "bean_id": bean_uuid, "device_id": dev_uuid, "dose_g": 18, "yield_g": 40,
        "time_s": 28, "rating": 4, "notes": "per MCP"}})
    ok = st == 200 and not res["result"]["isError"]
    check("MCP log_brew", 200 if ok else 500)
    if ok:
        mcp_brew = json.loads(res["result"]["content"][0]["text"])["saved"]["id"]
        st, brews_now = call("GET", "/api/brews")
        check("Brew aus MCP in der Web-API",
              200 if any(b["uuid"] == mcp_brew and b["notes"] == "per MCP" for b in brews_now) else 500)
        call("DELETE", f"/api/brews/{mcp_brew}")
    st, _, _ = raw("GET", "/mcp", None, bearer)
    check("GET /mcp -> 405 (kein SSE)", st, (405,))

    st, _, body = raw("POST", "/oauth/token", urlencode({
        "grant_type": "refresh_token", "refresh_token": oa.get("refresh_token", ""),
        "client_id": client_id}), {"Content-Type": "application/x-www-form-urlencoded"})
    check("Token auffrischen", st)
    st, _ = mcp_call("ping")
    check("altes Zugriffstoken danach ungültig", st, (401,))

    st, conns = call("GET", "/api/auth/connections")
    check("Verbindungen auflisten", 200 if st == 200 and len(conns) == 1 else 500)
    if st == 200 and conns:
        st, _ = call("DELETE", f"/api/auth/connections/{conns[0]['id']}")
        check("Verbindung trennen", st)

    if ro_token:
        ro = {"Authorization": "Bearer " + ro_token, "Content-Type": "application/json"}
        st, _, body = raw("POST", "/mcp", json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}), ro)
        tl = json.loads(body) if st == 200 else {}
        names = [t["name"] for t in tl.get("result", {}).get("tools", [])]
        check("Lesetoken über MCP: nur Lesewerkzeuge",
              200 if names and "log_brew" not in names and "get_overview" in names else 500)

    print("\nLöschen")
    st, _ = call("DELETE", f"/api/brews/{brew_uuid}");    check("Brew löschen", st)
    st, _ = call("DELETE", f"/api/recipes/{rec_uuid}");   check("Rezept löschen", st)
    st, _ = call("DELETE", f"/api/beans/{bean_uuid}");    check("Bohne löschen", st)
    st, _ = call("DELETE", f"/api/beans/{tea_uuid}");     check("Tee löschen", st)
    st, _ = call("DELETE", f"/api/devices/{dev_uuid}");   check("Gerät löschen", st)
    st, _ = call("DELETE", f"/api/devices/{gaiwan_uuid}");check("Tee-Gerät löschen", st)

    print("\nAbmelden")
    st, _ = call("POST", "/api/auth/logout");         check("Abmelden", st)
    st, _ = call("GET", "/api/beans")
    check("danach kein Zugriff mehr", st, (401,))

    print()
    if failures:
        print(f"FEHLGESCHLAGEN: {len(failures)}")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alle Endpunkte antworten wie erwartet.")


if __name__ == "__main__":
    main()
