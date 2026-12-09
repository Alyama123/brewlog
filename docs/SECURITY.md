# Sicherheit und Betrieb

## Wogegen dieses Projekt schützt – und wogegen nicht

BrewLog kennt **Benutzerkonten mit getrennten Tagebüchern**. Jedes Konto sieht
ausschließlich seine eigenen Bohnen, Brews, Rezepte und Geräte.

| | |
| --- | --- |
| Anmeldung | Benutzername und Passwort, wahlweise zusätzlich Passkey |
| Sitzung | HttpOnly-Cookie, 30 Tage, einzeln beendbar |
| Maschinen | eigene Gerätetokens, einzeln widerrufbar |
| Konten anlegen | nur Verwalter; das erste Konto wird Verwalter |
| Der Server spricht | HTTP, **nicht** HTTPS |

**Passkeys brauchen HTTPS.** Browser geben WebAuthn nur im „secure context"
frei. Über eine LAN-Adresse bleibt die Passwortanmeldung der einzige Weg;
deshalb sind Passkeys eine zusätzliche Methode, nie die einzige.

Ein Passkey ist außerdem an die Domain gebunden, unter der er registriert
wurde. Wer die Instanz mal über eine IP und mal über einen Namen aufruft,
braucht für beides einen eigenen.

Eingebaut sind:

- **Passwörter über scrypt.** Speicherhart, mit eigenem Salt je Passwort. Nur
  der Hash liegt in der Datenbank.
- **Zeitkonstante Vergleiche.** Ein naives `==` bricht beim ersten falschen
  Zeichen ab; aus den Antwortzeiten ließe sich ein Schlüssel sonst Zeichen für
  Zeichen erraten. Auch die Anmeldung rechnet bei unbekanntem Benutzernamen
  weiter, damit die Antwortzeit nicht verrät, welche Konten existieren.
- **Nur Hashes gespeichert.** Sitzungs- und Gerätetokens liegen ausschließlich
  als Hash in der Datenbank. Wer die Datei erbeutet, kann damit keine Sitzung
  übernehmen.
- **Sperre nach Fehlversuchen.** Acht Fehlversuche je Herkunft innerhalb von
  15 Minuten, danach 15 Minuten Sperre mit `429` und `Retry-After`.
- **Verweigerter Start bei schwachem Schlüssel.** Platzhalter, gängige Wörter
  und alles unter 16 Zeichen lehnt der Server beim Start ab. Lieber ein
  Container, der nicht hochkommt, als einer, der mit `changeme` im Netz steht.
- **Sicherheits-Header.** Strenge Content-Security-Policy (keine fremden
  Quellen, kein Einbetten in fremde Seiten), `nosniff`, `no-referrer`.

Nicht eingebaut ist **Verschlüsselung**. Darum muss sich der Betrieb kümmern.

## Wie man es betreibt

### Nur im Heimnetz (Standard)

Nichts weiter zu tun. Der Container veröffentlicht Port 8080 im lokalen Netz.
Der Router darf diesen Port **nicht** nach außen weiterleiten.

Zum Prüfen: Im Router unter Portfreigaben nachsehen. Ein DNS-Eintrag allein
macht nichts erreichbar – erst die Portweiterleitung öffnet die Tür.

### Von außen erreichbar: Cloudflare Tunnel mit Access

Der empfohlene Weg, wenn der Zugriff von unterwegs nötig ist. Vorteile:

- **Kein offener Port.** Der Tunnel baut die Verbindung von innen nach außen
  auf; im Router bleibt alles zu.
- **TLS** übernimmt Cloudflare.
- **Access** setzt eine echte Anmeldung davor – etwa Einmalcode per E-Mail.
  Wer die nicht besteht, sieht den Server gar nicht erst.

Damit liegen zwei unabhängige Schlösser hintereinander: die Anmeldung bei
Cloudflare und der API-Key der Anwendung.

Einrichtung in Kurzform:

1. In Cloudflare Zero Trust unter *Networks → Tunnels* einen Tunnel anlegen und
   den Token kopieren.
