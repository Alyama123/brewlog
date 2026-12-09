# Sync-Protokoll

Die App bleibt *local-first*: Sie arbeitet immer auf ihrer eigenen Room-Datenbank und
gleicht mit dem Server ab, wenn er erreichbar ist. Fällt der Server aus, funktioniert
die App unverändert weiter.

## Identität der Datensätze

Vor dem Sync waren Datensätze nur über die lokale `id` (autoGenerate) identifizierbar.
Das reicht nicht mehr, sobald Tablet und Web-UI gleichzeitig anlegen – beide würden
dieselbe `id` vergeben. Deshalb bekommt jeder syncbare Datensatz zusätzlich:

| Feld | Zweck |
| --- | --- |
| `uuid` | geräteübergreifend eindeutige Identität, wird nie geändert |
| `updatedAtEpochMillis` | Zeitpunkt der letzten Änderung, Grundlage der Konfliktauflösung |
| `isDeleted` | Löschmarkierung (Tombstone) statt physischem Löschen |

Die lokale `id` bleibt bestehen und wird weiterhin für Room-Beziehungen benutzt.
Über die Geräte hinweg zählt ausschließlich `uuid`.

Beziehungen werden über UUIDs übertragen, nicht über lokale IDs:
`brews.beanUuid`, `brews.deviceUuid`, `brews.recipeUuid`, `recipes.deviceUuid`,
`recipe_steps` gehören ihrem Rezept über `recipeUuid`.

## Warum Tombstones

Ohne Löschmarkierung käme ein gelöschter Datensatz beim nächsten Abgleich vom
jeweils anderen Gerät zurück – es kann nicht zwischen „hier gelöscht" und „dort neu"
unterscheiden. Gelöschte Datensätze bleiben deshalb mit `isDeleted = true` erhalten
und werden von der Oberfläche ausgeblendet.

## Ablauf

Ein Sync ist ein einziger Request:

```
POST /api/sync
X-API-Key: <key>

{
  "since": 1786468998783,        // 0 beim ersten Sync
  "changes": {
    "beans":        [ ... ],     // lokal geänderte Datensätze seit dem letzten Sync
    "devices":      [ ... ],
    "recipes":      [ ... ],
    "recipeSteps":  [ ... ],
    "brews":        [ ... ]
  }
}
```

Antwort:

```
{
  "serverTime": 1786469100000,
  "changes": {
    "beans":        [ ... ],     // serverseitige Änderungen seit "since"
    "devices":      [ ... ],
    "recipes":      [ ... ],
    "recipeSteps":  [ ... ],
    "brews":        [ ... ]
  }
}
```

Der Client merkt sich `serverTime` und schickt ihn beim nächsten Mal als `since`.

### Zwei Wasserstände, nicht einer

Naheliegend, aber falsch: `serverTime` auch als Grenze zu benutzen, um lokale
Änderungen auszuwählen. Lokale Datensätze tragen die Zeit *des Geräts*. Geht die
Tabletuhr nach, sehen frisch angelegte Einträge älter aus als der gespeicherte
Serverzeitpunkt und werden nie hochgeladen – stillschweigend, ohne Fehlermeldung.

Der Client führt deshalb zwei Werte:

| Wert | Uhr | wofür |
| --- | --- | --- |
| `last_sync` | Server | `since` im Request, bestimmt was wir abholen |
| `last_push` | Gerät | Grenze für `getChangedSince()` auf den lokalen Tabellen |

`last_push` wird auf den Zeitpunkt *vor* dem Auslesen gesetzt, damit Änderungen,
die während des Abgleichs entstehen, beim nächsten Mal mitgenommen statt
übersprungen werden. Liegt der Wert in der Zukunft – etwa weil die Uhr
zurückgestellt wurde – wird er auf 0 zurückgesetzt und alles neu gesendet.

## Konfliktauflösung

Pro Datensatz gewinnt der höhere `updatedAtEpochMillis` (Last-Write-Wins). Bei
Gleichstand gewinnt der Server. Das ist bewusst simpel: Bei einem Nutzer mit einem
Tablet und einer Web-UI sind echte Konflikte selten, und ein Bohnendatensatz ist
klein genug, dass ein verlorener Feldwert schnell neu getippt ist.

Der Server verlässt sich nicht auf die Uhr des Clients für seine eigenen Änderungen –
er setzt `updatedAtEpochMillis` bei eigenen Schreibvorgängen auf seine Serverzeit.
Geht die Tabletuhr stark falsch, kann das die Konfliktauflösung verzerren; bei einem
Gerät im Heimnetz ist das vertretbar.

## Reihenfolge beim Anwenden

Beziehungen zwingen zu einer festen Reihenfolge, sonst zeigen Verweise ins Leere:

1. `devices`
2. `beans`
3. `recipes`
4. `recipeSteps`
5. `brews`

Verweist ein Brew auf eine noch unbekannte Bohnen-UUID, wird das Feld auf `null`
gesetzt statt den Datensatz zu verwerfen – so geht nie ein Brew verloren.

## Authentifizierung

Ein gemeinsamer API-Key im Header `X-API-Key`. Das genügt im Heimnetz und ist
bewusst simpel gehalten. Der Verkehr läuft unverschlüsselt über HTTP; wer im selben
Netz mitliest, sieht Key und Daten. Für den Einsatz über das Internet hinaus wäre
ein Reverse Proxy mit HTTPS nötig.

## Schritte eines Rezepts

`recipe_steps` haben keine eigene fachliche Identität, werden aber trotzdem einzeln
synchronisiert (mit eigener `uuid`), damit das Bearbeiten einzelner Schritte auf
beiden Seiten funktioniert, ohne das ganze Rezept zu ersetzen.
