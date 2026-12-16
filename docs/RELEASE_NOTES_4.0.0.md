# 4.0.0 - Enpal API: die offizielle lokale Schnittstelle

Mit 4.0.0 unterstützt die Integration die neue offizielle lokale Schnittstelle von Enpal, die **Enpal API**. Enpal verteilt die passende Firmware nach und nach auf die Boxen. Bis sie bei dir ankommt, läuft alles weiter wie bisher. Du musst nichts tun.

Außerdem ist die Integration gründlich überarbeitet. Einige alte Funktionen entfallen, die Entitäten heißen nach dem Standard von Home Assistant und die Mindestversion ist Home Assistant 2026.10. Was du beim Update beachten solltest, steht unter Kompatibilität.

---

## ✨ Neu: Datenquelle "Enpal API"

- Die Box schickt neue Werte von sich aus, im Abstand weniger Sekunden.
- Die Verbindung ist verschlüsselt und mit einem Schlüssel geschützt.
- Du bekommst alle Werte der Box, auch die, die auf der Weboberfläche ausgeblendet sind.
- Die Wallbox (Start, Stopp, Lademodus) läuft über dieselbe Verbindung.
- Entity-IDs, Historie, Statistiken und Energy Dashboard bleiben erhalten. Die wenigen Ausnahmen stehen unter Kompatibilität.
- Meldet die Box einen Wert kurz als fehlend, behält die Integration den letzten Wert für eine kurze Zeit. Zustandswerte ohne Einheit, etwa der System State des Wechselrichters, Seriennummern und Softwareversionen, liest die Box nur selten. Sie bleiben deshalb länger sichtbar, so wie auf der Weboberfläche.
- Liefert die Box den Gesamtverbrauch nicht, berechnet die Integration ihn wie die Weboberfläche der Box aus Erzeugung, Netzbezug, Einspeisung und den Batteriezählern. Der berechnete Zähler geht nie zurück.

In der Auswahl der Datenquelle ist die Enpal API noch als Beta gekennzeichnet, bis sie auf mehr Boxen im Einsatz ist.

## 🔄 So stellst du um

Sobald deine Box die Enpal API anbietet, erscheint unter **Einstellungen → Reparaturen** der Hinweis **"Enpal API verfügbar"**. Bei einer Neueinrichtung wählt "Automatisch erkennen" die Enpal API von selbst.

Für die Umstellung braucht die Integration einen Schlüssel (PSK) der Box. Der Assistent bietet zwei Wege an:

1. **Neuen Schlüssel holen:** Schalte die Enpal Box über ihre Sicherung 5 bis 10 Minuten aus, schalte sie wieder ein und mach innerhalb von 10 Minuten im Assistenten weiter. Ist die Box noch nicht ganz hochgefahren, wartet der Assistent kurz auf sie.
2. **Vorhandenen Schlüssel eingeben**, wenn z. B. evcc oder ioBroker die Enpal API schon nutzt.

> ⚠️ Es gibt nur **einen** Schlüssel für alle Programme. Ein neuer Schlüssel macht den bisherigen ungültig. evcc, ioBroker und Co. brauchen dann ebenfalls den neuen. Die Integration zeigt ihn dir einmal an, notiere ihn dir.

Gerade keine Zeit für die Sicherung? Wähle "Vorerst ohne Enpal API weitermachen". Die Umstellung wird dir später wieder angeboten.

Lehnt die Box den Schlüssel später ab, meldet Home Assistant "Neu-Authentifizierung erforderlich" und führt dich durch die Einrichtung.

## 🛠️ Verbesserungen für alle Datenquellen

### Einrichtung

