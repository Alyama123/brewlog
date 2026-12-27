"""Tee: Startwerte für Gongfu und die Aufgussliste einer Sitzung.

Eine Gongfu-Sitzung ist ein Brew. Die einzelnen Aufgüsse aus denselben
Blättern stehen als Liste in `brews.infusions` (JSON) - so bleiben Vorrat,
Statistik und Sync bei einer Zeile pro Sitzung.

Die Startwerte sind bewusst Ausgangspunkte, keine Regeln. Quellen und
Streubreiten: .claude/skills/brewlog-tea/references/parameters.md
"""

from __future__ import annotations

import json

# Gefäße, in denen man mehrere kurze Aufgüsse macht
GONGFU_VESSELS = ("GAIWAN", "TEAPOT", "KYUSU")

INFUSIONS_MAX = 30
NOTE_MAX = 200

# ratio = Gramm Blatt pro 100 ml Gefäßvolumen (Startwert und Bereich),
# temp = °C, rinse = wie oft spülen, firstS = erster Aufguss in Sekunden,
# stepS = so viel länger als der vorige, infusions = typische Zahl.
PRESETS: dict[str, dict] = {
    "GREEN": {"ratio": 3.5, "ratioRange": [3, 4], "temp": 80, "tempRange": [75, 85],
              "rinse": 0, "firstS": 15, "stepS": 5, "infusions": [3, 4],
              "tip": {"de": "Nicht kochend aufgießen, Deckel offen lassen. Holt im Gaiwan weniger heraus als Oolong.",
                      "en": "Don't use boiling water, keep the lid off. Gives less in a gaiwan than oolong."}},
    "WHITE": {"ratio": 4.5, "ratioRange": [4, 5], "temp": 90, "tempRange": [85, 95],
              "rinse": 0, "firstS": 20, "stepS": 10, "infusions": [5, 8],
              "tip": {"de": "Knospen (Silver Needle) eher 85–90 °C, Blätter (Bai Mu Dan) 90–95 °C. Gereifter Weißtee verträgt 100 °C und Spülen.",
                      "en": "Buds (Silver Needle) 85–90 °C, leaves (Bai Mu Dan) 90–95 °C. Aged white takes 100 °C and a rinse."}},
    "YELLOW": {"ratio": 3.5, "ratioRange": [3, 4], "temp": 82, "tempRange": [80, 85],
               "rinse": 0, "firstS": 20, "stepS": 10, "infusions": [3, 5],
               "tip": {"de": "Wie Grüntee behandeln, etwas wärmer.",
                       "en": "Treat it like green tea, a little warmer."}},
    "OOLONG": {"ratio": 6, "ratioRange": [5, 8], "temp": 95, "tempRange": [90, 100],
               "rinse": 1, "firstS": 20, "stepS": 5, "infusions": [6, 10],
               "tip": {"de": "Gerollt (Tie Guan Yin): 1. Aufguss länger, bis die Kugeln aufgehen. Geröstet (Da Hong Pao) und Dancong: kochend, sehr kurz, zügig ausgießen.",
                       "en": "Rolled (Tie Guan Yin): longer first steep until the balls open. Roasted (Da Hong Pao) and Dancong: boiling, very short, pour off quickly."}},
    "BLACK": {"ratio": 5, "ratioRange": [4, 6], "temp": 92, "tempRange": [90, 95],
              "rinse": 0, "firstS": 12, "stepS": 5, "infusions": [5, 8],
              "tip": {"de": "Chinesischer roter Tee (Dian Hong, Jin Jun Mei) mag es kurz – das schützt die Süße.",
                      "en": "Chinese red tea (Dian Hong, Jin Jun Mei) likes it short – that keeps it sweet."}},
    "PUERH": {"ratio": 6.5, "ratioRange": [5, 8], "temp": 95, "tempRange": [85, 100],
              "rinse": 1, "firstS": 10, "stepS": 5, "infusions": [8, 15],
              "tip": {"de": "Shou: kochend, ein- bis zweimal spülen. Junger Sheng: mit 85–90 °C anfangen, sonst wird er hart bitter.",
                      "en": "Shou: boiling, rinse once or twice. Young sheng: start at 85–90 °C or it turns harshly bitter."}},
    "HERBAL": {"ratio": 2, "ratioRange": [1, 3], "temp": 100, "tempRange": [95, 100],
               "rinse": 0, "firstS": 180, "stepS": 60, "infusions": [1, 2],
               "tip": {"de": "Kräuter und Früchte sind kein Gongfu-Tee – lieber länger in der Kanne.",
                       "en": "Herbal and fruit infusions aren't gongfu teas – steep them longer in a pot."}},
    # Tee ohne angegebene Sorte
    "TEA": {"ratio": 5, "ratioRange": [4, 6], "temp": 90, "tempRange": [85, 95],
            "rinse": 0, "firstS": 15, "stepS": 5, "infusions": [5, 8],
            "tip": {"de": "Trag die Teesorte ein, dann passen die Startwerte besser.",
                    "en": "Set the tea type for better starting values."}},
}


