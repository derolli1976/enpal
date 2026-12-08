# 3.4.0b1 - Beta: Enpal API als neue Datenquelle

Diese Beta unterstützt die neue offizielle lokale Schnittstelle von Enpal als zusätzliche Datenquelle **"Enpal API (Beta)"**. WebSocket-, HTML- und InfluxDB-Modus bleiben unverändert und funktionieren weiter wie bisher.

> ⚠️ **Voraussetzung:** Die Enpal Box braucht eine Firmware, die die Schnittstelle bereits anbietet. Auf älterer Firmware meldet der Assistent, dass die Schnittstelle nicht verfügbar ist. Bitte die neue Datenquelle nur testen, wenn deine Box die passende Firmware hat.

---

## ✨ Neu: Datenquelle "Enpal API (Beta)"

- **Push statt Abfrage:** Die Box schickt neue Messwerte von sich aus, etwa alle 5 Sekunden. Die Webseite `/deviceMessages` wird dafür nicht mehr ausgelesen.
- **Verschlüsselt:** Die Verbindung ist verschlüsselt und mit einem Schlüssel (PSK) geschützt, den die Box erzeugt.
- **Gleiche Entity-IDs:** Werte landen in denselben Entitäten wie im WebSocket-Modus (Firmware 8.51). Historie, Statistiken, Energy Dashboard und Automationen bleiben erhalten. Das ist per Test gegen die vorhandenen Mitschnitte abgesichert (Entity-ID, Einheit, Geräteklasse und State-Class).
- **Keine Ersatzwerte:** Meldet die Box einen Wert als fehlend, nicht unterstützt oder nicht zutreffend, wird die Entität `unavailable`. Es wird keine 0 geschrieben, damit entstehen keine Phantom-Spitzen im Energy Dashboard.
- **Wallbox:** Start, Stopp und Lademodus laufen über dieselbe Verbindung. Lehnt die Box einen Befehl ab, erscheint eine Fehlermeldung in der Oberfläche. Kommt eine angenommene Änderung nicht innerhalb von 60 Sekunden im Datenstrom an, steht eine Warnung im Log. Schalter, Auswahl, Buttons und Status-Sensoren behalten ihre IDs.
- **Neue und weggefallene Messwerte:** Beim Start vergleicht die Integration die Liste der angebotenen Werte mit dem letzten Start und schreibt Änderungen ins Log (Info-Level).

## 🔑 Schlüssel (PSK) einrichten

Im Setup oder in den Optionen die Datenquelle "Enpal API (Beta)" wählen. Danach:

1. **Neuen Schlüssel von der Box holen:** Enpal Box über die eingebaute Sicherung 5 bis 10 Minuten ausschalten, wieder einschalten und innerhalb von 10 Minuten im Assistenten fortfahren. Der Assistent zeigt an, wie lange das Einrichtungsfenster noch offen ist.
2. **Oder vorhandenen Schlüssel eingeben**, z. B. aus evcc oder ioBroker (64 Hex-Zeichen).

Jeder Schlüssel wird vor dem Speichern mit einer Testverbindung geprüft.

> ⚠️ Es gibt nur **einen** Schlüssel für alle Programme. Ein neu angeforderter oder erneuerter Schlüssel macht den bisherigen ungültig, andere Programme (evcc, ioBroker, …) brauchen dann den neuen. Die Integration zeigt einen neuen Schlüssel deshalb **einmal** an. Er wird sofort gespeichert und erscheint nie im Log oder in der Diagnose.

**Schlüssel abgelehnt:** Die Box meldet einen abgelehnten Schlüssel ausdrücklich. Bei Firmware mit der ersten Fassung der Schnittstelle schließt die Integration darauf aus dem Verbindungsabbruch. Lehnt sie ihn mehrfach hintereinander ab, meldet Home Assistant "Neu-Authentifizierung erforderlich" und führt durch die Einrichtung. Die Entitäten werden nicht stillschweigend `unavailable`. Netzwerkprobleme oder ein Neustart der Box lösen keine Neu-Authentifizierung aus, die Integration verbindet sich dann einfach neu.

**Schlüssel erneuern:** In den Optionen unter "Schlüssel der Enpal API" → "PSK erneuern". Nach einer ausdrücklichen Bestätigung erzeugt die Box einen neuen Schlüssel und trennt alle Verbindungen. Die Integration speichert ihn sofort und verbindet sich neu. Bis sich ein Programm mit dem neuen Schlüssel verbunden hat, bleibt der bisherige gültig (höchstens 24 Stunden). Geht die Antwort der Box verloren, ist die Integration also nicht ausgesperrt. Eine automatische Erneuerung gibt es nicht.