- Der Assistent erscheint vollständig in deiner Sprache.
- Die Gerätesuche zeigt eine Fortschrittsanzeige und hört auf, sobald sie eine Box gefunden hat. In größeren Netzen brach sie vorher mit einem Fehler ab. Sie ermittelt die eigenen Netzwerke jetzt über Home Assistant. "Keines davon" führt zur manuellen Eingabe.
- Bei der manuellen Einrichtung gibst du die IP-Adresse der Box ein. `http://` und `/deviceMessages` ergänzt die Integration selbst, eine vollständige URL geht weiter. Eine IPv6-Adresse gibst du als URL mit eckigen Klammern ein, z. B. `http://[fd00::1]`. Ist die Adresse nicht erreichbar, kommt die Meldung nach wenigen Sekunden.
- Mit Firmware 8.53 werden die Box und ihre Firmware-Version wieder erkannt. Der Hinweis "HTML-Modus funktioniert nicht mehr" erscheint nur noch, wenn die Box wirklich keine Daten liefert.

### Wallbox

- Die Integration steuert die Wallbox selbst, über die Enpal API oder die Wallbox-Seite der Box. Das Wallbox Add-on wird nicht mehr gebraucht. Läuft es noch, erinnert dich ein Hinweis unter Reparaturen ans Deinstallieren.
- Meldet die Box eine Wallbox, richtet die Integration Steuerung und Status selbst ein.
- Schlägt ein Befehl fehl, zeigt die Oberfläche eine Fehlermeldung. Bestätigt die Wallbox einen Befehl nicht, zeigen Schalter und Moduswahl nach kurzer Zeit wieder den tatsächlichen Zustand.
- Befehle und Statusabfragen laufen nacheinander.
- Leistung und Ströme zeigen bei unbekanntem Status nicht mehr 0.
- Selbst gewählte Quellen für Lademodus und Status bleiben beim Speichern der Optionen erhalten. Die Auswahl zeigt die Wallbox-Werte, die die Integration von der Box bekommt, auch mit Firmware 8.51.

### Zähler und Werte

- **Schutz vor Zählersprüngen:** Liefert die Box kurzzeitig einen unmöglichen Zählerstand, bleibt der letzte Wert stehen. Hält der neue Stand an, etwa beim Zurücksetzen der Tageszähler um Mitternacht, wird er übernommen.
- **DC-Energiezähler:** Fehlt die DC-Leistung oder ist die Box nicht erreichbar, zählt der Zähler für die Lücke nichts hinzu.
- **DC-Tageszähler:** Er meldet den Tagesbeginn so, wie die Statistik von Home Assistant ihn erwartet, und richtet sich nach der Zeitzone von Home Assistant.
- **Box nicht erreichbar:** Antwortet die Box länger als drei Abfrageintervalle nicht, werden die Entitäten `unavailable`, statt alte Werte als aktuell zu zeigen.
- **InfluxDB:** Ein einzelner ungültiger Messwert lässt nicht mehr den ganzen Abruf scheitern.
- Wallbox-Schalter, Moduswahl, Buttons, Wallbox-Leistung und der DC-Tageszähler funktionieren auch, wenn du ihre Bezugs-Entitäten umbenennst.

### Stabilität und Sicherheit

- Antwortet die Box beim Verbindungsaufbau nicht, bricht die Integration nach kurzer Zeit ab, statt hängen zu bleiben.
- Kaputte Nachrichten der Box verwirft die Integration, statt die Verbindung zu beenden oder Home Assistant lange zu beschäftigen.
- Die Seite der Box wird nicht mehr im Haupt-Thread von Home Assistant ausgewertet.
- Neuladen und Entfernen der Integration laufen sauber durch.
- Weniger Log-Einträge und keine Warnungen mehr ab Home Assistant 2026.12.
- Der InfluxDB-Token steht nicht mehr im Log und erscheint in den Optionen nur noch als verdecktes Feld. Lässt du das Feld leer, bleibt der gespeicherte Token.

## 🧪 Getestet

- Automatische Tests für alle Datenquellen.
- Echte Enpal Box mit Huawei-Wechselrichter, Batterie und Wallbox, Firmware 8.53, in Home Assistant 2026.12:
  - Neueinrichtung mit jeder Datenquelle und Wechsel zwischen ihnen.
  - Update von 3.3.0 mit Energy Dashboard: Entity-IDs und Statistik bleiben erhalten, danach Umstellung auf die Enpal API.
  - Wallbox: Lademodus, Start und Stopp.
  - Neustart von Home Assistant und Ausfall der Box.
