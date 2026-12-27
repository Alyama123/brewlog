"""SQLite-Zugriff für den BrewLog-Server.

Bewusst ohne ORM: Das Schema ist klein, fest und muss exakt zu dem passen, was
die Android-App synchronisiert. Direktes SQL macht diese Kopplung sichtbar.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Any, Iterator

from . import tea

DB_PATH = os.environ.get("BREWLOG_DB", "/data/brewlog.db")

_local = threading.local()


def now_millis() -> int:
    return int(time.time() * 1000)


def get_connection() -> sqlite3.Connection:
    """Eine Verbindung pro Thread; SQLite-Verbindungen sind nicht thread-sicher."""
    conn = getattr(_local, "conn", None)
    if conn is None:
        os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
        conn = sqlite3.connect(DB_PATH, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _local.conn = conn
    return conn


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    conn = get_connection()
    conn.execute("BEGIN")
    try:
        yield conn
    except Exception:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


# Spalten je Tabelle. `uuid` ist die fachliche Identität, die lokale `id` der App
# wird bewusst NICHT übernommen - sie gilt nur auf dem jeweiligen Gerät.
SCHEMA: dict[str, list[tuple[str, str]]] = {
    "devices": [
        ("uuid", "TEXT PRIMARY KEY"),
        ("ownerId", "INTEGER"),
        ("name", "TEXT NOT NULL"),
        ("kind", "TEXT NOT NULL DEFAULT 'COFFEE'"),
        ("category", "TEXT NOT NULL"),
        ("isCustom", "INTEGER NOT NULL DEFAULT 0"),
        ("defaultRatio", "REAL NOT NULL DEFAULT 16"),
        # Gear-Profil, alles freiwillig. Damit Regeln und eine angebundene KI
        # nur vorschlagen, was das Gerät auch kann - etwa keinen Shot mit
        # 85 Grad an einer Maschine mit drei festen Stufen.
        ("model", "TEXT NOT NULL DEFAULT ''"),
        # Einstellbare Wassertemperaturen in Grad, kommagetrennt aufsteigend
        # ("92,94,96"). Leer = stufenlos oder nicht angegeben.
        ("tempOptions", "TEXT NOT NULL DEFAULT ''"),
        # Druck oder Fluss während des Bezugs steuerbar (Paddle, Hebel)
        ("pressureProfiling", "INTEGER NOT NULL DEFAULT 0"),
        # Freitext: Körbe, Eigenheiten, Umbauten, Skala der Mühle
        ("details", "TEXT NOT NULL DEFAULT ''"),
        # Teegefäß: Volumen in ml bis zur Deckelauflage. Daraus rechnet die
        # App die Blattmenge. Leer = nicht gemessen.
        ("volumeMl", "REAL"),
        ("createdAtEpochMillis", "INTEGER NOT NULL"),
        ("updatedAtEpochMillis", "INTEGER NOT NULL"),
        ("isDeleted", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "beans": [
        ("uuid", "TEXT PRIMARY KEY"),
        ("ownerId", "INTEGER"),
        ("name", "TEXT NOT NULL"),
        # Kaffee oder Tee. NOT NULL mit Vorgabe, damit ALTER TABLE den
        # Bestand beim Aufstieg gleich richtig füllt.
        ("kind", "TEXT NOT NULL DEFAULT 'COFFEE'"),
        # Nur für Tee: GREEN, WHITE, YELLOW, OOLONG, BLACK, PUERH, HERBAL.
        # roastLevel und process bleiben dem Kaffee vorbehalten,
        # roastDateEpochDay dient bei Tee als Erntedatum.
        ("teaType", "TEXT"),
        ("roaster", "TEXT NOT NULL DEFAULT ''"),
        ("origin", "TEXT NOT NULL DEFAULT ''"),
        ("variety", "TEXT NOT NULL DEFAULT ''"),
        ("process", "TEXT NOT NULL DEFAULT 'WASHED'"),
        ("roastLevel", "TEXT NOT NULL DEFAULT 'MEDIUM'"),
        ("roastDateEpochDay", "INTEGER"),
        ("purchaseDateEpochDay", "INTEGER NOT NULL DEFAULT 0"),
        ("weightGrams", "REAL NOT NULL DEFAULT 250"),
        ("remainingGrams", "REAL NOT NULL DEFAULT 250"),
        ("price", "REAL"),
        ("notes", "TEXT NOT NULL DEFAULT ''"),
        ("photoUri", "TEXT"),
        ("isArchived", "INTEGER NOT NULL DEFAULT 0"),
        ("createdAtEpochMillis", "INTEGER NOT NULL"),
        ("updatedAtEpochMillis", "INTEGER NOT NULL"),
        ("isDeleted", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "recipes": [
        ("uuid", "TEXT PRIMARY KEY"),
        ("ownerId", "INTEGER"),
        ("name", "TEXT NOT NULL"),
        ("deviceUuid", "TEXT"),
        ("doseGrams", "REAL NOT NULL DEFAULT 15"),
        ("targetYieldGrams", "REAL NOT NULL DEFAULT 250"),
        ("waterTempCelsius", "REAL NOT NULL DEFAULT 94"),
        ("grindSetting", "TEXT NOT NULL DEFAULT ''"),
        # Vorgabe für den Brew, wie Temperatur und Mahlgrad. Leer = keine.
        ("pressureBar", "REAL"),
        # Rezepte wie Latte oder Cappuccino. Der Brew übernimmt das als
        # Vorbelegung und trägt es selbst, damit es auch ohne Rezept geht.
        ("isMilkDrink", "INTEGER NOT NULL DEFAULT 0"),
        # Welches Getränk das Rezept ergibt, Schlüssel aus DRINKS. Leer = pur.
        ("drink", "TEXT NOT NULL DEFAULT ''"),
        ("notes", "TEXT NOT NULL DEFAULT ''"),
        ("isFavorite", "INTEGER NOT NULL DEFAULT 0"),
        # Katalog: leer = in Gebrauch, IDEA = noch nicht probiert (sobald ein
        # Brew darauf verweist, gilt sie als probiert), DISCARDED = verworfen.
        ("status", "TEXT NOT NULL DEFAULT ''"),
        # Woher das Rezept stammt: Link oder Text ("YouTube, Lance Hedrick")
        ("source", "TEXT NOT NULL DEFAULT ''"),
        # Wozu es passt: Kommalisten aus Aufbereitung und Röstgrad. Leer = egal.
        ("fitsProcess", "TEXT NOT NULL DEFAULT ''"),
        ("fitsRoast", "TEXT NOT NULL DEFAULT ''"),
        # Braucht Druckprofil (Lever, Flow-Control) - sonst nicht machbar
        ("needsProfiling", "INTEGER NOT NULL DEFAULT 0"),
        # Wer die Idee eingeworfen hat, z. B. der Name eines KI-Tokens
        ("suggestedBy", "TEXT NOT NULL DEFAULT ''"),
        ("createdAtEpochMillis", "INTEGER NOT NULL"),
        ("updatedAtEpochMillis", "INTEGER NOT NULL"),
        ("isDeleted", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "recipe_steps": [
        ("uuid", "TEXT PRIMARY KEY"),
        ("ownerId", "INTEGER"),
        ("recipeUuid", "TEXT NOT NULL"),
        ("`order`", "INTEGER NOT NULL DEFAULT 0"),
        ("timeOffsetSeconds", "INTEGER NOT NULL DEFAULT 0"),
        ("instruction", "TEXT NOT NULL DEFAULT ''"),
        ("waterAmountGrams", "REAL"),
        ("updatedAtEpochMillis", "INTEGER NOT NULL"),
        ("isDeleted", "INTEGER NOT NULL DEFAULT 0"),
    ],
    "brews": [
        ("uuid", "TEXT PRIMARY KEY"),
        ("ownerId", "INTEGER"),
        ("dateEpochMillis", "INTEGER NOT NULL"),
        ("beanUuid", "TEXT"),
        ("deviceUuid", "TEXT"),
        ("recipeUuid", "TEXT"),
        ("doseGrams", "REAL NOT NULL DEFAULT 15"),
        ("yieldGrams", "REAL NOT NULL DEFAULT 250"),
        ("brewTimeSeconds", "INTEGER NOT NULL DEFAULT 0"),
        ("waterTempCelsius", "REAL NOT NULL DEFAULT 94"),
        ("grindSetting", "TEXT NOT NULL DEFAULT ''"),
        ("tds", "REAL"),
        # Abgelesener Druck in bar, frei vom Manometer. Leer = nicht notiert.
        ("pressureBar", "REAL"),
        # Ab wann die Zeit läuft: PUMP oder FIRST_DROP. Leer heißt "wie in
        # den Einstellungen" - so wurden alle Brews vor diesem Feld gemessen.
        ("timedFrom", "TEXT"),
        ("withMilk", "INTEGER NOT NULL DEFAULT 0"),
        # Was im Glas gelandet ist (DRINKS), und wie viel Milch dazukam.
        # withMilk bleibt als grobe Ja/Nein-Angabe für Statistik und ältere
        # Brews; ein Milchgetränk setzt es mit. Leer = pur bzw. nicht notiert.
        ("drink", "TEXT NOT NULL DEFAULT ''"),
        ("milkGrams", "REAL"),
        ("rating", "INTEGER NOT NULL DEFAULT 3"),
        ("sourness", "INTEGER NOT NULL DEFAULT 0"),
        ("bitterness", "INTEGER NOT NULL DEFAULT 0"),
        # Leer heißt "nicht beurteilt". Früher stand hier NOT NULL DEFAULT 0,
        # und weil das Formular "genau richtig" vorauswählte, sah eine
        # übersprungene Frage in der Datenbank aus wie eine geprüfte.
        ("strength", "INTEGER"),
        # Beschreibung nach dem Vorbild des SCA Coffee Value Assessment:
        # wie stark etwas da ist, getrennt davon, ob es gefällt. Säure ist
        # hier ausdrücklich KEIN Fehler wie bei "sourness" - bei hellem Kaffee
        # ist sie der Kern des Geschmacks. Je 1 bis 5, leer = nicht beurteilt.
        ("acidity", "INTEGER"),
        ("sweetness", "INTEGER"),
        # Ankreuzliste aus dem Aromarad, als kommagetrennte feste Schlüssel
        ("flavorNotes", "TEXT NOT NULL DEFAULT ''"),
        ("notes", "TEXT NOT NULL DEFAULT ''"),
        ("isDialIn", "INTEGER NOT NULL DEFAULT 0"),
        ("dialInRound", "INTEGER NOT NULL DEFAULT 0"),
        # Am jüngsten Brew einer Sitzung gesetzt, wenn sie abgeschlossen ist.
        # Gibt es nur im Web; Sync und Bearbeiten lassen den Wert stehen.
        ("dialInDone", "INTEGER NOT NULL DEFAULT 0"),
        # Tipp der angebundenen KI für die nächste Runde, am jüngsten Brew
        # der Sitzung. Nur über den Connector und nur mit eingeschaltetem
        # Dial-In-Assistenten. Leer = keiner.
        ("assistantAdvice", "TEXT NOT NULL DEFAULT ''"),
        # Gongfu: die Aufgüsse aus denselben Blättern als JSON-Liste
        # [{"s": 10, "tempC": 95, "note": "...", "thumb": 1}]. Leer = einer.
        # brewTimeSeconds ist dann der erste Aufguss.
        ("infusions", "TEXT NOT NULL DEFAULT ''"),
        # Wie oft die Blätter vor dem ersten Aufguss gespült wurden
        ("rinses", "INTEGER NOT NULL DEFAULT 0"),
        ("updatedAtEpochMillis", "INTEGER NOT NULL"),
        ("isDeleted", "INTEGER NOT NULL DEFAULT 0"),
    ],
}

# Reihenfolge beim Anwenden - Verweise zeigen immer auf früher genannte Tabellen
TABLE_ORDER = ["devices", "beans", "recipes", "recipe_steps", "brews"]

# ownerId ist bewusst nachträglich hinzugekommen und darf deshalb NULL sein.
# Bestehende Zeilen aus der Zeit vor den Benutzerkonten werden beim Anlegen des
# ersten Kontos zugeordnet - siehe claim_orphaned_rows().


def columns(table: str) -> list[str]:
    """Spaltennamen ohne SQL-Quoting."""
    return [c.strip("`") for c, _ in SCHEMA[table]]


def _table_sql(table: str, name: str | None = None) -> str:
    cols_sql = ", ".join(f"{col} {decl}" for col, decl in SCHEMA[table])
    return f"CREATE TABLE IF NOT EXISTS {name or table} ({cols_sql})"


def init_db() -> None:
    conn = get_connection()
    for table in SCHEMA:
        conn.execute(_table_sql(table))

    # Reihenfolge: erst Spalten nachrüsten, dann Tabellen umbauen, zuletzt
    # indizieren. Ein Index vor dem Nachrüsten scheitert an der fehlenden
    # Spalte; ein Index vor dem Umbau ginge mit der alten Tabelle verloren.
    _add_missing_columns(conn)
    _relax_not_null(conn)

    for table in SCHEMA:
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{table}_updated "
            f"ON {table} (updatedAtEpochMillis)"
        )
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS idx_{table}_owner ON {table} (ownerId)"
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_steps_recipe ON recipe_steps (recipeUuid)"
    )
    normalize_existing_grinds(conn)


def _relax_not_null(conn: sqlite3.Connection) -> list[str]:
    """Baut Tabellen um, in denen eine Spalte ihr NOT NULL verloren hat.

    SQLite kann die Nullbarkeit einer bestehenden Spalte nicht ändern; der
    dokumentierte Weg ist eine neue Tabelle, Daten hinüber, alte weg,
    umbenennen. Ausgelöst wird das nur, wenn die laufende Tabelle strenger
    ist als das Schema - beim zweiten Start passiert also nichts mehr.

    Nur in diese Richtung: eine Spalte nachträglich zu verschärfen würde an
    vorhandenen leeren Werten scheitern.
    """
    rebuilt = []
    for table, cols in SCHEMA.items():
        live = {r[1]: bool(r[3]) for r in conn.execute(f"PRAGMA table_info({table})")}
        wanted = {name.strip("`"): "NOT NULL" in decl.upper() for name, decl in cols}
        looser = [c for c, strict in live.items() if strict and not wanted.get(c, True)]
        if not looser:
            continue

        shared = [c for c in wanted if c in live]
        quoted = ", ".join(f"`{c}`" for c in shared)
        conn.execute("BEGIN")
        try:
            conn.execute(_table_sql(table, f"{table}__neu"))
            conn.execute(f"INSERT INTO {table}__neu ({quoted}) SELECT {quoted} FROM {table}")
            conn.execute(f"DROP TABLE {table}")
            conn.execute(f"ALTER TABLE {table}__neu RENAME TO {table}")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        conn.execute("COMMIT")
        rebuilt.append(table)
    return rebuilt


def normalize_existing_grinds(conn: sqlite3.Connection) -> int:
    """Zieht Mahlgrade nach, die vor der Vereinheitlichung gespeichert wurden.

    Läuft bei jedem Start und ändert beim zweiten Mal nichts mehr. Der
    Zeitstempel wird mitgezogen, damit synchronisierende Geräte die neue
    Schreibweise auch abholen.
    """
    changed = 0
    for table in ("brews", "recipes"):
        rows = conn.execute(f"SELECT uuid, grindSetting FROM {table}").fetchall()
        for row in rows:
            fixed = normalize_grind(row["grindSetting"])
            if fixed != row["grindSetting"]:
                conn.execute(
                    f"UPDATE {table} SET grindSetting = ?, updatedAtEpochMillis = ? "
                    f"WHERE uuid = ?",
                    (fixed, now_millis(), row["uuid"]),
                )
                changed += 1
    return changed


def _add_missing_columns(conn: sqlite3.Connection) -> None:
    """Ergänzt Spalten, die es in älteren Beständen noch nicht gab.

    CREATE TABLE IF NOT EXISTS lässt eine bestehende Tabelle unangetastet -
    ohne das hier fehlte ownerId nach einem Update stillschweigend.
    """
    for table, columns_def in SCHEMA.items():
        present = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns_def:
            plain = name.strip("`")
            if plain not in present:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def claim_orphaned_rows(conn: sqlite3.Connection, user_id: int) -> int:
    """Ordnet herrenlose Zeilen einem Benutzer zu.

    Beim Umstieg auf Benutzerkonten hat der vorhandene Bestand noch keinen
    Eigentümer. Er gehört demjenigen, der als Erstes ein Konto anlegt - das ist
    der Betreiber selbst.
    """
    claimed = 0
    for table in SCHEMA:
        cur = conn.execute(
            f"UPDATE {table} SET ownerId = ? WHERE ownerId IS NULL", (user_id,)
        )
        claimed += cur.rowcount
    return claimed


# Aus dem inneren Ring des SCA-Aromarads. Die Fruchtgruppen sind aufgelöst,
# weil sie bei hellem Kaffee den Unterschied machen; der Rest steht gröber.
# Die Reihenfolge ist auch die Anzeigereihenfolge.
FLAVOR_NOTES = (
    "BERRY", "CITRUS", "STONE_FRUIT", "TROPICAL", "DRIED_FRUIT",
    "FLORAL", "CARAMEL", "CHOCOLATE", "NUTTY", "SPICE", "FERMENTED",
)


def normalize_flavor_notes(value: Any) -> str:
    """Nur bekannte Schlüssel, ohne Doppelte, in fester Reihenfolge.

    Die Reihenfolge ist fest, damit zwei Brews mit denselben Aromen auch
    denselben Text tragen - sonst wäre "BERRY,CITRUS" etwas anderes als
    "CITRUS,BERRY". Unbekanntes fällt weg, egal von welchem Client.
    """
    raw = value if isinstance(value, (list, tuple)) else str(value or "").split(",")
    chosen = {str(v).strip().upper() for v in raw}
    return ",".join(k for k in FLAVOR_NOTES if k in chosen)


def _rating_or_none(value: Any, low: int, high: int) -> int | None:
    """Ganzzahl im Bereich - oder None für "nicht beurteilt"."""
    if value is None or value == "":
        return None
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        return None


TIMED_FROM = ("PUMP", "FIRST_DROP")
PRESSURE_MAX = 20.0


def normalize_timed_from(value: Any) -> str | None:
    """PUMP, FIRST_DROP - oder None für "wie in den Einstellungen"."""
    text = str(value or "").strip().upper()
    return text if text in TIMED_FROM else None


def normalize_pressure(value: Any) -> float | None:
    """Druck in bar, auf eine Nachkommastelle; leer oder unsinnig wird None.

    Null bar gibt es an keinem Manometer während eines Shots - eine 0 ist
    ein leer gelassenes Zahlenfeld und kein Messwert.
    """
    if value is None or value == "":
        return None
    try:
        bar = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    if not 0 < bar <= PRESSURE_MAX:
        return None
    return round(bar, 1)


def normalize_grind(value: Any) -> str:
    """Bringt eine Mahlgrad-Angabe in eine einheitliche Schreibweise.

    Der Mahlgrad ist Freitext, weil Mühlen keine gemeinsame Skala haben. Das
    ließ aber dieselbe Einstellung in zwei Gestalten in die Datenbank:
    "8,5" vom Handy mit deutscher Zahlentastatur, "8.5" vom Rechner. Für
    jeden Vergleich über mehrere Brews hinweg sind das verschiedene Werte.

    Ein Komma zwischen zwei Ziffern wird zum Punkt, Leerraum wird gestutzt.
    Alles andere bleibt, wie es ist: "Fein", "Max" oder "12+" tragen eine
    Bedeutung, die sich nicht in eine Zahl übersetzen lässt.
    """
    text = str(value or "").strip()
    text = re.sub(r"(?<=\d),(?=\d)", ".", text)
    return re.sub(r"\s+", " ", text)


# Getränke, die aus einem Brew werden. Die ohne Milch stehen getrennt, damit
# withMilk/isMilkDrink aus dem Getränk folgen kann. MILK heißt "mit Milch,
# ohne genauere Angabe" - so sehen alle Brews aus der Zeit vor diesem Feld aus.
MILK_DRINKS = ("CORTADO", "PICCOLO", "FLAT_WHITE", "CAPPUCCINO", "LATTE",
               "ICED_LATTE", "MILK")
DRINKS = MILK_DRINKS + ("AMERICANO", "ESPRESSO_TONIC")
MILK_MAX_GRAMS = 1000


def normalize_drink(value: Any) -> str:
    key = str(value or "").strip().upper().replace(" ", "_").replace("-", "_")
    return key if key in DRINKS else ""


def _normalize_milk_grams(value: Any) -> float | None:
    try:
        grams = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return round(grams, 1) if 0 < grams <= MILK_MAX_GRAMS else None


RECIPE_STATUSES = ("IDEA", "DISCARDED")
PROCESSES = ("WASHED", "NATURAL", "HONEY", "ANAEROBIC", "OTHER")
ROAST_LEVELS = ("LIGHT", "MEDIUM_LIGHT", "MEDIUM", "MEDIUM_DARK", "DARK")


def _key_list(value, allowed) -> str:
    """Liste oder Kommatext zu sortierter Kommaliste bekannter Schlüssel."""
    if isinstance(value, (list, tuple)):
        parts = value
    else:
        parts = str(value or "").replace(";", ",").split(",")
    keys = {str(p).strip().upper().replace(" ", "_").replace("-", "_") for p in parts}
    return ",".join(k for k in allowed if k in keys)


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    """Vereinheitlicht Felder, die von mehreren Clients kommen."""
    row = dict(row)
    if "grindSetting" in row:
        row["grindSetting"] = normalize_grind(row["grindSetting"])
    if "flavorNotes" in row:
        row["flavorNotes"] = normalize_flavor_notes(row["flavorNotes"])
    for key in ("acidity", "sweetness"):
        if key in row:
            row[key] = _rating_or_none(row[key], 1, 5)
    if "strength" in row:
        row["strength"] = _rating_or_none(row["strength"], -1, 1)
    if "pressureBar" in row:
        row["pressureBar"] = normalize_pressure(row["pressureBar"])
    if "timedFrom" in row:
        row["timedFrom"] = normalize_timed_from(row["timedFrom"])
    if "status" in row:  # nur Rezepte haben einen Status
        status = str(row["status"] or "").strip().upper()
        row["status"] = status if status in RECIPE_STATUSES else ""
    if "fitsProcess" in row:
        row["fitsProcess"] = _key_list(row["fitsProcess"], PROCESSES)
    if "fitsRoast" in row:
        row["fitsRoast"] = _key_list(row["fitsRoast"], ROAST_LEVELS)
    for key in ("source", "suggestedBy"):
        if key in row:
            row[key] = str(row[key] or "").strip()[:500]
    for key in ("withMilk", "isMilkDrink", "dialInDone", "needsProfiling"):
        if key in row:
            row[key] = 1 if row[key] in (1, True, "1", "true") else 0
    if "milkGrams" in row:
        row["milkGrams"] = _normalize_milk_grams(row["milkGrams"])
    if "infusions" in row:
        row["infusions"] = tea.normalize_infusions(row["infusions"])
    if "rinses" in row:
        row["rinses"] = tea.normalize_rinses(row["rinses"])
    if "volumeMl" in row:
        row["volumeMl"] = tea.normalize_volume(row["volumeMl"])
    if "drink" in row:
        row["drink"] = normalize_drink(row["drink"])
        # Ein Milchgetränk ist immer "mit Milch". Umgekehrt nicht: ein
        # Brew mit withMilk und leerem Getränk ist ein älterer Eintrag.
        if row["drink"] in MILK_DRINKS:
            row["isMilkDrink" if "targetYieldGrams" in row else "withMilk"] = 1
    return row


class OwnershipError(RuntimeError):
    """Ein Datensatz mit dieser uuid gehört einem anderen Benutzer."""


def upsert(conn: sqlite3.Connection, table: str, row: dict[str, Any]) -> None:
    """Schreibt einen Datensatz; vorhandene werden ersetzt (Identität über uuid).

    Der Mahlgrad wird hier vereinheitlicht und nicht an den Aufrufern: er
    kommt über die Weboberfläche, den App-Sync und den Backup-Import herein,
    und alle drei landen hier. An einer Stelle kann keiner davon vergessen
    werden.
    """
    row = _normalize_row(row)
    # INSERT OR REPLACE fragt nicht, wem die vorhandene Zeile gehört. Ohne
    # diese Prüfung konnte ein Konto beim Anlegen oder Importieren die uuid
    # eines fremden Eintrags mitschicken und ihn damit überschreiben. Hier
    # zentral, weil alle Schreibwege (Web, App-Sync, Backup, MCP) hier landen.
    # Zeilen ohne Eigentümer stammen aus der Zeit vor den Konten und werden
    # beim ersten Anmelden übernommen - die bleiben erlaubt.
    if row.get("ownerId") is not None and row.get("uuid"):
        existing = conn.execute(f"SELECT ownerId FROM {table} WHERE uuid = ?",
                                (row["uuid"],)).fetchone()
        if existing is not None and existing[0] is not None and existing[0] != row["ownerId"]:
            raise OwnershipError(f"{table}/{row['uuid']}")
    cols = [c for c in columns(table) if c in row]
    quoted = ", ".join(f"`{c}`" for c in cols)
    marks = ", ".join("?" for _ in cols)
    conn.execute(
        f"INSERT OR REPLACE INTO {table} ({quoted}) VALUES ({marks})",
        [row[c] for c in cols],
    )


def changed_since(conn: sqlite3.Connection, table: str, since: int,
                  owner_id: int) -> list[dict]:
    rows = conn.execute(
        f"SELECT * FROM {table} WHERE updatedAtEpochMillis > ? AND ownerId = ? "
        f"ORDER BY updatedAtEpochMillis ASC",
        (since, owner_id),
    ).fetchall()
    return [dict(r) for r in rows]


def get_row_state(conn: sqlite3.Connection, table: str,
                  uuid: str) -> tuple[int, int | None] | None:
    """Zeitstempel und Eigentümer eines Datensatzes, oder None.

    Der Eigentümer wird mitgeliefert, damit der Aufrufer prüfen kann, ob er
    diesen Datensatz überhaupt anfassen darf - eine UUID allein ist kein
    Besitznachweis.
    """
    row = conn.execute(
        f"SELECT updatedAtEpochMillis, ownerId FROM {table} WHERE uuid = ?", (uuid,)
    ).fetchone()
    if row is None:
        return None
    return row["updatedAtEpochMillis"], row["ownerId"]