2. Als *Public Hostname* die gewünschte Adresse eintragen, Ziel
   `http://brewlog:8000`.
3. Token in die `.env` als `CLOUDFLARE_TUNNEL_TOKEN`, dann
   `docker compose -f docker-compose.yml -f docker-compose.tunnel.yml up -d`.
4. Unter *Access → Applications* eine Anwendung für diese Adresse anlegen und
   als Richtlinie die eigene E-Mail-Adresse hinterlegen.
5. Im Router die Portweiterleitung **entfernen**, falls vorhanden. Ein
   vorhandener DDNS-Eintrag wird nicht mehr gebraucht – der Tunnel pflegt den
   DNS-Eintrag selbst.

Dazu am Server `BREWLOG_TRUST_PROXY=1` setzen. Ohne das erscheinen alle
Anfragen mit der Adresse des Tunnel-Containers, und ein einzelner Angreifer
würde mit seinen Fehlversuchen alle anderen aussperren.

> **Wichtig:** Mit `BREWLOG_TRUST_PROXY=1` glaubt der Server den Headern
> `CF-Connecting-IP` und `X-Forwarded-*`. Ist er zusätzlich direkt erreichbar
> (etwa Port 8080 im Heimnetz), gehört `BREWLOG_TRUSTED_PROXIES` dazu: Namen,
> IPs oder Netze des Tunnels, mit Komma getrennt. Dann gelten die Header nur
> für Anfragen von dort, und niemand kann sich per erfundenem Header eine
> frische Fehlerzählung verschaffen. Kommt der Tunnel aus einem anderen
> Docker-Netz über den Host-Port herein, ist es die Gateway-Adresse des
> BrewLog-Netzes (`docker inspect brewlog` → `Gateway`).

## Wenn doch etwas schiefgeht

Fehlversuche landen im Protokoll des Containers:

```bash
docker logs brewlog | grep -i anmeldung
```

Bei Verdacht auf ein abhandengekommenes Gerätetoken: unter Einstellungen →
Gerätetokens widerrufen und ein neues erzeugen. Es gilt sofort nicht mehr.

Passwort vergessen: Der Verwalter vergibt unter Einstellungen → Konten ein
Einmal-Passwort. Kommt der Verwalter selbst nicht mehr hinein, geht das über
die Konsole des Containers:

```bash
docker exec -it brewlog python -m brewlog.admin reset-password
```

Ohne Namen trifft es den einzigen Verwalter; `users` listet die Konten,
`reset-password <name>` setzt ein bestimmtes zurück. Das Passwort erscheint
nur in der Konsole, nicht im Protokoll.

## Der alte API-Key

Ältere Installationen hatten einen einzelnen `BREWLOG_API_KEY`. Er gilt weiter
als Gerätetoken und handelt im Namen des **ersten** Kontos – so laufen
bestehende Clients beim Update nicht ins Leere. Neue Installationen setzen
ihn nicht. Wer ihn nicht mehr braucht,
entfernt ihn aus der `.env`; der Server startet auch ohne.

Der Bestand aus der Zeit vor den Konten hat keinen Eigentümer. Er wird dem
ersten angelegten Konto zugeschlagen. **Wer diese Instanz einrichtet, bekommt
also die vorhandenen Daten** – das erste Konto sollte der Betreiber selbst
anlegen, bevor er jemandem den Zugang gibt.

## Was bewusst offen bleibt

- **Die Sitzung liegt im Cookie**, nicht im `localStorage` – für JavaScript
  unsichtbar. Eingeschleuster Code könnte sie dennoch *benutzen*, solange er im
  selben Ursprung läuft. Die strenge CSP macht das unwahrscheinlich.
- **Die Datenbank ist unverschlüsselt.** Wer Zugriff auf das Docker-Volume hat,
  liest alles.
- **Kein Audit-Log.** Es lässt sich nicht nachvollziehen, wer was geändert hat –
  bei einem einzigen Schlüssel wäre die Antwort ohnehin immer dieselbe.

Für ein Brühtagebuch ist das vertretbar. Wer damit Sensibleres verwaltet,
sollte an diesen drei Stellen nachlegen.
