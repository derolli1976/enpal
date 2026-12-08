# 3.4.0b2 - Beta: Enpal API an die überarbeitete Schnittstelle angepasst

Enpal hat die Beschreibung der lokalen Schnittstelle überarbeitet. Diese Beta passt die Datenquelle **"Enpal API (Beta)"** daran an. Alles Grundlegende zur neuen Datenquelle (Voraussetzungen, Schlüssel einrichten, Erneuern) steht in den [Release Notes 3.4.0b1](RELEASE_NOTES_3.4.0b1.md).

> ⚠️ **Voraussetzung:** Die Enpal Box braucht weiterhin eine Firmware, die die Schnittstelle anbietet. WebSocket-, HTML- und InfluxDB-Modus sind von dieser Beta nicht betroffen.

---

## 🔑 Schlüssel (PSK)

- **Abgelehnter Schlüssel wird eindeutig erkannt:** Die Box meldet einen falschen Schlüssel jetzt ausdrücklich. Nur dann fordert Home Assistant zur Neu-Authentifizierung auf. Netzwerkprobleme oder ein Neustart der Box lösen keine Neu-Authentifizierung mehr aus, die Integration verbindet sich einfach neu. Bei Firmware mit der ersten Fassung der Schnittstelle schließt die Integration wie bisher aus dem Verbindungsabbruch auf einen falschen Schlüssel.
- **Erneuern ohne Aussperren:** Nach dem Erneuern bleibt der bisherige Schlüssel gültig, bis sich ein Programm mit dem neuen verbunden hat (höchstens 24 Stunden). Geht die Antwort der Box unterwegs verloren, ist die Integration nicht ausgesperrt. Da sie sich sofort mit dem neuen Schlüssel verbindet, gilt der alte in der Praxis direkt danach nicht mehr. Für andere Programme (evcc, ioBroker, …) ändert sich also nichts: Sie brauchen den neuen Schlüssel.
- **Fehler beim Erneuern:** Kann die Box keinen neuen Schlüssel erzeugen, zeigt der Assistent ihre Meldung an. Der bisherige Schlüssel bleibt gültig.
- **"Kein Schlüssel eingerichtet" oder "Firmware zu alt":** Die Integration unterscheidet beide Fälle jetzt sicher und zeigt die passende Meldung.

## 🔌 Verbindung

- **Verbindungslimit:** Die Box erlaubt höchstens 8 gleichzeitige Verbindungen, auch kurze Abfragen von Skripten zählen mit. Ist das Limit erreicht, zeigt der Assistent einen eigenen Hinweis. Im Betrieb steht es im Log, und die Integration versucht es später erneut.
- **Schnellerer Start:** Die Box markiert jetzt das Ende der ersten Datenübertragung. Die Integration wartet deshalb nicht mehr auf eine Pause im Datenstrom, der Start ist etwa eine Sekunde schneller.
- **Rate-Limit:** Weist die Box eine Anfrage wegen zu vieler Nachrichten ab, sendet die Integration sie nach einer kurzen Pause erneut. Die Verbindung bleibt dabei bestehen.
- **Verbindungsabbrüche werden schneller bemerkt:** Die Integration prüft die Verbindung alle 30 Sekunden statt alle 2 Minuten.
- **Status der Box:** Die Box meldet über ihren Status-Endpunkt jetzt auch Firmware-Version, Version der Schnittstelle und ob ein Schlüssel eingerichtet ist. Die Integration nutzt das für die Erkennung im Netzwerk und liest dort die Firmware-Version, wenn die Box keine Weboberfläche hat.

## 📊 Messwerte

- **Auch interne Werte:** Laut Enpal liefert die Schnittstelle alle Werte, auch die, die auf der Weboberfläche hinter "Show unsupported/internal values" liegen. Die Einschränkung aus 3.4.0b1 entfällt.
- **Ausfälle werden gemeldet:** Wird ein Wert an der Box nicht mehr verfügbar, meldet die Box das. Die Entität wird dann `unavailable` statt auf dem letzten Wert stehen zu bleiben.

## 🛠️ Test-Werkzeug

- `scripts/enpal_api_cli.py status` zeigt jetzt auch Firmware-Version, Version der Schnittstelle und ob ein Schlüssel eingerichtet ist.

## 🧪 Bekannte Einschränkungen der Beta

- Getestet gegen einen nachgebauten Server; ein Test an einer Box mit der neuen Firmware steht noch aus. Rückmeldungen sind sehr willkommen.
- Firmware mit dem Kartenlayout vor 8.51 zeigt einige Werte (z. B. Phasenleistungen) in zwei Karten; die Schnittstelle liefert jeden Wert nur einmal. Betroffen sind nur ältere Layouts.

## 🔄 Kompatibilität

- Keine Änderungen an Entity-IDs
- WebSocket-, HTML- und InfluxDB-Modus unverändert; "Auto-detect" wählt die Enpal API nicht aus
- Enthält alle Änderungen aus 3.4.0b1

## ❤️ Unterstützung

Wenn dir die Integration hilft und du die Weiterentwicklung unterstützen möchtest, freue ich mich über eine Spende über die **Sponsoring-Sektion** dieses Repositories (Button "Sponsor" oben auf der [Projektseite](https://github.com/derolli1976/enpal)) oder über [Buy Me a Coffee](https://buymeacoffee.com/derolli1976). Danke!
