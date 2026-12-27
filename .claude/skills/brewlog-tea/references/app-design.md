# Tee in BrewLog: Umsetzungsplan

Zielperson: ein Tee-Liebhaber mit neuem Gongfu-Set, der schneller lernen will.
Die App soll ihm drei Dinge abnehmen: **Startwerte wissen**, **Aufgüsse
mitzählen und festhalten**, **sagen, was als Nächstes zu ändern ist**.

Stand heute siehe `SKILL.md`. Dieser Plan ist ein Vorschlag; Umfang und
Reihenfolge entscheidet der Nutzer.

## Leitentscheidungen

1. **Eine Sitzung = ein Brew.** Ein Gongfu-Durchgang mit 8 Aufgüssen ist ein
   Eintrag, nicht acht. Sonst laufen Statistik, Vorrat (die Blätter werden nur
   einmal verbraucht), Startseite und „letzte Brews“ falsch.
   `isDialIn`/`dialInRound` ist dafür *nicht* das richtige Werkzeug – das zählt
   Versuche über mehrere Tage, nicht Aufgüsse aus denselben Blättern.
2. **Aufgüsse als Liste am Brew.** Neue Spalte `infusions` (TEXT, JSON-Liste)
   statt eigener Tabelle: Sync, Backup, Eigentümer-Prüfung und Export bleiben
   eine Zeile. Abfragen über einzelne Aufgüsse sind selten.
   Eintrag: `{"s": 10, "tempC": 95, "note": "blumig", "rating": 4}` – nur `s`
   Pflicht. Normalisierung in `db._normalize_row` (Liste, max. 30 Einträge,
   Sekunden 1–600, Temperatur 40–100, Notiz ≤ 200 Zeichen).
3. **Bestehende Felder weiterverwenden.** `doseGrams` = Blattmenge,
   `yieldGrams` = Gefäßvolumen bzw. Wasser pro Aufguss, `waterTempCelsius` =
   Starttemperatur, `brewTimeSeconds` = Summe oder erster Aufguss (festlegen:
   **erster Aufguss**, damit Kaffee-Logik nicht verrutscht). Neu nur:
   `infusions`, `rinses` (INTEGER, 0–3).
4. **Gefäß kennt sein Volumen.** Gear-Profil bekommt für Tee-Geräte
   `volumeMl` und `material` (PORCELAIN, CLAY, GLASS). Mit Volumen rechnet die
   App die Blattmenge aus der Ratio. Yixing: Feld „gewidmet für Teesorte“ über
   `details` reicht erst mal.
5. **Teesorten erweitern, ohne Bestand zu brechen.** `PUERH` bleibt gültig
   (allgemein); neu `PUERH_SHENG`, `PUERH_SHOU`, `DARK` (Hei Cha), optional
   `OOLONG_ROASTED`. Frischekurven: Sheng/Shou/Dark = `aging`.
   In `mcp.py TEA_TYPES`, `i18n tea.*`, `home.FRESHNESS`, Backup, Tests.
   Alternative ohne neue Sorten: Feld `style` (gerollt/geröstet) – schlechter
   lesbar, nicht empfohlen.

## Bausteine in empfohlener Reihenfolge

### 1. Gongfu-Sitzung im Brew-Formular (größter Lerneffekt) – erledigt in 1.7.0

- Wenn Gerät oder Zutat Tee ist und das Gerät GAIWAN/TEAPOT/KYUSU: Formular
  zeigt Blattmenge, Gefäßvolumen, Temperatur, „gespült ×“ und eine
  **Aufgussliste** statt einer einzelnen Zeit.
- **Gongfu-Timer**: großer Knopf „Aufguss starten“; zählt hoch, Ton/Vibration
  bei der Zielzeit; nach „Ausgießen“ wird der Aufguss mit tatsächlicher Zeit in
  die Liste geschrieben und die **nächste Zielzeit vorgeschlagen**
  (vorige + Zuschlag der Sorte; ab Aufguss 4 Zuschlag × 1,5).
- Pro Aufguss optional ein Wort/Chip und Daumen hoch/runter – schneller als
  Sterne während einer Sitzung. Die Gesamtbewertung bleibt am Brew.
- Wiederverwendung: der bestehende Brew-Timer (`timerStop`, `timer.running`)
  und die Rezept-Schritte (`recipe_steps` mit `timeOffsetSeconds`) zeigen,
  wie Zeitachsen schon gebaut sind.

### 2. Startwerte je Teesorte

