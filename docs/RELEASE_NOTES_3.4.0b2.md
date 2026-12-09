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
- **Rate-Limit:** Die Integration hält das Limit der Box von 4 Nachrichten pro Sekunde ein. Weist die Box eine Anfrage trotzdem ab, sendet die Integration sie nach einer kurzen Pause erneut. Die Verbindung bleibt dabei bestehen.
- **Abbrüche werden schnell bemerkt:** Die Integration prüft die Verbindung alle 30 Sekunden und verbindet sich bei Bedarf mit wachsendem Abstand neu.

## 🔍 Weitere Änderungen

- **Discovery:** Boxen ohne Weboberfläche werden zusätzlich über den Status-Endpunkt der Enpal API erkannt. Er wird nur gefragt, wenn weder die Startseite noch `/deviceMessages` antwortet. Die Firmware-Version liest die Integration in diesem Fall ebenfalls dort aus.
- **Diagnose:** Neue Diagnosedaten für den Integrations-Eintrag (Verbindungsstatus, Fehlerart, Übersicht der Messwerte). Schlüssel, InfluxDB-Token und Messwert-Inhalte (z. B. Seriennummern) werden nicht ausgegeben.
- **DC-Energiezähler:** Fehlt die DC-Leistung kurzzeitig, zählt der berechnete Zähler für die Lücke nichts hinzu, statt die ganze Lücke mit dem nächsten Wert hochzurechnen.
- **Test-Werkzeug:** `scripts/enpal_api_cli.py` liest Status (Firmware-Version, Version der Schnittstelle, Schlüssel eingerichtet, Einrichtungsfenster), Schlüssel, Messwerte und den Datenstrom einer echten Box aus und vergleicht die Entity-IDs mit dem HTML-Modus.

## 🛠️ Verbesserungen für alle Datenquellen

- **Sprache im Assistenten:** Einrichtungsmethode, gefundene Geräte, Datenquelle und die Auswahl der Wallbox-Sensoren erscheinen jetzt in der Sprache des Benutzers. Bisher richteten sie sich nach der Systemsprache. Das Feld "Datenquelle" hat jetzt eine Beschriftung.
- **Discovery:** "Keines davon" führt jetzt zur manuellen Eingabe statt zu einer Fehlermeldung. Der Netzwerk-Scan läuft nur noch einmal und startet beim Bestätigen nicht erneut.
- **Weniger Log-Einträge:** Die Liste aller Sensoren steht nur noch im Debug-Log. Bisher löste sie bei jedem Laden die Home-Assistant-Warnung "logging too frequently" aus.
- **Home Assistant 2026.12:** Keine Deprecation-Warnungen mehr zu `DeviceInfo`.
- **Firmware 8.53:** Die Integration erkennt die Box jetzt an ihrer Startseite ("Smart Energy Manager") statt an `/deviceMessages` und liest die Firmware-Version auch im neuen Format "Smart Energy Manager 8.53.x". Bisher wurde die Version ab 8.53 nicht erkannt.
- **HTML-Modus:** Ab Firmware 8.53 liefert `/deviceMessages` die Gerätetabellen wieder direkt. Der Hinweis "HTML-Modus funktioniert nicht mehr" erscheint deshalb nur noch, wenn die Seite tatsächlich keine Gerätedaten enthält.
- **Stabilität beim Neuladen:** Der tägliche DC-Energiesensor, der Wallbox-Schalter und die Moduswahl hängen nach einem Neuladen nicht mehr mit alten Instanzen an Zustandsänderungen. Ein Fehler beim Entfernen der Integration ist behoben.

## 🧪 Bekannte Einschränkungen der Beta

- Getestet gegen einen nachgebauten Server; ein Test an einer Box mit der neuen Firmware steht noch aus. Rückmeldungen von echten Boxen sind sehr willkommen.
- Firmware mit dem Kartenlayout vor 8.51 zeigt einige Werte (z. B. Phasenleistungen) in zwei Karten; die Schnittstelle liefert jeden Wert nur einmal. Betroffen sind nur ältere Layouts.

## 🔄 Kompatibilität

- Keine Änderungen an Entity-IDs
- WebSocket-, HTML- und InfluxDB-Modus unverändert; "Auto-detect" wählt die Enpal API nicht aus
- Enthält alle Änderungen aus 3.4.0b1

## ❤️ Unterstützung

Wenn dir die Integration hilft und du die Weiterentwicklung unterstützen möchtest, freue ich mich über eine Spende über die **Sponsoring-Sektion** dieses Repositories (Button "Sponsor" oben auf der [Projektseite](https://github.com/derolli1976/enpal)) oder über [Buy Me a Coffee](https://buymeacoffee.com/derolli1976). Danke!