- Einrichtung und Erneuerung des Schlüssels mit einer nachgebildeten Box.
- Home Assistant 2026.10 als Mindestversion.

## 🔄 Kompatibilität

- **Neue Mindestversion: Home Assistant 2026.10.0.** Mit einer älteren Version bietet HACS das Update nicht an, deine installierte Version läuft weiter.
- **Datenquelle:** Bestehende Einträge behalten ihre Datenquelle. WebSocket, HTML und InfluxDB funktionieren weiter. Die Enpal API wird nur angeboten.
- **Entity-IDs** bleiben, auch bei neuen Installationen. Ausnahmen:
  - **Batterie-Lebenszeitzähler:** Die Enpal API und die Weboberfläche ab Firmware 8.53 ordnen Ladung und Entladung der Batterie zu. Die Integration folgt dem, die Entitäten heißen dann `sensor.battery_energy_charge_lifetime` und `sensor.battery_energy_discharge_lifetime`. Das betrifft InfluxDB und die Enpal API, wenn die Zähler bisher `sensor.inverter_energy_battery_*_lifetime` hießen. Mit WebSocket und HTML bleibt alles, wie es ist. Die alten Entitäten werden `unavailable`, trage die neuen im Energy Dashboard ein. Die Reparatur "Enpal API verfügbar" nennt dir die betroffenen Entitäten vor der Umstellung.
  - **EEBUS-Werte über die Enpal API** heißen wie im WebSocket-Modus `sensor.iotedgedevice_eebus_*` statt `sensor.controlbox_eebus_*`.
- **Gesamtverbrauch nach dem Wechsel auf die Enpal API:** Hat deine Box bisher einen falschen, eingefrorenen Gesamtverbrauch geliefert, fällt der Zähler einmal auf den berechneten Wert. Home Assistant bucht das als negativen Verbrauch in dieser Stunde. Unter **Entwicklerwerkzeuge → Statistiken** kannst du den Wert korrigieren.
- **Anzeigenamen:** Home Assistant setzt den Gerätenamen vor den Namen der Entität, etwa "Wechselrichter Power DC Total". Die Bedienelemente der Wallbox und die berechneten DC-Zähler heißen passend zur Sprache von Home Assistant. Dashboards und Karten ohne eigene Namen zeigen die neuen Namen, selbst vergebene Namen bleiben.
- **Keine Gruppenauswahl mehr:** Werte, die du nicht brauchst, deaktivierst du am jeweiligen Gerät (Wechselrichter, Batterie, Wallbox, Wärmepumpe, Stromsensor) oder an der einzelnen Entität. Im WebSocket-Modus können dadurch einige neue Sensoren erscheinen.
- **Wallbox:** Die Steuerung braucht Firmware 8.50 oder neuer oder die Enpal API. Die Option "Wallbox-Steuerung aktivieren" entfällt. Hattest du sie bisher aus, bekommst du die Wallbox-Entitäten jetzt dazu. Brauchst du sie nicht, deaktiviere sie.
- **Entfernte Optionen:** "HTTP-Timeout" hatte keine Wirkung und entfällt. Nicht mehr genutzte Optionen werden beim ersten Start aus der Konfiguration entfernt.
- **Nur noch eine Enpal Box** pro Home Assistant. Vorhandene Einträge bleiben unverändert.
- Die Abhängigkeit `psutil` entfällt.

## ❤️ Unterstützung

Wenn dir die Integration hilft und du die Weiterentwicklung unterstützen möchtest, freue ich mich über eine Spende über die **Sponsoring-Sektion** dieses Repositories (Button "Sponsor" oben auf der [Projektseite](https://github.com/derolli1976/enpal)) oder über [Buy Me a Coffee](https://buymeacoffee.com/derolli1976). Danke!