- Tabelle aus `parameters.md` als Code-Konstante (Python *und* JS aus einer
  Quelle: am besten Endpoint `/api/tea/presets`, damit MCP dieselben Werte
  liefert). Felder: `ratioMin/Max` (g pro 100 ml), `tempMin/Max`, `tempStart`,
  `rinse`, `firstS`, `stepS`, `infusionsMin/Max`, `notes` (de/en).
- Formular füllt beim ersten Brew mit einem Tee die Startwerte vor:
  Blattmenge = Ratio × Gefäßvolumen. Danach wie beim Kaffee: Werte vom
  letzten Brew dieses Tees (`repeatValues`) gehen vor.
- Hinweis-Zeile im Formular: „Startwert für Oolong geröstet: 95–100 °C, kurz
  spülen, 5–10 s, +3–5 s“.

### 3. Tee-Dial-In (Regelsatz)

- Eigene Regeln statt Kaffee-Regeln (`brewlog/dialin.py` hat bisher nur
  Siebträger/Handfilter). Eingaben: Eindruck **bitter / adstringierend /
  dünn / flach / passt**, optional pro Aufguss.
- Regeln aus der Diagnosetabelle in `parameters.md`: genau **ein** Hebel pro
  Vorschlag, Reihenfolge Zeit → Temperatur → Blatt; Grenzen aus den
  Startwerten der Sorte (nie über `tempMax`).
- Besonderheit: „bricht früh ein“ (Aufguss 3–4 dünn) → Zuschläge erhöhen oder
  mehr Blatt.
- Dial-In-Sperre für Tee (`home.open_dialin`, `main.py`) erst aufheben, wenn
  die Tee-Regeln stehen; Tests nach Vorbild der 19 Kaffee-Fälle.
- Der KI-Assistent (`save_dialin_advice`) funktioniert dann auch für Tee; dazu
  in `get_dialin_suggestion` die Aufgussliste und die Sorten-Startwerte
  mitgeben.

### 4. Verkostung für Tee

- Eigene Geschmacks-Chips für Tee (Familien aus `tasting.md`) statt der
  Kaffee-Aromen, wenn die Zutat Tee ist.
- Mundgefühl-Felder: Adstringenz (bestehendes Skalenmuster 1–5), Körper,
  Häkchen Hui Gan / Sheng Jin. Bestehende Spalten `acidity`/`sweetness`/
  `strength` nicht umdeuten – neue Spalten mit klaren Namen.

### 5. Lernhilfen

- **Lernkarten**: kurze Tipps im Formular passend zum Moment (vor dem ersten
  Aufguss „Gaiwan vorwärmen“, nach Aufguss 1 „komplett ausgießen, Deckel
  schräg“). Quelle: Anfängerfehler in `learning-path.md`. Abschaltbar in den
  Einstellungen (Muster wie `dialInAssistant`).
- **Kontrast-Sitzung**: zwei Tees nebeneinander als verknüpfte Brews
  (gemeinsame `sessionId`) – später, wenn Bausteine 1–3 stehen.
- **Rezepte für Tee**: der Katalog (Status, Quelle, „passt zu“) funktioniert
  schon; „passt zu“ für Tee wäre `fitsTeaType` statt Aufbereitung/Röstgrad.
- KI-Coaching über MCP: Tools liefern Aufgussliste und Startwerte; der Nutzer
  kann seine KI fragen „Was mache ich beim nächsten Tie Guan Yin anders?“.
  Ideen-Postfach (`suggest_recipe`) funktioniert auch für Tee-Rezepte.

## Was nicht tun

- Keine zweiten Tabellen für Tee (siehe Leitentscheidung, und Memory
  „BrewLog: Tee-Erweiterung“).
- Keine Kaffee-Begriffe in Tee-Ansichten (Mahlgrad, Ratio 1:2, Bohne).
- Keine Einzelwerte als Wahrheit anzeigen – immer Bereich + Startwert.
- Keine Gesundheits- oder Cha-Qi-Versprechen.

## Tests, die dazugehören

- Normalisierung `infusions` (Müll, zu viele Einträge, falsche Typen).
- Backup-Export/-Import mit Aufgüssen.
- Startwerte: Blattmenge aus Volumen × Ratio, Grenzen.
- Tee-Dial-In-Regeln: je Eindruck genau ein Hebel, Grenzen eingehalten.
- MCP: Brew mit Aufgüssen lesen/schreiben, Lese-Token sieht keine Schreibtools.
- Endpunkt-Tests in `tests/test_endpoints.py` für jede neue Route.
