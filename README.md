<p align="center">
  <img src="https://raw.githubusercontent.com/derolli1976/enpal/main/brands/enpal_webparser/logo.png" alt="Enpal Solar Logo" width="250"/>
</p>

# Enpal Solar für Home Assistant

[![marketplace_badge](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://github.com/hacs/integration)
[![Marketplace installs](https://img.shields.io/badge/dynamic/json?color=41BDF5&logo=home-assistant&label=integration%20usage&suffix=%20installs&cacheSeconds=15600&url=https://analytics.home-assistant.io/custom_integrations.json&query=$.enpal_webparser.total)](https://github.com/derolli1976/enpal)
[![GitHub release](https://img.shields.io/github/release/derolli1976/enpal.svg)](https://github.com/derolli1976/enpal/releases)
[![Pytest](https://github.com/derolli1976/enpal/actions/workflows/tests.yaml/badge.svg)](https://github.com/derolli1976/enpal/actions/workflows/tests.yaml)
[![CodeQL](https://github.com/derolli1976/enpal/actions/workflows/codeql.yaml/badge.svg)](https://github.com/derolli1976/enpal/actions/workflows/codeql.yaml)
[![Bandit](https://github.com/derolli1976/enpal/actions/workflows/bandit.yaml/badge.svg)](https://github.com/derolli1976/enpal/actions/workflows/bandit.yaml)
![Enpal_version](https://img.shields.io/badge/tested%20with%20enpal%20firmware-Smart%20Energy%20Manager%208.53.2-blue)

[![hacs_install](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=derolli1976&repository=enpal&category=integration)

<a href="https://buymeacoffee.com/derolli1976" target="_blank"><img src="https://cdn.buymeacoffee.com/buttons/default-orange.png" alt="Buy Me A Coffee" height="41" width="174"></a>

Eine Home Assistant Integration für Enpal Solaranlagen. Sie liest die Daten lokal von der Enpal Box, ohne Cloud, und stellt über 100 Sensoren für Solaranlage, Batterie, Wallbox und Wärmepumpe bereit.

> 🆕 **Enpal API:** Enpal bringt eine offizielle lokale Schnittstelle auf die Enpal Box. Die Integration unterstützt sie bereits. Die passende Firmware kommt in der nächsten Zeit nach und nach auf die Boxen. Du musst nichts tun: Sobald deine Box sie anbietet, führt dich ein Hinweis unter **Einstellungen → Reparaturen** durch die Umstellung. Entitäten, Historie und Energy Dashboard bleiben erhalten.

---

## ✨ Funktionen

- **Lokal:** Alle Daten kommen direkt von der Enpal Box in deinem Netzwerk.
- **Geräte:** Enpal Box, Wechselrichter, Batterie, Wallbox, Wärmepumpe und Stromsensor erscheinen als eigene Geräte und lassen sich Bereichen zuordnen. Die Entitäten heißen nach ihrem Gerät, etwa "Wechselrichter Power DC Total" mit der Entity-ID `sensor.inverter_power_dc_total`.
- **Sensoren:** Leistung, Energie, Ladestand, Temperaturen und Status der Anlage.
- **Energy Dashboard:** Alle nötigen Energiezähler sind vorhanden.
- **Wallbox-Steuerung:** Lademodus (Eco, Solar, Full, Smart), Laden starten und stoppen.
- **Einrichtung über die Oberfläche:** Die Integration findet die Box im Netzwerk und wählt die passende Datenquelle selbst.

---

## 📋 Voraussetzungen

- Home Assistant 2026.10.0 oder neuer
- Enpal Box im selben Netzwerk wie Home Assistant
- Die Box muss lokal erreichbar sein. Zum Prüfen `http://<IP-der-Enpal-Box>` im Browser öffnen. Erscheint eine Seite der Box ("Smart Energy Manager" oder "Device Messages"), passt alles. Boxen mit Enpal API funktionieren auch ohne diese Seite.

---

## 📦 Installation

1. Unter **Einstellungen → Marketplace** nach **Enpal Solar** suchen, herunterladen und Home Assistant neu starten. Ab Home Assistant 2026.11 ist der Marketplace bereits enthalten, eine separate Installation ist nicht nötig. In älteren Versionen heißt er noch HACS und muss vorher installiert werden.

   [![Im Marketplace öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=derolli1976&repository=enpal&category=integration)

2. Unter **Einstellungen → Geräte & Dienste → Integration hinzufügen** nach **Enpal Solar** suchen.

   [![Integration hinzufügen](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=enpal_webparser)

3. Dem Assistenten folgen. "Automatisch erkennen" sucht die Box und wählt die Datenquelle.

Pro Home Assistant lässt sich eine Enpal Box einrichten. Die Datenquelle kannst du später über das Zahnrad der Integration ändern. Wechselrichter, Batterie, Wallbox, Wärmepumpe und Stromsensor erscheinen als eigene Geräte. Brauchst du die Werte eines Geräts nicht, deaktivierst du das Gerät oder einzelne Entitäten direkt in Home Assistant.

---

## 🔀 Datenquellen

| Datenquelle | |
|---|---|
| **Enpal API** (empfohlen) | Offizielle Schnittstelle von Enpal. Braucht eine neue Firmware, die Enpal gerade verteilt. |
| **WebSocket** | Echtzeit über die Weboberfläche der Box (Firmware 8.50 und neuer). |
| **InfluxDB** | Für Experten. Braucht einen Zugriffstoken, den du über den Chatbot in der Enpal App anfragst. |
| **HTML** | Legacy für ältere Firmware. |

"Automatisch erkennen" wählt die Enpal API, wenn die Box sie anbietet, sonst WebSocket oder HTML.

### Enpal API einrichten

Die Enpal API braucht einen Schlüssel der Box. Der Assistent bietet zwei Wege an:

1. **Neuen Schlüssel holen:** Enpal Box über ihre Sicherung 5 bis 10 Minuten ausschalten, wieder einschalten und innerhalb von 10 Minuten im Assistenten weitermachen.
2. **Vorhandenen Schlüssel eingeben**, wenn z. B. evcc oder ioBroker die Enpal API schon nutzt.

> ⚠️ Es gibt nur **einen** Schlüssel für alle Programme. Ein neuer Schlüssel macht den bisherigen ungültig, evcc, ioBroker und Co. brauchen dann ebenfalls den neuen.

---

## 🚗 Wallbox-Steuerung

Meldet die Box eine Wallbox, richtet die Integration die Steuerung selbst ein: Schalter zum Laden, Auswahl des Lademodus und Buttons. Mit der Enpal API läuft die Steuerung über deren Verbindung, sonst über die Wallbox-Seite der Box. Dafür braucht die Box Firmware 8.50 oder neuer. Brauchst du die Steuerung nicht, deaktivierst du die Entitäten in Home Assistant.

Das alte [Enpal Wallbox Add-on](https://github.com/derolli1976/enpal-wallbox-addon) wird nicht mehr genutzt. Läuft es noch, erinnert dich ein Hinweis unter Reparaturen ans Deinstallieren.

---

## 🌟 Energy Dashboard

| Eintrag | Sensor |
|---|---|
| Netzbezug | `sensor.inverter_energy_grid_import_lifetime` |
| Netzeinspeisung | `sensor.inverter_energy_grid_export_lifetime` |
| Solarproduktion | `sensor.inverter_energy_production_total_lifetime` |
| Batterie laden | `sensor.battery_energy_charge_lifetime` |
| Batterie entladen | `sensor.battery_energy_discharge_lifetime` |
| Wärmepumpe | `sensor.heatpump_energy_consumption_total_lifetime` |

Mit WebSocket oder HTML auf einer Firmware vor 8.53 heißen die Batteriezähler `sensor.inverter_energy_battery_charge_lifetime` und `sensor.inverter_energy_battery_discharge_lifetime`.

---

## 🔧 Hilfe bei Problemen

- **Box wird nicht gefunden:** IP-Adresse der Box im Router nachsehen und manuell eingeben. Home Assistant und Box müssen im selben Netz sein (bei Docker `--network host`).
- **Sensoren fehlen nach einem Enpal-Update:** Welche Werte die Box liefert, bestimmt Enpal. Dauerhaft fehlende Entitäten kannst du gefahrlos löschen. Kommt ein Wert zurück, legt die Integration ihn neu an.
- **Hinweise unter Reparaturen:** Die Integration meldet dort, wenn etwas zu tun ist, z. B. die Umstellung auf die Enpal API oder ein abgelehnter Schlüssel. Der Hinweis führt dich durch die Lösung.
- **Debug-Log:** Füge in `configuration.yaml` Folgendes hinzu und hänge das Log an dein Issue an:

  ```yaml
  logger:
    logs:
      custom_components.enpal_webparser: debug
  ```

Fragen und Fehler: [GitHub Issues](https://github.com/derolli1976/enpal/issues). Was sich in welcher Version geändert hat, steht unter [Releases](https://github.com/derolli1976/enpal/releases).

---

## ❤️ Unterstützung

Wenn dir die Integration hilft, freue ich mich über eine Spende über den Button "Sponsor" oben auf der Projektseite oder über [Buy Me a Coffee](https://buymeacoffee.com/derolli1976).

---

## ⚖️ Haftungsausschluss

Dies ist **keine offizielle Integration von Enpal** und steht in keiner Verbindung zur Enpal B.V. Die Nutzung erfolgt auf eigene Verantwortung. Änderungen an der Firmware der Enpal Box können die Funktion jederzeit einschränken.

Lizenz: [MIT](LICENSE)
