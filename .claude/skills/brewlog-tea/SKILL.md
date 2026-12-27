---
name: brewlog-tea
description: Tee- und Gongfu-Cha-Wissen für BrewLog. Nutzen beim Bauen oder Planen von Tee-Funktionen (Aufguss-Sitzungen, Gongfu-Timer, Startwerte je Teesorte, Tee-Dial-In, Verkostung, Lerninhalte), beim Schreiben von Tee-Texten für die App und beim Beantworten von Fragen zu Tee, Gaiwan, Yixing-Kanne oder Gongfu-Zubereitung. Auch nutzen, wenn jemand mit einem neuen Gongfu-Set lernen will.
---

# BrewLog: Tee und Gongfu Cha

Die Tee-Sektion von BrewLog ist vor allem für einen Tee-Liebhaber gedacht, der
gerade mit einem Gongfu-Set anfängt. Ziel: **schneller lernen** – die App soll
Startwerte geben, jeden Aufguss festhalten und sagen, was man beim nächsten Mal
ändert. Wer die App bedient, soll nichts auswendig wissen müssen.

## Was es heute schon gibt (Stand Dezember 2026)

- Zutaten und Geräte haben `kind` (`COFFEE` | `TEA`). Teesorten in `teaType`:
  `GREEN, WHITE, YELLOW, OOLONG, BLACK, PUERH, HERBAL` (`brewlog/mcp.py`
  `TEA_TYPES`, Texte `tea.*` in `web/i18n.js`).
- Tee-Geräte: Kategorien `GAIWAN`, `TEAPOT`, `KYUSU`.
- Frischekurven je Teesorte in `brewlog/home.py` (`FRESHNESS`); Pu-Erh altert
  absichtlich (`aging`).
- **Gongfu-Sitzungen (seit 1.7.0)**: Mit Gefäß `GAIWAN/TEAPOT/KYUSU` oder
  Tee-Gerät ist ein Brew die ganze Sitzung. `brews.infusions` (JSON-Liste
  `{s, tempC?, note?, thumb?}`), `brews.rinses`, `devices.volumeMl`;
  `doseGrams` = Blatt, `yieldGrams` = Wasser pro Aufguss, `brewTimeSeconds` =
  erster Aufguss. Startwerte und Zielzeit-Logik in `brewlog/tea.py`
  (`PRESETS`, `next_target`), im Web gespiegelt in `gongfuNextTarget`;
  Endpoint `/api/tea/presets`. Tests: `tests/test_tea.py`.
- Dial-In ist für Tee bewusst gesperrt (`home.open_dialin`,
  `main.py` Dial-In-Liste), weil die Regeln Mahlgrad und Ratio drehen.

## Die drei Stellschrauben

Gongfu hat genau drei Hebel: **Blattmenge**, **Wassertemperatur**,
**Ziehzeit**. Dazu kommen Gefäß und Wasser als Rahmen. Merksatz: viel Blatt,
kleines Gefäß, kurze Aufgüsse, viele Runden. Mehr Blatt verlangt kürzere Zeiten
– die drei Hebel hängen zusammen.

Beim Verstellen **immer nur einen Hebel auf einmal** ändern, sonst lernt man
nichts. Reihenfolge bei Problemen: zuerst die Zeit, dann die Temperatur, zuletzt
die Blattmenge (Details in `references/parameters.md`).

## Startwerte (Kurzfassung)

Pro 100 ml Gefäßvolumen, Gaiwan oder kleine Kanne. Ausführliche Tabelle mit
Quellen und Streubreiten: `references/parameters.md`.

| Teesorte | g/100 ml | °C | Spülen | 1. Aufguss | danach je | Aufgüsse |
|---|---|---|---|---|---|---|
| Grüntee | 3–4 | 75–85 | nein | 15–20 s | +5–10 s | 3–4 |
| Weißer Tee (jung) | 4–5 | 85–90 | nein | 20–30 s | +10 s | 5–8 |
| Weißer Tee (gereift) | 5–6 | 95–100 | ja | 10–15 s | +5–10 s | 8–12 |
| Oolong gerollt (Tieguanyin, Taiwan) | 5–7 | 90–95 | kurz | 20–30 s | +5–10 s | 6–10 |
| Oolong geröstet (Da Hong Pao, Rou Gui) | 6–8 | 95–100 | ja | 5–10 s | +3–5 s | 6–10 |
| Dancong | 5–7 | 95–100 | kurz | 5–10 s | +3–5 s | 6–8 |
| Roter Tee (Schwarztee) | 4–6 | 90–95 | optional | 10–15 s | +5–10 s | 5–8 |
| Sheng Pu-Erh (jung) | 5–7 | 85–95 | ja | 5–10 s | +3–5 s | 8–15 |
| Shou Pu-Erh | 6–8 | 95–100 | 1–2× | 5–10 s | +5 s | 8–15 |
| Hei Cha (Liu Bao, Fu Zhuan) | 5–7 | 100 | ja | 10 s | +5–10 s | 8–12 |

Das sind Ausgangspunkte, keine Regeln. Die Quellen streuen deutlich (siehe
Referenz). Ab etwa dem dritten Aufguss die Zuschläge vergrößern, wenn der Tee
nachlässt.

## Wann welche Referenz lesen

- `references/gongfu.md` – Herkunft, Ausrüstung, Ablauf einer Sitzung Schritt
  für Schritt, Gaiwan-Handhabung, Etikette, Pflege der Yixing-Kanne.
- `references/parameters.md` – Startwerte im Detail, Fehlerdiagnose
  (bitter, adstringierend, dünn, flach, „gekocht“), Wasser, Gefäßvolumen.
- `references/tasting.md` – Verkostung: Duftstufen, Geschmack vs. Mundgefühl,
  Adstringenz vs. Bitterkeit, Hui Gan, Sheng Jin, Cha Qi, Wortschatz.
- `references/teas.md` – die sechs Teekategorien, typische Vertreter,
  Lagerung und Haltbarkeit.
- `references/learning-path.md` – Lernpfad für die ersten Wochen mit einem
  neuen Gongfu-Set, Tee-Auswahl zum Einstieg.
- `references/app-design.md` – wie das in BrewLog umgesetzt werden soll:
  Aufguss-Sitzungen, Timer mit Steigerung, Startwerte, Tee-Dial-In,
  Datenmodell, Reihenfolge. **Vor jedem Tee-Feature lesen.**

## Leitlinien für Texte in der App

- Deutsch und Englisch pflegen (`web/i18n.js`), kurze Sätze, Du-Form.
- Chinesische Begriffe einmal erklären, dann benutzen: „Gong Dao Bei
  (Ausgießkännchen)“. Pinyin ohne Tonzeichen reicht.
- Keine Gesundheitsversprechen. Keine Esoterik als Tatsache – Cha Qi ist ein
  Erlebnisbegriff, keine Wirkung.
- Zahlen immer als Startwert formulieren („fang mit … an“), nie als Gesetz.
- „Zeremonie“ sparsam verwenden: Gongfu Cha ist eine Zubereitungsart, kein
  festes Ritual.