**Verbindungslimit:** Die Box erlaubt höchstens 8 gleichzeitige Verbindungen, auch kurze Abfragen von Skripten zählen mit. Ist das Limit erreicht, zeigt der Assistent einen eigenen Hinweis, und im Betrieb versucht die Integration es später erneut.

## 🔍 Weitere Änderungen

- **Discovery:** Boxen ohne Weboberfläche werden zusätzlich über den Status-Endpunkt der Enpal API erkannt. Er wird nur gefragt, wenn weder die Startseite noch `/deviceMessages` antwortet. Die Firmware-Version liest die Integration in diesem Fall ebenfalls dort aus.
- **Diagnose:** Neue Diagnosedaten für den Integrations-Eintrag (Verbindungsstatus, Fehlerart, Übersicht der Messwerte). Schlüssel, InfluxDB-Token und Messwert-Inhalte (z. B. Seriennummern) werden nicht ausgegeben.
- **DC-Energiezähler:** Fehlt die DC-Leistung kurzzeitig, zählt der berechnete Zähler für die Lücke nichts hinzu, statt die ganze Lücke mit dem nächsten Wert hochzurechnen.
- **Test-Werkzeug:** `scripts/enpal_api_cli.py` liest Status, Schlüssel, Messwerte und den Datenstrom einer echten Box aus und vergleicht die Entity-IDs mit dem HTML-Modus.

## 🛠️ Verbesserungen für alle Datenquellen

- **Sprache im Assistenten:** Einrichtungsmethode, gefundene Geräte, Datenquelle und die Auswahl der Wallbox-Sensoren erscheinen jetzt in der Sprache des Benutzers. Bisher richteten sie sich nach der Systemsprache. Das Feld "Datenquelle" hat jetzt eine Beschriftung.
- **Discovery:** "Keines davon" führt jetzt zur manuellen Eingabe statt zu einer Fehlermeldung. Der Netzwerk-Scan läuft nur noch einmal und startet beim Bestätigen nicht erneut.
- **Weniger Log-Einträge:** Die Liste aller Sensoren steht nur noch im Debug-Log. Bisher löste sie bei jedem Laden die Home-Assistant-Warnung "logging too frequently" aus.
- **Home Assistant 2026.12:** Keine Deprecation-Warnungen mehr zu `DeviceInfo`.
- **Firmware 8.53:** Die Integration erkennt die Box jetzt an ihrer Startseite ("Smart Energy Manager") statt an `/deviceMessages` und liest die Firmware-Version auch im neuen Format "Smart Energy Manager 8.53.x". Bisher wurde die Version ab 8.53 nicht erkannt.
- **HTML-Modus:** Ab Firmware 8.53 liefert `/deviceMessages` die Gerätetabellen wieder direkt. Der Hinweis "HTML-Modus funktioniert nicht mehr" erscheint deshalb nur noch, wenn die Seite tatsächlich keine Gerätedaten enthält.
- **Stabilität beim Neuladen:** Der tägliche DC-Energiesensor, der Wallbox-Schalter und die Moduswahl hängen nach einem Neuladen nicht mehr mit alten Instanzen an Zustandsänderungen. Ein Fehler beim Entfernen der Integration ist behoben.

## 🧪 Bekannte Einschränkungen der Beta

- Getestet gegen einen nachgebauten Server; Rückmeldungen von echten Boxen sind sehr willkommen.
- Firmware mit dem Kartenlayout vor 8.51 zeigt einige Werte (z. B. Phasenleistungen) in zwei Karten; die Schnittstelle liefert jeden Wert nur einmal. Betroffen sind nur ältere Layouts.

## 🔄 Kompatibilität

- Keine Änderungen an Entity-IDs
- WebSocket-, HTML- und InfluxDB-Modus unverändert; "Auto-detect" wählt die Enpal API nicht aus
- Neue Abhängigkeit: `noiseprotocol==0.3.1` (wird von Home Assistant automatisch installiert)
- Enthält alle Änderungen aus 3.3.0

## ❤️ Unterstützung

Wenn dir die Integration hilft und du die Weiterentwicklung unterstützen möchtest, freue ich mich über eine Spende über die **Sponsoring-Sektion** dieses Repositories (Button "Sponsor" oben auf der [Projektseite](https://github.com/derolli1976/enpal)) oder über [Buy Me a Coffee](https://buymeacoffee.com/derolli1976). Danke!