def preset_for(tea_type: str | None) -> dict:
    return PRESETS.get(tea_type or "", PRESETS["TEA"])


def next_target(infusions: list[dict], tea_type: str | None,
                previous: list[dict] | None = None) -> int:
    """Vorgeschlagene Zeit für den nächsten Aufguss.

    Hat die letzte Sitzung mit diesem Tee an dieser Stelle schon einen Wert,
    gilt der - so lernt man vom eigenen letzten Mal. Sonst: erster Aufguss
    nach Startwert, danach der vorige plus Zuschlag; ab dem vierten Aufguss
    ist der Zuschlag anderthalbmal so groß, weil die Blätter nachlassen.
    """
    n = len(infusions)
    if previous and n < len(previous):
        return int(previous[n]["s"])
    p = preset_for(tea_type)
    if n == 0:
        return p["firstS"]
    step = p["stepS"] if n < 3 else round(p["stepS"] * 1.5)
    return int(infusions[-1]["s"]) + step


def normalize_infusions(value) -> str:
    """Liste von Aufgüssen (oder JSON-Text davon) in die gespeicherte Form.

    Pro Aufguss: s (Sekunden, Pflicht), optional tempC, note, thumb (1/-1).
    Unbrauchbares fällt weg statt den ganzen Brew abzulehnen. Leer = "".
    """
    if value in (None, ""):
        return ""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return ""
    if not isinstance(value, list):
        return ""
    out = []
    for item in value[:INFUSIONS_MAX]:
        if not isinstance(item, dict):
            continue
        try:
            seconds = int(round(float(item.get("s"))))
        except (TypeError, ValueError):
            continue
        if not 1 <= seconds <= 3600:
            continue
        entry: dict = {"s": seconds}
        try:
            temp = float(item.get("tempC"))
            if 40 <= temp <= 100:
                entry["tempC"] = temp
        except (TypeError, ValueError):
            pass
        note = str(item.get("note") or "").strip()[:NOTE_MAX]
        if note:
            entry["note"] = note
        if item.get("thumb") in (1, -1, "1", "-1"):
            entry["thumb"] = int(item["thumb"])
        out.append(entry)
    return json.dumps(out, ensure_ascii=False, separators=(",", ":")) if out else ""


def parse_infusions(value) -> list[dict]:
    """Gespeicherte Aufgüsse als Liste; kaputte Werte ergeben eine leere."""
    if not value:
        return []
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return []
    return data if isinstance(data, list) else []


def normalize_rinses(value) -> int:
    try:
        return max(0, min(5, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def normalize_volume(value) -> float | None:
    """Gefäßvolumen in ml; außerhalb 10-2000 ml gilt es als nicht angegeben."""
    try:
        ml = float(value)
    except (TypeError, ValueError):
        return None
    return round(ml, 1) if 10 <= ml <= 2000 else None
