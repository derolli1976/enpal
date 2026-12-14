# 3.9.9b2 - Beta für 4.0.0: Enpal API, die offizielle lokale Schnittstelle

Diese Beta ist der zweite Release-Kandidat für 4.0.0. Die Release Notes enthalten alle Änderungen seit 3.3.0, auch die aus den Betas 3.4.0b4, 3.4.0b5 und 3.9.9b1.

Mit 4.0.0 unterstützt die Integration die neue offizielle lokale Schnittstelle von Enpal, die **Enpal API**. Enpal verteilt die passende Firmware in der nächsten Zeit nach und nach auf die Boxen. Bis sie bei dir ankommt, läuft alles weiter wie bisher. Du musst nichts tun.

Außerdem ist die Integration gründlich überarbeitet. Dabei entfallen einige alte Funktionen, etwa die Auswahl der Sensorgruppen, das Wallbox Add-on und die Option "Wallbox-Steuerung aktivieren", und die Entitäten heißen jetzt nach dem Standard von Home Assistant. Die Integration braucht Home Assistant 2026.10 oder neuer. Deshalb wird 4.0.0 eine neue Hauptversion; was sich ändert, steht unter Kompatibilität.

> ⚠️ **Beta:** Installiere sie nur, wenn du testen willst. Fehler meldest du bitte als [Issue](https://github.com/derolli1976/enpal/issues) mit Debug-Log.

## 🆕 Neu seit 3.9.9b1

- **Gerätesuche** mit Fortschrittsanzeige. Sie hört beim ersten Treffer auf. In größeren Netzen brach sie vorher mit "Unknown error occurred" ab.
- **IP-Adresse statt URL:** Die manuelle Einrichtung fragt nach der IP-Adresse, die Dialoge zeigen die Adresse statt der URL. Eine nicht erreichbare Adresse meldet der Assistent nach etwa 10 Sekunden.
- **Wallbox automatisch:** Die Option "Wallbox-Steuerung aktivieren" entfällt. Meldet die Box eine Wallbox, richtet die Integration sie ein.
- **Enpal API:** Fehlende Werte bleiben 2 Minuten stehen, Zustandswerte wie der System State 2 Stunden. Die Batterie-Seriennummer erscheint nur noch einmal.
- **Optionen:** Der Wechsel auf die Enpal API lädt nur einmal neu. Der InfluxDB-Token ist verdeckt.
- **Reparaturen:** Beim Löschen des Eintrags verschwinden auch seine Hinweise.

---

## ✨ Neu: Datenquelle "Enpal API"

- Die Box schickt neue Werte von sich aus, etwa alle 5 Sekunden.
- Die Verbindung ist verschlüsselt und mit einem Schlüssel geschützt.
- Du bekommst alle Werte der Box, auch die, die auf der Weboberfläche ausgeblendet sind.
- Entity-IDs, Historie, Statistiken und Energy Dashboard bleiben erhalten. Ausnahme sind die Lebenszeitzähler der Batterie, wenn deine Box sie bisher am Wechselrichter zeigte (siehe Kompatibilität).
- Die Wallbox (Start, Stopp, Lademodus) läuft über dieselbe Verbindung.
- Meldet die Box einen Wert kurz als fehlend, behält die Integration bis zu 2 Minuten den letzten Wert. So flackert z. B. der Zähler für den Netzbezug nicht, den manche Boxen bei höherem Bezug immer wieder kurz verwerfen.
- Zustandswerte ohne Einheit, etwa der System State des Wechselrichters mit seinen abgeleiteten Sensoren, Seriennummern und Softwareversionen, behalten ihren letzten Wert bis zu 2 Stunden. Die Box liest manche davon nur alle paar Minuten und meldet sie dazwischen bis zu 70 Minuten lang als fehlend. Die Weboberfläche zeigt in dieser Zeit den letzten Wert, so bleiben sie auch mit der Enpal API sichtbar.
- Liefert die Box den Gesamtverbrauch nicht (Anlagen mit Huawei-Wechselrichter), berechnet die Integration ihn wie die Weboberfläche der Box: Erzeugung + Netzbezug + Batterie-Entladung − Einspeisung − Batterie-Ladung. Einzelne Werte, die die Box trotzdem ab und zu schickt, übernimmt sie nicht. Auf Firmware 8.53 ist der Gesamtverbrauch der Box im Dezember 2026 um rund 2660 kWh gesprungen und dann stehen geblieben. Der Tageszähler und die übrigen Zähler liefen richtig weiter.

In der Auswahl der Datenquelle ist die Enpal API noch als Beta gekennzeichnet, bis sie auf mehr Boxen im Einsatz ist.

## 🔄 So stellst du um

Sobald deine Box die Enpal API anbietet, erscheint unter **Einstellungen → Reparaturen** der Hinweis **"Enpal API verfügbar"**. Bei einer Neueinrichtung wählt "Automatisch erkennen" die Enpal API von selbst.

Für die Umstellung braucht die Integration einen Schlüssel (PSK) der Box. Der Assistent bietet zwei Wege an:

1. **Neuen Schlüssel holen:** Enpal Box über ihre Sicherung 5 bis 10 Minuten ausschalten, wieder einschalten und innerhalb von 10 Minuten im Assistenten weitermachen. Ist die Box noch nicht ganz hochgefahren, wartet der Assistent bis zu 1,5 Minuten auf sie.
2. **Vorhandenen Schlüssel eingeben**, wenn z. B. evcc oder ioBroker die Enpal API schon nutzt.

> ⚠️ Es gibt nur **einen** Schlüssel für alle Programme. Ein neuer Schlüssel macht den bisherigen ungültig. evcc, ioBroker und Co. brauchen dann ebenfalls den neuen. Die Integration zeigt ihn dir einmal an, notiere ihn dir.

Gerade keine Zeit für die Sicherung? Wähle "Vorerst ohne Enpal API weitermachen". Die Umstellung wird dir später wieder angeboten.

Lehnt die Box den Schlüssel später ab, meldet Home Assistant "Neu-Authentifizierung erforderlich" und führt dich durch die Einrichtung.

## 🛠️ Verbesserungen für alle Datenquellen

- **Firmware 8.53:** Die Box und ihre Firmware-Version werden wieder erkannt. Der Hinweis "HTML-Modus funktioniert nicht mehr" erscheint nur noch, wenn die Box wirklich keine Daten liefert.
- **Einrichtung:** Der Assistent erscheint vollständig in deiner Sprache. "Keines davon" bei der Gerätesuche führt jetzt zur manuellen Eingabe.
- **Manuelle Einrichtung:** Der Assistent fragt nach der IP-Adresse der Box, z. B. `192.168.1.50`. `http://` und `/deviceMessages` ergänzt die Integration selbst, eine vollständige URL geht weiter. Ist die Adresse nicht erreichbar, kommt die Meldung nach etwa 10 Sekunden statt nach knapp einer Minute.
- **Gerätesuche:** Die Suche zeigt eine Fortschrittsanzeige und hört auf, sobald sie eine Box gefunden hat. In größeren Netzen brach sie vorher nach etwa einer Minute mit "Unknown error occurred" ab, obwohl sie die Box schon gefunden hatte.
- **Weniger Log-Einträge** und keine Warnungen mehr ab Home Assistant 2026.12.
- **DC-Energiezähler:** Fehlt die DC-Leistung kurz, zählt der Zähler für die Lücke nichts mehr hinzu.
- **Schutz vor Zählersprüngen:** Liefert die Box kurzzeitig einen unmöglichen Zählerstand (z. B. 22264 kWh im Tageszähler), bleibt der letzte Wert stehen. Hält der neue Stand 2 Minuten an, wird er übernommen, etwa beim Zurücksetzen der Tageszähler um Mitternacht.
- **Box nicht erreichbar:** Antwortet die Box länger als drei Abfrageintervalle nicht (Standard: 3 Minuten), werden die Entitäten `unavailable`, statt alte Werte als aktuell zu zeigen. Der DC-Energiezähler zählt für die Ausfallzeit nichts hinzu.
- **Keine Gruppenauswahl mehr:** Werte, die du nicht brauchst, deaktivierst du am jeweiligen Gerät (Wechselrichter, Batterie, Wallbox, Wärmepumpe, Stromsensor) oder an der einzelnen Entität.
- **Wallbox ohne Add-on:** Die Integration steuert die Wallbox in jeder Datenquelle selbst, über die Enpal API oder die Wallbox-Seite der Box. Das alte Wallbox Add-on wird nicht mehr genutzt. Läuft es noch, erinnert dich ein Hinweis unter Reparaturen ans Deinstallieren. Schlägt ein Wallbox-Befehl fehl, zeigt die Oberfläche eine Fehlermeldung.
- **Wallbox:** Leistung und Ströme zeigen bei unbekanntem Wallbox-Status nicht mehr 0. Befehle und Statusabfragen laufen nacheinander. Bestätigt die Wallbox einen Befehl nicht, zeigen Schalter und Moduswahl nach 2 Minuten (bei längerem Abfrageintervall nach zwei Intervallen) wieder den tatsächlichen Zustand.
- **Kein Hängen bei einer stummen Box:** Antwortet die Box beim Verbindungsaufbau nicht, bricht die Integration nach 30 Sekunden ab, statt hängen zu bleiben.
- **InfluxDB-Token:** Er steht nicht mehr im Log und erscheint in den Optionen nur noch als verdecktes Feld. Lässt du das Feld leer, bleibt der gespeicherte Token.
- **Weniger Optionen:** Die wirkungslose Option "HTTP-Timeout" ist entfernt.
- **Umbenannte Entitäten:** Wallbox-Schalter, Moduswahl, Buttons, Wallbox-Leistung und der DC-Tageszähler funktionieren auch, wenn du ihre Bezugs-Entitäten umbenennst.
- **Ohne psutil:** Die Gerätesuche ermittelt die eigenen Netzwerke über Home Assistant.
- **DC-Tageszähler:** Er meldet den Tagesbeginn so, wie die Statistik von Home Assistant ihn erwartet, und richtet sich nach der Zeitzone von Home Assistant.
- **InfluxDB:** Ein einzelner ungültiger Messwert (NaN) lässt nicht mehr den ganzen Abruf scheitern.
- **Entlastung:** Die Seite der Box wird nicht mehr im Haupt-Thread von Home Assistant ausgewertet.
- **Namen nach Home-Assistant-Standard:** Home Assistant setzt den Gerätenamen vor den Namen der Entität, etwa "Wechselrichter Power DC Total". Die Bedienelemente der Wallbox und die berechneten DC-Zähler heißen auf Deutsch und Englisch passend zur Sprache von Home Assistant. Die Entity-IDs bleiben, auch bei neuen Installationen.
- **Wallbox-Quellen:** Selbst gewählte Quellen für Lademodus und Status der Wallbox bleiben beim Speichern der Optionen erhalten. Die Auswahl zeigt die Wallbox-Werte, die die Integration von der Box bekommt, auch mit Firmware 8.51.
- **Fehlerhafte Daten der Box:** Kaputte Nachrichten verwirft die Integration, statt die Verbindung zu beenden oder Home Assistant lange zu beschäftigen.
- **Stabiler beim Neuladen und Entfernen** der Integration.

## 🧪 Getestet

- 589 automatische Tests.
- Echte Enpal Box mit Huawei-Wechselrichter, Batterie und Wallbox, Firmware 8.53.2, in Home Assistant 2026.12.2 (Docker):
  - Neueinrichtung mit "Automatisch erkennen" und Enpal API, Schlüssel von Hand. Falsche und zu kurze Schlüssel werden abgelehnt.
  - Neueinrichtung mit WebSocket, HTML und InfluxDB. Wechsel zwischen allen Datenquellen über die Optionen.
  - Update von 3.3.0 (WebSocket) mit Energy Dashboard: alle Entity-IDs gleich, Statistik ohne Lücke, danach Umstellung über die Reparatur "Enpal API verfügbar".
  - Wallbox über Enpal API und über die Wallbox-Seite: Lademodus, Start, Stopp.
  - Neustart von Home Assistant, Ausfall der Box, Rückkehr der Box.
- Nachgebildete Box: Schlüssel von der Box holen, Neu-Authentifizierung nach Schlüsselwechsel, Schlüssel erneuern, Reparaturen.
- Home Assistant 2026.10.0 als Mindestversion.
- Manueller Test von 3.9.9b1 in einer Home-Assistant-Instanz: Einrichtung, Update, Wechsel der Datenquellen. Die Befunde sind in 3.9.9b2 behoben.

## 🔄 Kompatibilität

- Keine Änderungen an Entity-IDs, auch nicht bei neuen Installationen. Ausnahme sind die beiden Lebenszeitzähler der Batterie und die EEBUS-Werte über die Enpal API.
- **Batterie-Lebenszeitzähler:** Die Enpal API und die Weboberfläche ab Firmware 8.53 ordnen Ladung und Entladung der Batterie zu. Die Integration folgt dieser Zuordnung, die Entitäten heißen dann `sensor.battery_energy_charge_lifetime` und `sensor.battery_energy_discharge_lifetime`. Neue Entitäten bekommst du mit InfluxDB, mit einer Beta der Enpal API und beim Wechsel auf die Enpal API, wenn die Zähler bisher `sensor.inverter_energy_battery_*_lifetime` hießen. Mit WebSocket und HTML bleiben die IDs, wie sie sind. Die alten Entitäten werden `unavailable`. Trage die neuen im Energy Dashboard ein. Die Reparatur "Enpal API verfügbar" nennt dir vor der Umstellung die betroffenen Entitäten.
- **EEBUS-Werte über die Enpal API** heißen wie im WebSocket-Modus `sensor.iotedgedevice_eebus_*` statt `sensor.controlbox_eebus_*`.
- **Gesamtverbrauch nach der Umstellung auf die Enpal API:** Hat deine Box einen falschen, eingefrorenen Gesamtverbrauch geliefert, fällt der Zähler einmal auf den berechneten Wert. Home Assistant bucht das als negativen Verbrauch in dieser Stunde. Unter **Entwicklerwerkzeuge → Statistiken** kannst du den Wert dieser Stunde korrigieren.
- **Neue Anzeigenamen:** Home Assistant setzt den Gerätenamen vor den Namen der Entität. Dashboards und Karten ohne eigene Namen zeigen die neuen Namen. Selbst vergebene Namen bleiben.
- **Nur noch eine Enpal Box** pro Home Assistant. Vorhandene Einträge bleiben unverändert.
- Ist die Box nicht erreichbar, werden die Entitäten nach drei Abfrageintervallen `unavailable`.
- Die Auswahl der Sensorgruppen entfällt. Im WebSocket-Modus können dadurch einige neue Sensoren erscheinen.
- **Die Wallbox-Steuerung braucht Firmware 8.50 oder neuer** oder die Enpal API. Das alte Wallbox Add-on wird nicht mehr genutzt.
- **Keine Option "Wallbox-Steuerung aktivieren" mehr:** Meldet die Box eine Wallbox, richtet die Integration Steuerung und Status selbst ein. Hattest du die Option bisher aus, bekommst du die Wallbox-Entitäten jetzt dazu. Brauchst du sie nicht, deaktiviere sie. Die Option wird beim ersten Start aus der Konfiguration entfernt.
- Die Option "HTTP-Timeout" entfällt, sie hatte keine Wirkung.
- Die Abhängigkeit `psutil` entfällt.
- Nicht mehr genutzte Optionen werden beim ersten Start aus der Konfiguration entfernt.
- Bestehende Einträge behalten ihre Datenquelle. WebSocket, HTML und InfluxDB funktionieren weiter. Die Enpal API wird nur angeboten.
- **Neue Mindestversion: Home Assistant 2026.10.0.** Mit einer älteren Version bietet HACS das Update nicht an, deine installierte Version läuft weiter.

## ❤️ Unterstützung

Wenn dir die Integration hilft und du die Weiterentwicklung unterstützen möchtest, freue ich mich über eine Spende über die **Sponsoring-Sektion** dieses Repositories (Button "Sponsor" oben auf der [Projektseite](https://github.com/derolli1976/enpal)) oder über [Buy Me a Coffee](https://buymeacoffee.com/derolli1976). Danke!
