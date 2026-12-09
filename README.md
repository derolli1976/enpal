<p align="center">
  <img src="https://raw.githubusercontent.com/derolli1976/enpal/main/brands/enpal_webparser/logo.png" alt="Enpal Solar Logo" width="250"/>
</p>

# Enpal Solar – Home Assistant Integration

[![hacs_badge](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://github.com/hacs/integration)
[![HACS installs](https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=integration%20usage&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.enpal_webparser.total)](https://github.com/derolli1976/enpal)
[![GitHub release](https://img.shields.io/github/release/derolli1976/enpal.svg)](https://github.com/derolli1976/enpal/releases)
[![Pytest](https://github.com/derolli1976/enpal/actions/workflows/tests.yaml/badge.svg)](https://github.com/derolli1976/enpal/actions/workflows/tests.yaml)
[![CodeQL](https://github.com/derolli1976/enpal/actions/workflows/codeql.yaml/badge.svg)](https://github.com/derolli1976/enpal/actions/workflows/codeql.yaml)
[![Bandit](https://github.com/derolli1976/enpal/actions/workflows/bandit.yaml/badge.svg)](https://github.com/derolli1976/enpal/actions/workflows/bandit.yaml)
![Enpal_version](https://img.shields.io/badge/tested%20with%20enpal%20firmware-Solar%20Rel.%208.51-blue)

[![hacs_install](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=derolli1976&repository=enpal&category=integration)

<a href="https://buymeacoffee.com/derolli1976" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/default-orange.png" alt="Buy Me A Coffee" height="41" width="174"></a>

Eine Home Assistant Custom Integration zur lokalen Überwachung von Enpal Solaranlagen. Liest Daten direkt aus der lokalen Weboberfläche der Enpal Box und stellt über 100 Sensoren für Solaranlage, Batterie, Wallbox und Wärmepumpe bereit.

---

## 🧪 Beta 3.4.0b3: Enpal API

Die Beta unterstützt die neue offizielle lokale Schnittstelle von Enpal ("Enpal API"). Sie braucht eine Firmware der Enpal Box, die diese Schnittstelle bereits anbietet. "Automatisch erkennen" wählt sie dann zuerst, und bestehende Einträge bekommen unter Reparaturen einen Hinweis zur Umstellung. Die bisherigen Datenquellen bleiben verfügbar. Details im Abschnitt [Enpal API (Beta)](#enpal-api-beta) und in den [Release Notes zu 3.4.0b3](docs/RELEASE_NOTES_3.4.0b3.md).

## 🆕 Neu in Version 3.3.0

Die Integration legt jetzt **eigene Geräte** für Wechselrichter, Batterie, Wallbox, Wärmepumpe und Stromsensor an (Issue #192). Sie hängen als "Verbunden über Enpal Box" am Hauptgerät und lassen sich jeweils einem eigenen Bereich zuordnen, z. B. die Wallbox der Garage. Details im Abschnitt [Geräte und Bereiche](#geräte-und-bereiche).

Das Hauptgerät heißt jetzt **"Enpal Box"** (bisher "Enpal Webgerät"), und die Integration ist der Kategorie **Energie › Solar & Batterien** zugeordnet. Neue Mindestversion ist **Home Assistant 2024.3.0**.

> ⚠️ **Entity-IDs bleiben unverändert.** Automationen, Skripte und Dashboard-Karten, die als Ziel das **Gerät** "Enpal Box" verwenden, erreichen die verschobenen Entitäten aber nicht mehr. Bitte auf das neue Gerät (z. B. "Wallbox") oder direkt auf die Entität umstellen.

Details in den [Release Notes 3.3.0](docs/RELEASE_NOTES_3.3.0.md).

### Aus Version 3.2.0

Neue Datenquelle **InfluxDB** (Experten-Option): Die Integration kann die Messwerte direkt aus der Datenbank der Enpal Box lesen, unabhängig von der Weboberfläche. Dafür wird ein Zugriffstoken benötigt, den Enpal auf Anfrage über den Chatbot in der Enpal App mitteilt. Details im Abschnitt [Datenquellen](#-datenquellen-enpal-api-websocket-html-oder-influxdb).

Außerdem funktioniert der Inverter-System-Status jetzt auch auf **Sungrow-Anlagen**. Sungrow liefert das Status-Bitfeld unter einem anderen Datenpunkt als Huawei, deshalb blieben die Status-Sensoren dort "nicht verfügbar" (Issue #180). Die Erkennung hängt jetzt am Inhalt statt am Datenpunkt-Namen, und die einzelnen Status-Bits werden herstellerspezifisch beschriftet (z. B. `sensor.inverter_system_state_pv_power_generated`).

Details in den [Release Notes 3.2.0](docs/RELEASE_NOTES_3.2.0.md).

### Aus Version 3.1.2

Bugfixes für Firmware **Solar Rel. 8.51.1**: Der Wallbox-Status wird wieder erkannt (die Box liefert ihn jetzt als "Connector Charging" statt "Status Charging"), die Warnungs-Flut "No suitable DC power sensor found" auf FoxESS-Systemen ist behoben und `sensor.inverter_system_state` liefert wieder einen Wert.

Details in den [Release Notes 3.1.2](docs/RELEASE_NOTES_3.1.2.md).

### Aus Version 3.1.1

Steht die Integration fest auf dem HTML-Modus und die Enpal Box wird auf Firmware **8.51** aktualisiert, liefert die Box über HTTP keine Gerätedaten mehr. Bisher standen dann fast alle Entitäten auf "nicht verfügbar", ohne Hinweis auf die Ursache. Die Integration erkennt diese Situation jetzt und zeigt eine Reparatur-Meldung in Home Assistant. Ein Klick stellt den Datenquellen-Modus auf WebSocket um.

Details in den [Release Notes 3.1.1](docs/RELEASE_NOTES_3.1.1.md).

### Aus Version 3.1.0

Version 3.1.0 stellt die volle Funktion auf Firmware **Solar Rel. 8.51** wieder her und macht die Integration robuster gegen künftige Umbauten durch Enpal.

- **Firmware 8.51 wird unterstützt:** Die umgebaute Datenseite der Box wird vollständig gelesen, inklusive der standardmäßig ausgeblendeten Werte (Batterie-Ladestand, Batterietemperatur, Batteriespannung).
- **Gruppenauswahl blendet nur noch aus:** Alle Gerätegruppen werden immer gelesen. Abgewählte Gruppen erzeugen deaktivierte Entities. Neue Gruppen sind automatisch aktiv.
- **Neue Gerätegruppe "ControlBox":** EEBUS- und Smart-Meter-Gateway-Werte neuerer Anlagen (z. B. FoxESS).
- **Unbekannte Sensoren gehen nicht mehr verloren:** Keys ohne Gruppenzuordnung landen unter "Uncategorized".
- **Über 115 neue Sensor-Zuordnungen** für Huawei- und FoxESS-Anlagen.

Details in den [Release Notes 3.1.0](docs/RELEASE_NOTES_3.1.0.md).

### Aus Version 3.0.0

- **WebSocket-Modus (Echtzeit):** Sensor-Werte werden sofort aktualisiert statt nur im Intervall. Setzt Firmware **8.50** voraus.
- **Native Wallbox-Steuerung ohne Add-on:** Im WebSocket-Modus steuert die Integration die Wallbox direkt. Das separate Add-on bzw. die Wallbox App wird nicht mehr benötigt.
- **Inkrementelles RenderBatch-Parsing:** Senkt die CPU-Last der Enpal Box, weil bei jeder Änderung nur die geänderten Sensoren aktualisiert werden statt der ganzen Seite.
- **Dynamische Sensoren zur Laufzeit:** Neue Datenpunkte legt die Integration automatisch an. Werte bleiben über einen Neustart erhalten.
- **Zuverlässigere Wallbox-Status-Erkennung:** Erkennt mehrere Namensvarianten des Status-Sensors. Bei unbekanntem Namen führt eine Reparatur-Meldung durch die manuelle Auswahl.

Details in den [Release Notes 3.0.0](docs/RELEASE_NOTES_3.0.0.md).

> **Hinweis zur Firmware:** Der WebSocket-Modus, die native Wallbox-Steuerung und das RenderBatch-Parsing setzen die Enpal-Firmware **Solar Rel. 8.50** oder höher voraus. Auf älteren Firmware-Ständen läuft weiterhin der HTML-Polling-Modus (Legacy), ohne die neuen Echtzeit- und Wallbox-Funktionen.

> **Hinweis zu fehlenden Sensoren:** Enpal ändert mit Firmware-Updates gelegentlich die verfügbaren Datenpunkte. Die Integration kann das nicht ändern. Dauerhaft entfallene Entitäten kannst du in Home Assistant gefahrlos löschen.

---

## ✨ Features

- **Lokale Kommunikation:** Keine Cloud-Anbindung erforderlich, alle Daten werden lokal im Netzwerk abgerufen.
- **Vier Datenquellen:** die offizielle Enpal API (Beta, neue Firmware), der WebSocket-Echtzeitmodus (Firmware 8.50 und 8.51), HTML-Polling (Legacy) oder InfluxDB als Experten-Option. Auto-detect wählt die beste verfügbare, die Enpal API zuerst.
- **Eigene Geräte pro Komponente:** Wechselrichter, Batterie, Wallbox, Wärmepumpe und Stromsensor sind eigene Geräte und lassen sich unterschiedlichen Bereichen zuordnen.
- **Umfangreiche Sensoren:** Über 100 Datenpunkte für PV-Anlage, Batterie, Inverter, Wallbox und Wärmepumpe.
- **Flexible Sensor-Gruppen:** Wählbare Kategorien (Battery, Inverter, Wallbox, Heatpump, ControlBox und weitere). Abgewählte Gruppen erzeugen deaktivierte Entities, neue Gruppen sind automatisch aktiv.
- **Auto-Discovery:** Automatische Erkennung der Enpal Box im lokalen Netzwerk.
- **Energy Dashboard:** Volle Unterstützung für das Home Assistant Energy Dashboard.
- **Wallbox-Steuerung:** Nativ im WebSocket-Modus oder über separates Add-on im HTML-Modus.
- **Reparatur-Flow:** Geführte Auswahl des Wallbox-Status-Sensors, falls die automatische Erkennung fehlschlägt.
- **UI-Konfiguration:** Vollständige Einrichtung über die Home Assistant Oberfläche.
- **Mehrsprachig:** Deutsche und englische Übersetzungen.

---

## 📊 Unterstützte Geräte & Sensoren

### Geräte und Bereiche

Die Integration legt in Home Assistant mehrere Geräte an. Die Komponenten hängen als "Verbunden über Enpal Box" am Hauptgerät:

| Gerät | Sensor-Gruppen |
|---|---|
| **Enpal Box** | Site Data, IoTEdgeDevice, ControlBox |
| **Wechselrichter** | Inverter (inkl. der berechneten DC-Energiezähler) |
| **Batterie** | Battery |
| **Wallbox** | Wallbox (inkl. Schalter, Buttons und Modus-Auswahl) |
| **Wärmepumpe** | Heatpump |
| **Stromsensor** | PowerSensor |

Geräte entstehen nur für Komponenten, für die die Box Daten liefert. Ein neues Gerät übernimmt beim ersten Anlegen einmalig den Bereich der Enpal Box. Danach kannst du jedem Gerät unter **Einstellungen** → **Geräte & Dienste** → **Geräte** einen eigenen Bereich zuweisen.

### Solaranlage & Inverter
- **Leistung**: DC-Strings, AC-Phasen, Gesamtleistung
- **Energie**: Tagesertrag, Gesamtertrag, Netzeinspeisung/-bezug
- **Elektrik**: Spannung, Strom, Frequenz pro Phase
- **Status**: Betriebszustand, Systemstatus, Alarme

### Batterie
- **Ladestand**: Prozent und absolute Werte (kWh)
- **Leistung**: Lade-/Entladeleistung, Max-Werte
- **Elektrik**: Spannung, Strom pro Batterie-Unit
- **Status**: Betriebsmodus, Zwangsladung/-entladung

### Wallbox
- **Laden**: Ladestand, Leistung, Gesamtenergie
- **Elektrik**: Spannung, Strom pro Phase, Phasenanzahl
- **Steuerung**: Lademodus (Eco, Solar, Full, Smart), Start und Stop
- **Status**: Ladestatus, angebotene Leistung

### Wärmepumpe
- **Temperaturen**: Warmwasser, Außentemperatur
- **Energie**: Verbrauch (kWh), aktuelle Leistung (kW)
- **Status**: Betriebsmodus

### Enpal Box (System & IoT Edge Device)
- **System**: CPU-Last, Speichernutzung
- **Netzwerk**: LTE-Qualität, Datenverbrauch, Verbindungstyp
- **Diagnose**: Firmware-Version, Systemzustand

---

## 📋 Voraussetzungen

### ⚠️ Wichtig: Nur wenige Enpal Boxen der 1. Generation werden unterstützt!

Die Integration funktioniert **nur**, wenn die Enpal Box eine lokale Weboberfläche bereitstellt. Ob dies der Fall ist, lässt sich einfach testen:

1. IP-Adresse der Enpal Box im Router ermitteln (z.B. `192.168.178.178`)
2. Im Browser die URL `http://<ENPAL-IP>` aufrufen. Neuere Firmware zeigt eine Startseite "Smart Energy Manager", ältere Firmware die Seite `http://<ENPAL-IP>/deviceMessages`.
3. Wenn eine Webseite wie folgt angezeigt wird (hier die Seite "Device Messages"), ist die Integration kompatibel:

<p align="left">
  <img src="./images/enpal_box_webseite.png" alt="Enpal Box Webseite" width="600"/>
</p>

**Hinweis**: Ältere Enpal Boxen (1. Generation) stellen diese Weboberfläche nicht immer bereit und werden aktuell **nicht unterstützt**.

### Technische Anforderungen
- Home Assistant Core 2024.3.0 oder höher
- Enpal Box im selben Netzwerk wie Home Assistant
- DHCP-aktivierter Router (Enpal Box bezieht IP per DHCP)
- Für den WebSocket-Modus und die native Wallbox-Steuerung: Enpal-Firmware **Solar Rel. 8.50** oder höher

---

## 🔀 Datenquellen: Enpal API, WebSocket, HTML oder InfluxDB

Die Integration kennt drei Wege, um Daten von der Enpal Box zu lesen, dazu als Beta die neue Enpal API. Die Auswahl triffst du im Setup-Assistenten unter **Datenquelle**.

### WebSocket-Modus (Echtzeit, Firmware 8.50)
Die Integration nutzt die native Schnittstelle der Enpal Box. Das ist dieselbe Technik, die auch die Weboberfläche intern verwendet.

- Sensor-Werte werden sofort aktualisiert.
- Die Integration hängt nicht an der HTML-Struktur der Webseite.
- Die Wallbox wird nativ gesteuert, ohne Add-on.
- Inkrementelles RenderBatch-Parsing senkt die CPU-Last der Box.

### HTML-Polling-Modus (Legacy)
Die Integration ruft im eingestellten Intervall die Seite `http://<ENPAL-IP>/deviceMessages` ab und liest die Tabellen aus.

- Funktioniert auch auf Boxen ohne WebSocket-Unterstützung.
- Die Wallbox-Steuerung läuft über ein separates Add-on bzw. die Wallbox App.

### InfluxDB-Modus (Experten-Option, Token erforderlich)
Auf der Enpal Box läuft eine InfluxDB, in die die Box ihre Messwerte schreibt. Die Integration kann die Werte im eingestellten Intervall direkt aus dieser Datenbank lesen.

- Unabhängig von der Weboberfläche der Box. Firmware-Umbauten an der Webseite betreffen diesen Modus nicht.
- Gleiche Entity-IDs wie im WebSocket-Modus. Ein Wechsel der Datenquelle erzeugt keine neuen Entitäten.
- Die Wallbox wird wie im WebSocket-Modus nativ gesteuert, ohne Add-on.
- Einschränkung: Die Datenbank enthält nur Zahlenwerte. Textsensoren wie Seriennummern fehlen, der Wallbox-Status kommt weiterhin über die Weboberfläche.

**So bekommst du den Zugriffstoken:** Öffne ein Ticket über den **Enpal Chatbot in der Enpal App** und frage den InfluxDB-Zugriffstoken und die Organisation für deine Box an. Die Organisation ist in der Regel `enpal`, der Bucket heißt `solar`. Beide Werte sind im Setup bereits vorbelegt.

**Einrichtung:** Wähle im Setup oder in den Optionen die Datenquelle "InfluxDB". Nach dem Speichern erscheinen die Eingabefelder für Token, Organisation und Bucket. Die Integration prüft die Verbindung beim Speichern.

### Enpal API (Beta)
Enpal stellt eine offizielle lokale Schnittstelle bereit. Sie ist verschlüsselt und mit einem Schlüssel (PSK) geschützt, den die Enpal Box selbst erzeugt. **Voraussetzung ist eine Firmware der Enpal Box, die die Schnittstelle bereits anbietet.** Ältere Firmware meldet im Setup "Die Enpal Box bietet die Enpal API nicht an".

- Messwerte kommen per Push, etwa alle 5 Sekunden, ohne Webseiten-Parsing.
- Gleiche Entity-IDs wie im WebSocket-Modus (Firmware 8.51). Historie, Statistiken und Automationen bleiben erhalten.
- Fehlt ein Messwert an der Box, wird die Entität `unavailable` statt einen Ersatzwert (z. B. 0) zu melden.
- Die Wallbox (Start, Stopp, Lademodus) wird über dieselbe Verbindung gesteuert. Fehler der Box erscheinen als Meldung in der Oberfläche.

**Schlüssel einrichten:** Wähle im Setup oder in den Optionen die Datenquelle "Enpal API (Beta)". Danach gibt es zwei Wege:

1. **Neuen Schlüssel von der Box holen:** Die Box gibt einen neuen Schlüssel nur kurz nach einer Stromunterbrechung heraus. Schalte die Enpal Box über ihre eingebaute Sicherung aus, warte 5 bis 10 Minuten, schalte sie wieder ein und fahre innerhalb von 10 Minuten im Assistenten fort. Der Assistent zeigt die verbleibende Zeit an.
2. **Vorhandenen Schlüssel eingeben:** Wenn ein anderes Programm (z. B. evcc oder ioBroker) die Schnittstelle schon nutzt, kannst du dessen Schlüssel (64 Hex-Zeichen) übernehmen.

> ⚠️ Es gibt nur **einen** Schlüssel für alle Programme. Jeder neu angeforderte oder erneuerte Schlüssel macht den bisherigen ungültig. Andere Programme brauchen dann den neuen Schlüssel. Die Integration zeigt einen neuen Schlüssel deshalb einmal an. Danach steht er nirgends mehr im Klartext, auch nicht im Log oder in der Diagnose.
>
> Beim Erneuern bleibt der bisherige Schlüssel gültig, bis sich ein Programm mit dem neuen verbunden hat (höchstens 24 Stunden). Geht die Antwort der Box unterwegs verloren, ist die Integration also nicht ausgesperrt. Da sie sich sofort mit dem neuen Schlüssel verbindet, gilt der alte in der Praxis direkt danach nicht mehr.

Lehnt die Box den Schlüssel später ab (z. B. weil ein anderes Programm ihn erneuert hat), meldet Home Assistant "Neu-Authentifizierung erforderlich" und führt durch die Einrichtung. Die Box meldet einen abgelehnten Schlüssel ausdrücklich (bei Firmware mit der ersten Fassung der Schnittstelle schließt die Integration darauf aus dem Verbindungsabbruch). Netzwerkprobleme oder ein Neustart der Box lösen deshalb keine Neu-Authentifizierung aus, die Integration verbindet sich dann einfach neu.

Die Box erlaubt höchstens 8 gleichzeitige Verbindungen, auch kurze Abfragen von Skripten zählen mit. Ist das Limit erreicht, steht das im Log, und die Integration versucht es später erneut. In den Optionen kann der Schlüssel neu eingerichtet oder erneuert werden.

### Auswahl der Datenquelle
- **Auto-detect (empfohlen):** Prüft zuerst, ob die Box die Enpal API anbietet, und führt dann durch die Einrichtung des Schlüssels. Sonst wird WebSocket gewählt, im Zweifel HTML-Polling. InfluxDB wird nie automatisch gewählt.
- **Enpal API (offiziell, Beta):** Offizielle lokale Schnittstelle von Enpal. Erfordert eine passende Firmware und einen Schlüssel (siehe oben).
- **WebSocket (inoffiziell):** Erzwingt die WebSocket-Verbindung.
- **InfluxDB (inoffiziell, Experte):** Liest direkt aus der Datenbank der Box. Erfordert den Zugriffstoken von Enpal.
- **HTML-Polling (Legacy):** Erzwingt die bisherige Methode.

Bietet die Box die Enpal API an, während eine andere Datenquelle eingestellt ist, erscheint unter **Einstellungen → Reparaturen** der Hinweis "Enpal API verfügbar". Er führt durch die Einrichtung des Schlüssels und stellt die Datenquelle um. Wer bei der bisherigen Datenquelle bleiben will, kann den Hinweis ignorieren. Die Integration prüft das beim Start und danach alle 6 Stunden.

Mit der Enpal API wird das alte Wallbox Add-on (die "App") nicht mehr unterstützt und nicht mehr gebraucht. Antwortet es noch, erscheint unter Reparaturen ein Hinweis, es zu deinstallieren.

---

## 📦 Installation

### 🎯 Empfohlene Methode: HACS

Die Integration ist offiziell in HACS gelistet.

#### Schritt 1: Integration über HACS herunterladen

1. **HACS öffnen** über die Seitenleiste in Home Assistant
2. Im **Suchfeld** nach `Enpal Solar` suchen
3. Integration auswählen und auf **Herunterladen** klicken
4. **Home Assistant neu starten**

[![Direkt in HACS öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=derolli1976&repository=enpal&category=integration)

#### Schritt 2: Integration einrichten

**Wichtig**: Die Integration muss erst über HACS heruntergeladen werden (Schritt 1), bevor sie unter "Geräte & Dienste" hinzugefügt werden kann.

1. **Einstellungen** → **Geräte & Dienste** öffnen
2. Unten rechts auf **+ Integration hinzufügen** klicken
3. Nach `Enpal Solar` suchen und auswählen
4. Setup-Assistent folgen (siehe [Konfiguration](#-konfiguration))

[![Integration hinzufügen](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=enpal_webparser)

### 🛠️ Manuelle Installation

<details>
<summary>Klicken für manuelle Installationsanleitung</summary>

1. [Neueste Release](https://github.com/derolli1976/enpal/releases/latest) herunterladen
2. Den Ordner `custom_components/enpal_webparser/` in das Home Assistant `custom_components` Verzeichnis kopieren
   - Pfad: `/config/custom_components/enpal_webparser/`
   - Bei Hass.io: SAMBA verwenden
   - Bei Supervised: Eventuell unter `/usr/share/hassio/homeassistant/`
3. Home Assistant neu starten
4. Zur Integration hinzufügen (siehe [Konfiguration](#-konfiguration))

</details>

---

## ⚙️ Konfiguration

### Ersteinrichtung

1. **Einstellungen** → **Geräte & Dienste** öffnen
2. Unten rechts auf **+ Integration hinzufügen** klicken
3. Nach `Enpal Solar` suchen und auswählen

[![Integration hinzufügen](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=enpal_webparser)

### Setup-Assistent

Der Setup-Assistent führt durch folgende Schritte:

#### Schritt 1: Methode wählen
- **Auto-Discovery**: Automatische Suche der Enpal Box im Netzwerk (empfohlen)
- **Manuelle Eingabe**: URL manuell eingeben, falls Auto-Discovery fehlschlägt

#### Schritt 2: URL & Verbindung
- Bei Auto-Discovery: Gefundene Enpal Box auswählen
- Bei manueller Eingabe: IP-Adresse oder URL der Box eingeben (z.B. `http://192.168.178.178`)
- Die Verbindung wird automatisch getestet

#### Schritt 3: Sensoren und Datenquelle konfigurieren
- **Datenquelle**: Auto-detect, Enpal API, WebSocket, InfluxDB oder HTML-Polling (siehe [Datenquellen](#-datenquellen-enpal-api-websocket-html-oder-influxdb))
- **Aktualisierungsintervall**: Empfohlen 60 Sekunden (Minimum 10 Sekunden). Im WebSocket-Modus steuert dieses Intervall den Vollabgleich im Hintergrund.
- **Sensor-Gruppen**: Auswahl der gewünschten Kategorien
  - `Battery` - Batterie-Sensoren
  - `Inverter` - Wechselrichter-Sensoren
  - `Wallbox` - Wallbox-Sensoren (falls vorhanden)
  - `Heatpump` - Wärmepumpen-Sensoren (falls vorhanden)
  - `Site Data` - Standort- und Verbrauchsdaten
  - `IoTEdgeDevice` - System-Sensoren
  - `PowerSensor` - Stromsensor-Daten
  - `ControlBox` - EEBUS- und Smart-Meter-Gateway-Werte (neuere Anlagen)
- **Wallbox-Steuerung**: Bei Bedarf aktivieren (siehe [Wallbox-Steuerung](#-wallbox-steuerung-optional))

### Sensor-Gruppen nachträglich anpassen

Sensor-Gruppen können jederzeit geändert werden:

1. **Einstellungen** → **Geräte & Dienste** öffnen
2. Bei der Enpal Integration auf das **Zahnrad** (Konfigurieren) klicken
3. **Weiter** klicken bis zur Sensor-Gruppen-Auswahl
4. Gewünschte Gruppen an-/abwählen
5. Mit **Senden** bestätigen

**Hinweis**: Nicht ausgewählte Sensor-Gruppen werden als deaktivierte Entitäten angelegt und können bei Bedarf später manuell aktiviert werden.

---

## 🚗 Wallbox-Steuerung (Optional)

Die Wallbox-Steuerung aktivierst du in den Integrationseinstellungen. Wie die Steuerung kommuniziert, hängt von der gewählten Datenquelle ab.

### WebSocket-Modus (Firmware 8.50): native Steuerung ohne Add-on

Im WebSocket-Modus steuert die Integration die Wallbox direkt. Das separate Wallbox Add-on bzw. die Wallbox App wird nicht mehr benötigt.

> **Wichtig:** Stoppe das alte Wallbox Add-on bzw. die Wallbox App im WebSocket-Modus. Sonst kommt es zu doppelten Steuerbefehlen.

Unterstützte Funktionen:
- Lademodus umschalten: Eco, Solar, Full, Smart
- Laden starten und stoppen
- Status-Sensoren: aktueller Modus, Ladestatus, Leistung

### HTML-Polling-Modus (Legacy): Steuerung über Add-on

Im HTML-Modus wird für die Wallbox-Steuerung ein separates Add-on benötigt, das die Kommunikation mit der Wallbox-Hardware übernimmt. Seit 2026.2 stellt Home Assistant dies als eigene "App" bereit.

#### Installation des Add-ons / der App

1. **Add-on / App Store** in Home Assistant öffnen (Einstellungen → Apps)
2. **Drei-Punkte-Menü** (oben rechts) → **Repositories**
3. Repository-URL hinzufügen:
   ```
   https://github.com/derolli1976/enpal-wallbox-addon
   ```
4. **Enpal Wallbox Control** Add-on / App installieren
5. Add-on / App starten
6. In der Enpal Integration die **Wallbox-Steuerung** aktivieren (siehe [Konfiguration](#-konfiguration))

📚 [Vollständige Wallbox Add-on / App Dokumentation](https://github.com/derolli1976/enpal-wallbox-addon)

---

## 🔧 Fehlerbehebung

### Häufige Probleme

<details>
<summary><b>Auto-Discovery findet keine Enpal Box</b></summary>

**Ursachen**:
- Enpal Box in anderem Subnetz
- Firewall blockiert Multicast-Traffic
- Docker/VM mit NAT statt Bridge-Modus

**Lösungen**:
1. Manuelle Eingabe der URL verwenden
2. IP-Adresse der Enpal Box im Router ermitteln
3. Bei Docker: `--network host` verwenden
4. Bei VM: Bridge-Netzwerk statt NAT konfigurieren

</details>

<details>
<summary><b>Sensoren zeigen keine Werte an</b></summary>

**Lösungen**:
1. Prüfen ob Sensor-Gruppe aktiviert ist
2. Enpal Box und Home Assistant neu starten
3. Logs prüfen: **Einstellungen** → **System** → **Protokolle** (nach `[Enpal]` filtern)
4. URL im Browser öffnen und prüfen ob Daten vorhanden sind

</details>

<details>
<summary><b>Sensoren nach Enpal-Update verschwunden</b></summary>

Enpal aktualisiert gelegentlich die Firmware, was zu temporär fehlenden Sensoren führen kann.

**Lösungen**:
1. Enpal Box neu starten (Hauptschalter aus/an)
2. Home Assistant neu starten
3. 1-2 Tage warten (Sensoren tauchen oft von selbst wieder auf)
4. Im Forum nach ähnlichen Problemen suchen

**Hinweis**: Die Integration kann nur Daten anzeigen, die die Enpal Box bereitstellt. Bei Firmware-Updates können sich verfügbare Datenpunkte ändern.

> ⚠️ **Seit Firmware 8.50 stellt Enpal einige Sensoren nicht mehr bereit.**
> Die Integration kann das nicht ändern. Fehlende Werte kommen daher, dass die Enpal Box sie nicht mehr liefert. Die dauerhaft nicht mehr verfügbaren Sensoren kannst du in Home Assistant gefahrlos löschen (über **Einstellungen → Geräte & Dienste → Entitäten** die jeweilige Entität auswählen und entfernen). Liefert Enpal einen Sensor später wieder, legt die Integration ihn automatisch neu an.

</details>

<details>
<summary><b>Wallbox-Steuerung funktioniert nicht</b></summary>

**Prüfungen im Modus Enpal API oder WebSocket:**
1. Datenquelle auf Enpal API oder WebSocket?
2. Wallbox-Steuerung in der Integration aktiviert?
3. Altes Wallbox Add-on bzw. die App gestoppt? Doppelte Steuerung führt zu Konflikten.
4. Sensor `sensor.wallbox_status` vorhanden und aktualisiert?

**Prüfungen im HTML-Modus:**
1. Wallbox Add-on bzw. App installiert und gestartet?
2. Wallbox-Steuerung in der Integration aktiviert?
3. Add-on bzw. App Logs prüfen: **Einstellungen** → **Add-ons** / **Apps** → **Enpal Wallbox Control** → **Protokoll**
4. Sensor `sensor.wallbox_status` vorhanden und aktualisiert?

> ℹ️ **Wallbox-Status bleibt `unknown`:**
> Je nach Firmware liefert die Enpal Box den Status-Sensor unter verschiedenen Namen. Findet die Integration bei aktiver Wallbox-Steuerung keinen passenden Status-Sensor, legt sie eine Reparatur-Meldung an (**Einstellungen → System → Reparaturen**). Über **Beheben** wählst du den richtigen Sensor aus. Danach lädt die Integration neu und der Status wird angezeigt.

</details>

### Debug-Logs aktivieren

Bei Problemen Debug-Logs in `configuration.yaml` aktivieren:

```yaml
logger:
  default: warning
  logs:
    custom_components.enpal_webparser: debug
```

Danach Home Assistant neu starten und Logs unter **Einstellungen** → **System** → **Protokolle** prüfen (nach `[Enpal]` filtern).

---

## 🌟 Energy Dashboard Integration

Die Integration ist vollständig mit dem Home Assistant Energy Dashboard kompatibel.

### Empfohlene Sensoren für Energy Dashboard

**Netzverbrauch**:
- `sensor.inverter_grid_import_power_total_calculated` (Bezug vom Netz)

**Einspeisung**:
- `sensor.inverter_power_grid_export_calculated` (Einspeisung ins Netz)

**Solaranlage**:
- `sensor.inverter_energy_produced_total_dc` (Täglicher Ertrag)
- `sensor.inverter_energy_production_total_lifetime` (Gesamtertrag)

**Batterie**:
- `sensor.inverter_energy_battery_charge_lifetime` (Batterieladung)
- `sensor.inverter_energy_battery_discharge_lifetime` (Batterieentladung)

**Wärmepumpe** (falls vorhanden):
- `sensor.heatpump_energy_consumption_total_lifetime` (Gesamtverbrauch)

---

## 📝 Bekannte Einschränkungen

- **Nur 1. Generation Enpal Boxen** mit lokaler Weboberfläche werden unterstützt.
- **Firmware 8.50 für neue Funktionen**: WebSocket-Echtzeitmodus, native Wallbox-Steuerung und das inkrementelle RenderBatch-Parsing setzen Firmware **8.50** voraus. Ältere Stände nutzen den HTML-Polling-Modus.
- **Sensor-Unterschiede zwischen den Modi**: Im WebSocket-Modus stehen teilweise andere Sensoren zur Verfügung als im HTML-Modus. Siehe [Sensor-Vergleich](docs/SENSOR_COMPARISON.md).
- **Mehrdeutige Sensoren**: Sensoren mit gleichem Namen in mehreren Gruppen aktualisieren im WebSocket-Modus erst im Vollabgleich-Intervall statt in Echtzeit.
- **Firmware-Abhängigkeit**: Verfügbare Sensoren können sich durch Enpal-Firmware-Updates ändern.
- **Keine Cloud-Integration**: Die Integration kommuniziert nur lokal, keine Anbindung an die Enpal-Cloud.

---

## 🙏 Mitwirken & Support

### Feedback & Bugs
- **Issues**: [GitHub Issues](https://github.com/derolli1976/enpal/issues)
- **Diskussionen**: [GitHub Discussions](https://github.com/derolli1976/enpal/discussions)

### Beitragen
Pull Requests sind willkommen! Bitte vorher ein Issue öffnen, um Änderungen zu besprechen.

### Kaffee spendieren
Wenn die Integration hilfreich ist:

<a href="https://buymeacoffee.com/derolli1976" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/default-orange.png" alt="Buy Me A Coffee" height="41" width="174"></a>

---

## ⚖️ Rechtliches & Haftungsausschluss

> **Dies ist keine offizielle Integration von Enpal.**
>
> Dieses Projekt steht in **keinerlei Verbindung zur Enpal B.V.** und ist eine **inoffizielle, privat entwickelte Erweiterung**. Die Integration basiert ausschließlich auf lokal im Netzwerk bereitgestellten Daten.
>
> Die Nutzung erfolgt auf **eigene Verantwortung**. Die Funktionalität kann durch Änderungen an der Firmware oder Weboberfläche der Enpal-Anlage jederzeit eingeschränkt oder unterbrochen werden.
>
> Weder der Autor noch Mitwirkende übernehmen Haftung für Schäden, Datenverlust oder Fehlfunktionen.

---

## 📄 Lizenz

MIT License - siehe [LICENSE](LICENSE) Datei für Details.

---

**Getestet mit**: Enpal Firmware Solar Rel. 8.50 und 8.51 (Huawei- und FoxESS-Anlagen)

