"""MCP-Werkzeuge und OAuth-Ablauf - ohne Server, direkt gegen SQLite.

    python3 tests/test_mcp.py

Geprüft wird, was ein Sprachmodell falsch machen kann (fehlende Angaben,
Namen statt IDs, fremde Felder), und was ein Angreifer versuchen könnte
(falscher PKCE-Wert, fremde Rücksprungadresse, wiederverwendete Tokens).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ["BREWLOG_DB"] = os.path.join(tempfile.mkdtemp(), "mcp.db")

from brewlog import auth, db, mcp, oauth  # noqa: E402

failures: list[str] = []


def check(name: str, got, expected=True) -> None:
    ok = got == expected
    print(f"  {'OK  ' if ok else 'FAIL'} {name:58} {got!r:.60}")
    if not ok:
        failures.append(f"{name}: {got!r} statt {expected!r}")


def rpc(method: str, params: dict | None = None, caller=None, msg_id=1):
    msg = {"jsonrpc": "2.0", "id": msg_id, "method": method}
    if params is not None:
        msg["params"] = params
    return mcp.handle_body(msg, caller)


def call(caller, tool: str, **args):
    res = rpc("tools/call", {"name": tool, "arguments": args}, caller)["result"]
    text = res["content"][0]["text"]
    return res["isError"], (text if res["isError"] else json.loads(text))


def setup():
    db.init_db()
    conn = db.get_connection()
    auth.init_auth(conn)
    oauth.init_oauth(conn)
    alice = auth.create_user("alice", "langes-passwort-1", conn)["id"]
    bob = auth.create_user("bob", "langes-passwort-2", conn)["id"]
    return conn, alice, bob


def test_protocol(writer, reader):
    print("\nProtokoll")
    init = rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                              "clientInfo": {"name": "t", "version": "1"}}, writer)
    check("initialize nennt die angefragte Version",
          init["result"]["protocolVersion"], "2025-06-18")
    check("initialize mit unbekannter Version -> eigene",
          rpc("initialize", {"protocolVersion": "1999-01-01"}, writer)["result"]["protocolVersion"],
          mcp.PROTOCOL_VERSIONS[0])
    check("Anleitung wird mitgeliefert", "get_overview" in init["result"]["instructions"])
    check("Benachrichtigung bekommt keine Antwort",
          mcp.handle_body({"jsonrpc": "2.0", "method": "notifications/initialized"}, writer), None)
    check("ping", rpc("ping", caller=writer)["result"], {})
    check("unbekannte Methode -> -32601",
          rpc("foo/bar", caller=writer)["error"]["code"], -32601)
    check("kein JSON-RPC -> -32600", mcp.handle_body({"id": 1}, writer)["error"]["code"], -32600)
    batch = mcp.handle_body([{"jsonrpc": "2.0", "id": 1, "method": "ping"},
                             {"jsonrpc": "2.0", "method": "notifications/x"}], writer)
    check("Stapel: nur Antworten auf Anfragen", len(batch), 1)

    names = [t["name"] for t in rpc("tools/list", caller=writer)["result"]["tools"]]
    check("Schreibrecht sieht log_brew", "log_brew" in names)
    check("nichts zum Löschen", any("delete" in n for n in names), False)
    ro = [t["name"] for t in rpc("tools/list", caller=reader)["result"]["tools"]]
    check("Leserecht sieht kein log_brew", "log_brew" in ro, False)
    check("Leserecht sieht get_overview", "get_overview" in ro)
    for tool in rpc("tools/list", caller=writer)["result"]["tools"]:
        schema = tool["inputSchema"]
        if set(schema["required"]) - set(schema["properties"]):
            check(f"{tool['name']}: Pflichtfelder im Schema", False)


def test_tools(conn, writer, reader, other):
    print("\nWerkzeuge")
    err, bean = call(writer, "add_bean", name="Peru Rutas del Inca", roaster="Käthe",
                     process="WASHED", roast_level="LIGHT", roast_date="2026-11-20",
                     weight_g=250)
    check("add_bean klappt", err, False)
    bean_id = bean["saved"]["id"]
    check("Röstdatum als Tag zurück", bean["saved"]["roast_date"], "2026-11-20")
    check("Vorrat = Gewicht", bean["saved"]["remaining_g"], 250)
    err, _ = call(writer, "add_bean", name="Guji", roaster="Käthe")
    err, tea = call(writer, "add_bean", name="Sencha", kind="TEA", tea_type="GREEN")
    check("Tee mit Sorte", tea["saved"].get("tea_type"), "GREEN")

    err, txt = call(reader, "add_bean", name="X")
    check("Leserecht darf nicht schreiben", (err, "nur lesen" in txt), (True, True))

    conn.execute("INSERT INTO devices (uuid, ownerId, name, category, createdAtEpochMillis, "
                 "updatedAtEpochMillis) VALUES ('mara', ?, 'Mara X', 'ESPRESSO', 1, 1)",
                 (writer.user_id,))

    err, rec = call(writer, "add_recipe", name="Big Sur", device_id="mara", dose_g=18,
                    target_yield_g=80, water_temp_c=95, grind="20", pressure_bar=6,
                    steps=[{"time_s": 0, "instruction": "Pumpe auf 6 bar"}])
    check("add_recipe klappt", err, False)
    recipe_id = rec["saved"]["id"]
    check("Schritte gespeichert", len(rec["saved"]["steps"]), 1)
    err, rec2 = call(writer, "update_recipe", recipe_id=recipe_id, water_temp_c=93)
    check("update_recipe lässt Schritte stehen", len(rec2["saved"]["steps"]), 1)

    err, txt = call(writer, "log_brew", dose_g=18, yield_g=40)
    check("log_brew ohne Bohne -> Fehler", (err, "bean_id" in txt), (True, True))
    err, txt = call(writer, "log_brew", bean_id=bean_id, dose_g=18)
    check("log_brew ohne yield -> Nachfrage", (err, "yield_g" in txt), (True, True))
    err, txt = call(writer, "log_brew", bean_id="gibtsnicht", dose_g=18, yield_g=40)
    check("unbekannte Bohne -> Fehler", err, True)
    err, txt = call(writer, "log_brew", bean_id=bean_id, dose_g=18, yield_g=40, dosis=3)
    check("unbekanntes Feld -> Fehler", (err, "dosis" in txt), (True, True))
    err, txt = call(writer, "log_brew", bean_id=bean_id, dose_g=18, yield_g=40, rating=7)
    check("rating 7 -> Fehler", err, True)
    err, txt = call(writer, "log_brew", bean_id=bean_id, dose_g=18, yield_g=40,
                    date="2099-01-01")
    check("Zukunftsdatum -> Fehler", err, True)

    err, out = call(writer, "log_brew", bean_id="peru", device_id="Mara",
                    dose_g=18, yield_g=40, time_s=28, timed_from="first_drop",
                    grind="20,5", pressure_bar="6,5", rating=4, too_sour=1,
                    sweetness=4, flavor_notes=["BERRY", "CARAMEL"],
                    notes="süß, Erdbeere", date="2026-12-08T09:15")
    check("log_brew mit Namen statt IDs", err, False)
    b = out["saved"]
    check("Bohne aufgelöst", b["bean_id"], bean_id)
    check("Gerät aufgelöst", b["device_id"], "mara")
    check("Mahlgrad vereinheitlicht", b["grind"], "20.5")
    check("Druck mit Komma", b["pressure_bar"], 6.5)
    check("Zeitbezug", b["timed_from"], "first_drop")
    check("Datum örtlich", b["date"], "2026-12-08 09:15")
    check("Aromen", b["flavor_notes"], ["BERRY", "CARAMEL"])
    check("Verhältnis berechnet", b["ratio"], 2.22)
    check("Vorrat abgezogen",
          conn.execute("SELECT remainingGrams FROM beans WHERE uuid=?", (bean_id,)).fetchone()[0],
          232.0)
    check("Temperatur nicht erfunden (kein Vorbrew)", "water_temp_c" in
          (out["filled_in_automatically"] or {}), False)

    err, out = call(writer, "log_brew", bean_id=bean_id, recipe_id="Big Sur")
    check("log_brew aus Rezept", err, False)
    check("Rezept füllt Dosis", out["saved"]["dose_g"], 18)
    check("Rezept füllt Ausbeute", out["saved"]["yield_g"], 80)
    check("Rezept füllt Gerät", out["saved"]["device_id"], "mara")
    check("Gefülltes wird gemeldet", "dose_g" in out["filled_in_automatically"])
    check("Rating-Vorgabe wird gemeldet", "rating" in out["filled_in_automatically"])
    big_sur_id = out["saved"]["id"]

    err, out = call(writer, "log_brew", bean_id=bean_id, device_id="mara", dose_g=18,
                    yield_g=36)
    check("Temperatur vom letzten Brew am Gerät", out["saved"]["water_temp_c"], 93)

    err, out = call(writer, "log_brew", bean_id=bean_id, device_id="mara", dose_g=18,
                    yield_g=36, dial_in=True)
    check("Dial-In-Runde 1", out["saved"]["dial_in_round"], 1)
    err, out = call(writer, "log_brew", bean_id=bean_id, device_id="mara", dose_g=18,
                    yield_g=38, dial_in=True)
    check("Dial-In-Runde zählt hoch", out["saved"]["dial_in_round"], 2)

    err, upd = call(writer, "update_brew", brew_id=big_sur_id, rating=5, with_milk=True)
    check("update_brew", (upd["saved"]["rating"], upd["saved"]["with_milk"]), (5, True))
    check("update_brew lässt Rest stehen", upd["saved"]["yield_g"], 80)
    err, txt = call(writer, "update_brew", brew_id=big_sur_id)
    check("update_brew ohne Änderung -> Fehler", err, True)

    err, ov = call(writer, "get_overview")
    check("Überblick: 3 Bohnen", len(ov["beans"]), 3)
    check("Überblick: 5 letzte Brews", len(ov["recent_brews"]), 5)
    check("Überblick: Zeitbezug-Vorgabe", ov["settings"]["default_timed_from"], "pump")
    err, lb = call(writer, "list_brews", bean_id=bean_id, limit=2)
    check("list_brews filtert und begrenzt", (lb["total"], len(lb["brews"])), (5, 2))
    err, one = call(writer, "get_brew", brew_id=big_sur_id)
    check("get_brew", one["id"], big_sur_id)
    err, sug = call(writer, "get_dialin_suggestion", bean_id=bean_id, device_id="mara")
    check("Dial-In-Vorschlag", sug["has_history"])
    err, rl = call(writer, "list_recipes")
    check("list_recipes mit Schritten", rl["recipes"][0]["steps"][0]["instruction"],
          "Pumpe auf 6 bar")
    err, beans = call(writer, "update_bean", bean_id="Guji", archived=True)
    check("update_bean archiviert", beans["saved"].get("archived"), True)
    err, lbn = call(writer, "list_beans")
    check("archivierte fehlen ohne include_archived", len(lbn["beans"]), 2)

    err, txt = call(writer, "log_brew", bean_id="e", dose_g=1, yield_g=1)
    check("mehrdeutiger Name -> Nachfrage", (err, "mehrdeutig" in txt), (True, True))

    # Fremde Daten bleiben fremd
    err, ov = call(other, "get_overview")
    check("anderer Benutzer sieht nichts", (len(ov["beans"]), len(ov["recent_brews"])), (0, 0))
    err, txt = call(other, "get_brew", brew_id=big_sur_id)
    check("fremder Brew per ID -> nicht gefunden", err, True)
    err, txt = call(other, "update_brew", brew_id=big_sur_id, rating=1)
    check("fremden Brew ändern -> nicht gefunden", err, True)

    # Fehler mitten im Schreiben hinterlässt nichts
    before = conn.execute("SELECT COUNT(*) FROM brews").fetchone()[0]
    err, _ = call(writer, "log_brew", bean_id=bean_id, dose_g=18, yield_g=40,
                  date="kein datum")
    check("ungültiges Datum -> nichts gespeichert",
          (err, conn.execute("SELECT COUNT(*) FROM brews").fetchone()[0]), (True, before))


def _pkce():
    verifier = base64.urlsafe_b64encode(os.urandom(40)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def test_oauth(conn, alice, bob):
    print("\nOAuth")
    redirect = "https://claude.ai/api/mcp/auth_callback"
    for bad in (["http://evil.example/cb"], ["https://x.example/cb#frag"], [], "x"):
        try:
            oauth.register_client({"redirect_uris": bad}, conn)
            check(f"Registrierung abgelehnt: {bad!r}", False)
        except oauth.OAuthError:
            check(f"Registrierung abgelehnt: {bad!r}", True)
    reg = oauth.register_client({"redirect_uris": [redirect], "client_name": "Claude"}, conn)
    check("Registrierung öffentlich (ohne Geheimnis)", "client_secret" in reg, False)
    local = oauth.register_client({"redirect_uris": ["http://localhost:6274/cb"]}, conn)
    check("localhost über http erlaubt", bool(local["client_id"]))
    conf = oauth.register_client({"redirect_uris": [redirect],
                                  "token_endpoint_auth_method": "client_secret_post"}, conn)
    check("vertraulicher Client bekommt Geheimnis", bool(conf.get("client_secret")))

    verifier, challenge = _pkce()
    params = {"client_id": reg["client_id"], "redirect_uri": redirect,
              "response_type": "code", "code_challenge": challenge,
              "code_challenge_method": "S256", "state": "xyz",
              "resource": "https://brewlog.example/mcp"}

    for key, value, label in (("client_id", "falsch", "unbekannter Client"),
                              ("redirect_uri", "https://evil.example/cb", "fremde Rücksprungadresse"),
                              ("code_challenge_method", "plain", "PKCE plain"),
                              ("response_type", "token", "implizit")):
        try:
            oauth.validate_authorize({**params, key: value}, conn)
            check(f"authorize abgelehnt: {label}", False)
        except oauth.OAuthError:
            check(f"authorize abgelehnt: {label}", True)

    req = oauth.validate_authorize(params, conn)
    check("Umfang ohne Angabe: lesen und schreiben", req.scope, "brewlog:read brewlog:write")
    check("Umfang nur lesen bleibt nur lesen",
          oauth.validate_authorize({**params, "scope": "brewlog:read admin"}, conn).scope,
          "brewlog:read")
    check("Ablehnung leitet mit Fehler zurück",
          "error=access_denied" in oauth.denial_redirect(req) and "state=xyz" in oauth.denial_redirect(req))

    target = oauth.issue_code(req, alice, conn)
    code = dict(p.split("=") for p in target.split("?")[1].split("&"))["code"]
    check("Code mit state zurück", "state=xyz" in target)

    form = {"grant_type": "authorization_code", "code": code, "client_id": reg["client_id"],
            "redirect_uri": redirect, "code_verifier": "x" * 50}
    try:
        oauth.exchange(form, None, conn)
        check("falscher PKCE-Wert abgelehnt", False)
    except oauth.OAuthError as e:
        check("falscher PKCE-Wert abgelehnt", e.error, "invalid_grant")
    try:
        oauth.exchange({**form, "code_verifier": verifier}, None, conn)
        check("Code nach Fehlversuch verbraucht", False)
    except oauth.OAuthError:
        check("Code nach Fehlversuch verbraucht", True)

    code = dict(p.split("=") for p in oauth.issue_code(req, alice, conn)
                .split("?")[1].split("&"))["code"]
    tokens = oauth.exchange({**form, "code": code, "code_verifier": verifier}, None, conn)
    check("Tokens ausgegeben", sorted(tokens), sorted(
        ["access_token", "token_type", "expires_in", "refresh_token", "scope"]))
    info = oauth.check_access_token(tokens["access_token"], conn)
    check("Zugriffstoken gehört alice", (info.user_id, info.can_write), (alice, True))
    check("Zugriffstoken als Client-Name", info.client_name, "Claude")
    try:
        oauth.exchange({**form, "code": code, "code_verifier": verifier}, None, conn)
        check("Code zweimal -> abgelehnt", False)
    except oauth.OAuthError:
        check("Code zweimal -> abgelehnt", True)

    try:
        oauth.exchange({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                        "client_id": local["client_id"]}, None, conn)
        check("Auffrischen mit fremdem Client abgelehnt", False)
    except oauth.OAuthError:
        check("Auffrischen mit fremdem Client abgelehnt", True)
    fresh = oauth.exchange({"grant_type": "refresh_token",
                            "refresh_token": tokens["refresh_token"],
                            "client_id": reg["client_id"]}, None, conn)
    check("Auffrischen klappt", bool(fresh["access_token"]))
    check("altes Zugriffstoken ungültig",
          oauth.check_access_token(tokens["access_token"], conn), None)
    check("neues Zugriffstoken gültig",
          oauth.check_access_token(fresh["access_token"], conn) is not None)
    try:
        oauth.exchange({"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                        "client_id": reg["client_id"]}, None, conn)
        check("altes Auffrischungstoken -> abgelehnt", False)
    except oauth.OAuthError:
        check("altes Auffrischungstoken -> abgelehnt", True)
    check("Wiederverwendung kappt die Verbindung",
          oauth.check_access_token(fresh["access_token"], conn), None)

    # Vertraulicher Client braucht sein Geheimnis
    req2 = oauth.validate_authorize({**params, "client_id": conf["client_id"]}, conn)
    code2 = dict(p.split("=") for p in oauth.issue_code(req2, bob, conn)
                 .split("?")[1].split("&"))["code"]
    form2 = {**form, "client_id": conf["client_id"], "code": code2, "code_verifier": verifier}
    try:
        oauth.exchange(form2, None, conn)
        check("vertraulicher Client ohne Geheimnis abgelehnt", False)
    except oauth.OAuthError as e:
        check("vertraulicher Client ohne Geheimnis abgelehnt", e.status, 401)
    code2 = dict(p.split("=") for p in oauth.issue_code(req2, bob, conn)
                 .split("?")[1].split("&"))["code"]
    t2 = oauth.exchange({**form2, "code": code2}, (conf["client_id"], conf["client_secret"]), conn)
    check("vertraulicher Client mit Basic-Auth", bool(t2["access_token"]))

    grants = oauth.list_grants(bob, conn)
    check("Verbindung in der Liste", len(grants), 1)
    check("alice kann bobs Verbindung nicht trennen",
          oauth.revoke_grant(grants[0]["id"], alice, conn), False)
    check("bob trennt seine Verbindung", oauth.revoke_grant(grants[0]["id"], bob, conn))
    check("Token danach ungültig", oauth.check_access_token(t2["access_token"], conn), None)
    check("leeres Token ungültig", oauth.check_access_token("", conn), None)


def main() -> None:
    conn, alice, bob = setup()
    writer = mcp.Caller(user_id=alice, can_write=True)
    reader = mcp.Caller(user_id=alice, can_write=False)
    other = mcp.Caller(user_id=bob, can_write=True)
    test_protocol(writer, reader)
    test_tools(conn, writer, reader, other)
    test_oauth(conn, alice, bob)
    print()
    if failures:
        print(f"{len(failures)} Fehler:")
        for f in failures:
            print("  -", f)
        sys.exit(1)
    print("Alles in Ordnung.")


if __name__ == "__main__":
    main()
