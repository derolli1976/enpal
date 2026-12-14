# 3.4.0b13 - Beta: Enpal API als neue Datenquelle

Diese Beta unterstützt die neue offizielle lokale Schnittstelle von Enpal als Datenquelle **"Enpal API"**. Sie wird bald die Standardschnittstelle der Enpal Box. Deshalb kommt sie jetzt überall zuerst: bei der automatischen Erkennung, in der Auswahl der Datenquelle und mit einem Hinweis unter Reparaturen, sobald die Firmware sie anbietet. WebSocket-, HTML- und InfluxDB-Modus funktionieren weiter wie bisher. Die Release Notes fassen alle Änderungen seit 3.3.0 zusammen, auch die aus 3.4.0b1 bis 3.4.0b12.

> ⚠️ **Voraussetzung:** Die Enpal Box braucht eine Firmware, die die Schnittstelle bereits anbietet. Auf älterer Firmware bleibt alles beim Alten: Die automatische Erkennung wählt dann WebSocket oder HTML, und es erscheint kein Hinweis.

> ⚠️ **Neue Mindestversion: Home Assistant 2026.10.0.**

---

## 🆕 Neu in b13

Ergebnis des Code-Reviews, achter und letzter Teil:

- **Wallbox-Quellen bleiben erhalten:** Die Auswahl der Quelle für Lademodus und Status der Wallbox zeigte nur, was die Webseite der Box gerade auflistete. Mit Firmware 8.51 im WebSocket-Modus listet die Seite keine Wallbox-Werte, sonst fehlten sie, wenn die Box nicht erreichbar war. Eine selbst gewählte Quelle, etwa aus der Reparatur, ging dann beim Speichern der Optionen verloren. Jetzt zeigt die Auswahl in den Optionen und in der Reparatur die Wallbox-Werte, die die Integration von der Box bekommt, und die gespeicherte Quelle bleibt immer erhalten.
- **Robuster gegen fehlerhafte Daten der Box:** Eine kaputte oder ungewöhnlich aufgebaute Nachricht konnte im WebSocket-Modus Home Assistant lange beschäftigen oder die Verbindung beenden. Jetzt verwirft die Integration solche Nachrichten. Bei der Enpal API lehnt sie zu große Nachrichten ab, bevor sie sie zwischenspeichert.
- **Abgesicherte Prüfungen auf GitHub:** Die automatischen Prüfungen nutzen feste Versionen der GitHub Actions und nur die Rechte, die sie brauchen. An der Integration selbst ändert das nichts.

## 📦 Aus b12

Ergebnis des Code-Reviews, siebter Teil:

- **Neue Mindestversion: Home Assistant 2026.10.0.** Die Integration nutzt jetzt Funktionen neuerer Versionen von Home Assistant. Mit einer älteren Version bietet HACS das Update nicht an, deine installierte Version läuft weiter. Die bisher angegebene Mindestversion 2024.8 stimmte ohnehin nicht: Die Neu-Authentifizierung der Enpal API brauchte mindestens 2024.11.
- **Neu laden:** Nach geänderten Optionen lädt Home Assistant die Integration jetzt selbst neu. Nach einem neuen Schlüssel, einer Reparatur oder einer Neu-Authentifizierung lädt die Integration wie bisher einmal neu. Für dich ändert sich dabei nichts.
- **Aufgeräumt:** Code, den nur ältere Versionen von Home Assistant brauchten, ist entfernt.

## 📦 Aus b11

Ergebnis des Code-Reviews, sechster Teil:

- **Namen nach Home-Assistant-Standard:** Home Assistant setzt den Gerätenamen jetzt vor den Namen der Entität. Aus "Inverter: Power DC Total" wird "Wechselrichter Power DC Total", auf der Geräteseite steht nur "Power DC Total". Werte der Enpal Box selbst behalten ihre Gruppe im Namen, etwa "Enpal Box Site Data: Power Consumption Total". Schalter, Moduswahl, Buttons und Status der Wallbox und die beiden berechneten DC-Zähler haben jetzt übersetzte Namen auf Deutsch und Englisch. Bisher hießen die Buttons immer deutsch, Schalter und Moduswahl immer englisch.
- **Entity-IDs bleiben:** Bestehende Entity-IDs ändern sich nicht, auch selbst vergebene nicht. Neue Installationen bekommen dieselben IDs wie bisher, etwa `sensor.inverter_power_dc_total`, unabhängig von der Sprache. Historie, Statistiken, Energy Dashboard und Automationen laufen weiter. Hast du einer Entität selbst einen Namen gegeben, bleibt er.
- **Nur noch eine Enpal Box:** Pro Home Assistant lässt sich nur noch eine Box einrichten. Eine zweite hat nie funktioniert, ihre Entitäten kollidierten mit denen der ersten. Vorhandene Einträge bleiben unverändert.

## 📦 Aus b10

Ergebnis des Code-Reviews, fünfter Teil (Umbau ohne neue Funktionen):

- **Aufgeräumte Konfiguration:** Beim ersten Start entfernt die Integration einmalig die Optionen, die keine Wirkung mehr haben (Gruppenauswahl, HTTP-Timeout). Die Anpassung alter Einstellungen läuft jetzt als Migration von Home Assistant und nicht mehr bei jedem Start. Ein Wechsel zurück auf eine ältere Version bleibt möglich.
- **DC-Tageszähler:** Er meldet den Tagesbeginn jetzt so, wie die Statistik von Home Assistant ihn erwartet, und richtet sich nach der Zeitzone von Home Assistant statt nach der Systemuhr. Die beiden berechneten DC-Zähler werden nicht mehr unnötig alle 30 Sekunden abgefragt.
- **Entlastung:** Im HTML- und WebSocket-Modus wird die Seite der Box nicht mehr im Haupt-Thread von Home Assistant ausgewertet.
- **InfluxDB:** Ein einzelner ungültiger Messwert (NaN) in der Datenbank ließ den ganzen Abruf scheitern. Nach drei Intervallen wären alle Entitäten `unavailable` geworden. Jetzt wird nur dieser Wert übersprungen.
- **Umbau:** Die Code-Struktur ist aufgeräumt (eigene Module für den Coordinator und die Verbindungsschicht der Enpal API, doppelte Funktionen zusammengeführt). An Entity-IDs, Einheiten und Werten ändert sich nichts.

## 📦 Aus b9

Ergebnis des Code-Reviews, vierter Teil (Home-Assistant-Standards):

- **Umbenannte Entitäten:** Schalter, Moduswahl und Buttons der Wallbox, die Wallbox-Leistung und der Tageszähler der DC-Erzeugung fanden ihre Bezugs-Entitäten über feste Entity-IDs. Wer `sensor.wallbox_status`, `sensor.wallbox_lademodus` oder den DC-Gesamtzähler umbenannt hatte, bekam einen Schalter ohne Zustand, eine leere Moduswahl oder einen Tageszähler, der stehen blieb. Jetzt finden sie ihre Bezugs-Entitäten auch nach dem Umbenennen. Der Tageszähler geht außerdem mit der ersten Aktualisierung nach Mitternacht auf 0, nicht erst, wenn wieder erzeugt wird.
- **Diagnose:** Mit mehreren Einträgen zeigte die Diagnose die Sensoren des zuletzt gestarteten Eintrags. Jetzt zeigt sie immer die des eigenen.
- **Gerätesuche ohne psutil:** Die Gerätesuche ermittelt die eigenen Netzwerke über Home Assistant. Die Abhängigkeit `psutil` entfällt.
- **Weniger eigene Verbindungen:** HTML- und InfluxDB-Modus nutzen die HTTP-Verbindung von Home Assistant. Der InfluxDB-Token geht dabei mit jeder Anfrage mit und steckt nicht mehr in einer eigenen Verbindung.

## 📦 Aus b8

Ergebnis des Code-Reviews, dritter Teil (Aufräumen):

- **Option "HTTP-Timeout" entfernt:** Das Feld in Einrichtung und Optionen wurde gespeichert, aber nie benutzt. Der HTML-Abruf wartet immer bis zu 30 Sekunden, der Abruf im WebSocket-Modus bis zu 15 Sekunden. Du musst nichts tun, ein gespeicherter Wert wird ignoriert.
- **Aufgeräumt:** Ungenutzter Code, alte Testprogramme und Analyse-Skripte aus der WebSocket-Entwicklung und veraltete Planungsdokumente sind entfernt. An der Funktion ändert sich dadurch nichts.

## 📦 Aus b7

Ergebnis des Code-Reviews, zweiter Teil:

- **Kein Hängen bei einer stummen Box (WebSocket-Modus und Wallbox):** Nahm die Box eine Verbindung an, antwortete aber nicht, hingen Einrichtung, Abfragen und Wallbox-Befehle ohne Zeitlimit. Der Verbindungsaufbau bricht jetzt nach 30 Sekunden ab und wird später wiederholt. Im Log steht dann eine Warnung statt eines Fehlers mit Traceback.
- **Wallbox-Befehle und Statusabfragen nacheinander:** Eine Statusabfrage konnte die Verbindung zur Wallbox-Seite mitten in einem Befehl neu aufbauen, der Befehl schlug dann fehl. Zwei schnelle Befehle konnten sich überschneiden. Jetzt laufen Befehle und Abfragen nacheinander.
- **Wallbox-Schalter und Moduswahl bleiben nicht hängen:** Bestätigt die Wallbox einen Befehl nicht, etwa "Laden starten" ohne angestecktes Auto, zeigen Schalter und Moduswahl nach 2 Minuten wieder den tatsächlichen Zustand, bei einem längeren Abfrageintervall nach zwei Intervallen. Bisher blieb der angeforderte Zustand stehen. Außerdem konnte der Schalter nach einem Stopp bis zum nächsten Laden auf "an" bleiben, wenn die Bestätigung schon während des Befehls kam.
- **Sauberes Beenden:** Wird die Integration im Enpal-API-Modus während des Verbindungsaufbaus entladen oder neu geladen, beendet sie jetzt die Verbindung zur Box. Bisher konnte eine verwaiste Verbindung weiterlaufen und einen der wenigen Verbindungsplätze der Box belegen. Nach dem Entladen baut die Wallbox-Steuerung keine neue Verbindung mehr auf. Fehler in Hintergrundaufgaben stehen im Log.

## 📦 Aus b6

Ergebnis eines Code-Reviews:

- **Box nicht erreichbar: Entitäten werden `unavailable` (alle Datenquellen):** Bisher zeigten alle Entitäten nach einem fehlgeschlagenen Abruf den letzten Wert weiter an, solange die Box weg war, auch über Stunden. Der berechnete DC-Energiezähler rechnete dabei die letzte Leistung weiter hoch: War die Box nachts nicht erreichbar, stand am Morgen Erzeugung im Energy Dashboard, die es nie gab. Jetzt überbrückt die Integration nur kurze Aussetzer: Kommen länger als drei Abfrageintervalle (Standard: 3 Minuten) keine neuen Werte, werden die Entitäten `unavailable`, bis die Box wieder antwortet. Während der Überbrückung rechnet der DC-Energiezähler die alte Leistung nicht weiter hoch, der nächste echte Messwert deckt die kurze Lücke ab. Eine Abfrage ganz ohne Werte zählt ebenfalls als Aussetzer. Das gilt auch für den Wallbox-Status, wenn die Box ihn nicht in ihren Werten liefert.
- **Keine Auswahl der Sensorgruppen mehr:** Wechselrichter, Batterie, Wallbox, Wärmepumpe und Stromsensor sind seit 3.3.0 eigene Geräte. Werte, die du nicht brauchst, deaktivierst du am Gerät oder an der einzelnen Entität. Die Auswahl der Sensorgruppen in Einrichtung und Optionen entfällt deshalb. Sie hatte ohnehin keine Wirkung: Auch Entitäten abgewählter Gruppen wurden aktiviert angelegt. Du musst nichts tun, eine gespeicherte Auswahl wird ignoriert. Im WebSocket-Modus schaltet die Integration jetzt die ausgeblendeten Werte aller Karten frei. Wer Gruppen abgewählt hatte, bekommt dadurch eventuell einige neue Sensoren.
- **Wallbox-Leistung bei unbekanntem Status:** Leistung und Ströme der Wallbox zeigten 0, sobald der Wallbox-Status `unavailable` oder `unknown` war, etwa beim Start von Home Assistant, auch während ein Auto lud. Die 0 gilt jetzt nur noch, wenn der Status sicher meldet, dass nicht geladen wird.
- **Wallbox ohne Add-on (alle Datenquellen):** Die Integration steuert die Wallbox jetzt in jeder Datenquelle selbst: mit der Enpal API über deren Verbindung, im WebSocket-, HTML- und InfluxDB-Modus über die Wallbox-Seite der Box. Das alte Wallbox Add-on (die "App") wird nicht mehr genutzt, auch nicht mehr im HTML-Modus oder als Ausweichweg. Läuft es noch, erscheint bei jeder Datenquelle unter Reparaturen der Hinweis, es zu deinstallieren. Schlägt ein Wallbox-Befehl fehl, zeigt die Oberfläche jetzt eine Fehlermeldung, statt still nichts zu tun. ⚠️ Die Wallbox-Steuerung braucht damit Firmware 8.50 oder neuer oder die Enpal API. Auf älterer Firmware lehnt der Assistent sie ab.
- **InfluxDB-Token nicht mehr im Debug-Log:** Mit aktiviertem Debug-Log stand der InfluxDB-Token im Log. Die Optionen stehen weiterhin in den Diagnosedaten, dort ohne Token und Schlüssel.

## 📦 Aus b5

Ergebnis einer 24-Stunden-Aufzeichnung an einer echten Box:

- **Schutz vor Zählersprüngen (alle Datenquellen):** Die Box lieferte im Test für etwa 15 Sekunden einen falschen Wert: Der Tageszähler der Erzeugung sprang von 1,39 auf 22264,76 kWh und wieder zurück. Im Energy Dashboard wären das 22 MWh Erzeugung an einem Tag gewesen. Der Fehler kommt aus der Box, die Weboberfläche zeigte ihn ebenso. Energiezähler übernehmen solche Sprünge deshalb jetzt in allen Datenquellen nicht mehr, also auch im WebSocket-, HTML- und InfluxDB-Modus. Steigt ein Zähler schneller, als es mit 100 kW möglich wäre, oder fällt er um mehr als 0,1 kWh, bleibt der letzte Wert stehen. Das Attribut `enpal_held_back_value` zeigt den zurückgehaltenen Wert, im Log steht eine Warnung. Hält der neue Stand 2 Minuten an, gilt er als echt, etwa beim Zurücksetzen der Tageszähler um Mitternacht. Die Tageszähler springen dadurch erst etwa 2 Minuten nach Mitternacht auf 0. Ladestand-Werte der Batterie sind davon nicht betroffen.

## 📦 Aus b4

Ergebnisse des ersten Tests an einer echten Box:

- **Warten auf die Box beim Schlüsselabruf:** Nach dem Einschalten antwortet die Box schon auf Ping, ihr Webserver und die Schnittstelle kommen aber erst später. Wer zu früh bestätigte, bekam "Die Enpal Box ist nicht erreichbar", und erneutes Bestätigen half nicht. Jetzt zeigt der Assistent nach dem Bestätigen eine Fortschrittsanzeige und wartet bis zu 1,5 Minuten auf die Box. Sobald das Einrichtungsfenster offen ist, geht es von selbst weiter. Ist die Box erreichbar, das Fenster aber zu, kommt die Meldung schon nach etwa 20 Sekunden.
- **Kurze Aussetzer überbrückt:** Meldet die Box einen Wert kurz als fehlend, behält die Entität bis zu 60 Sekunden den letzten Wert. Erst danach wird sie `unavailable`. Anlass: Die Box verwirft den Zähler für den Netzbezug bei höherem Bezug immer wieder für einige Sekunden, die Entität flackerte deshalb.
- **Gesamtverbrauch berechnet:** Bei Anlagen mit Huawei-Wechselrichter liefert die Box den Gesamtverbrauch (`Energy.Consumption.Total.Lifetime`) nicht. Die Integration berechnet ihn jetzt wie die Weboberfläche der Box: Erzeugung + Netzbezug + Batterie-Entladung − Einspeisung − Batterie-Ladung. Er landet in der bisherigen Entität, das Energy Dashboard läuft weiter. Der Zähler sinkt nie, auch wenn die einzelnen Werte zeitversetzt ankommen oder die Box zwischendurch für einzelne Pakete doch einen eigenen Wert schickt.
- **Klarere Meldungen:** "Box nicht erreichbar" und "Einrichtungsfenster nicht offen" sagen jetzt, dass man nach dem Hochfahren der Box kurz warten und erneut bestätigen kann. Fällt die Box im letzten Schritt weg, kehrt der Assistent zur Prüfung des Fensters zurück, statt "0:00" Restzeit anzuzeigen.
- **Test-Werkzeug:** `capture` schreibt zu jedem Eintrag die Uhrzeit, für längere Mitschnitte.

## ✨ Neu: Datenquelle "Enpal API"

- **Push statt Abfrage:** Die Box schickt neue Messwerte von sich aus, etwa alle 5 Sekunden. Die Webseite `/deviceMessages` wird dafür nicht mehr ausgelesen.
- **Verschlüsselt:** Die Verbindung ist verschlüsselt und mit einem Schlüssel (PSK) geschützt, den die Box erzeugt.
- **Gleiche Entity-IDs:** Werte landen in denselben Entitäten wie im WebSocket-Modus (Firmware 8.51). Historie, Statistiken, Energy Dashboard und Automationen bleiben erhalten. Das ist per Test gegen die vorhandenen Mitschnitte abgesichert (Entity-ID, Einheit, Geräteklasse und State-Class).
- **Alle Werte:** Die Schnittstelle liefert alle Werte der Box, auch die, die auf der Weboberfläche hinter "Show unsupported/internal values" liegen.
- **Keine Ersatzwerte:** Wird ein Wert an der Box nicht mehr verfügbar, meldet die Box das, und die Entität wird nach 60 Sekunden ohne neuen Wert `unavailable`. Das gilt auch für Werte, die die Box als nicht unterstützt oder nicht zutreffend meldet. Es wird keine 0 geschrieben, damit entstehen keine Phantom-Spitzen im Energy Dashboard.
- **Wallbox:** Start, Stopp und Lademodus laufen über dieselbe Verbindung. Lehnt die Box einen Befehl ab, erscheint eine Fehlermeldung in der Oberfläche. Kommt eine angenommene Änderung nicht innerhalb von 60 Sekunden im Datenstrom an, steht eine Warnung im Log. Schalter, Auswahl, Buttons und Status-Sensoren behalten ihre IDs.
- **Neue und weggefallene Messwerte:** Beim Start vergleicht die Integration die Liste der angebotenen Werte mit dem letzten Start und schreibt Änderungen ins Log (Info-Level).

## 🥇 Enpal API zuerst

- **Automatische Erkennung:** "Automatisch erkennen" prüft zuerst, ob die Box die Enpal API anbietet, und führt dann durch die Einrichtung des Schlüssels. Nur wenn die Box sie nicht anbietet, wählt die Erkennung WebSocket und im Zweifel HTML. Das gilt bei der Einrichtung und in den Optionen.
- **Ausweg:** Wer gerade keinen Schlüssel zur Hand hat und die Box nicht stromlos machen kann, wählt im Schlüssel-Menü "Vorerst ohne Enpal API weitermachen". Die Integration läuft dann mit WebSocket oder HTML, die Umstellung wird später unter Reparaturen angeboten.
- **Auswahl der Datenquelle:** Die Enpal API steht direkt nach "Automatisch erkennen" und ist als offiziell gekennzeichnet. WebSocket und InfluxDB sind als inoffiziell, HTML als Legacy gekennzeichnet.
- **Hinweis bei neuer Firmware:** Läuft die Integration mit WebSocket, HTML oder InfluxDB und bietet die Box die Enpal API an, erscheint unter **Einstellungen → Reparaturen** der Hinweis "Enpal API verfügbar". Er führt durch die Einrichtung des Schlüssels und stellt die Datenquelle um. Ein Schlüssel aus einer früheren Einrichtung wird wiederverwendet, wenn er noch gilt. Die Integration prüft das beim Start und danach alle 6 Stunden. Wer bei der bisherigen Datenquelle bleiben will, kann den Hinweis ignorieren.
- **Altes Wallbox Add-on:** Die Integration nutzt das alte Wallbox Add-on (die "App") mit keiner Datenquelle mehr (siehe "Neu in b6"). Antwortet es noch, erscheint unter Reparaturen ein Hinweis, es zu deinstallieren. Er verschwindet, sobald das Add-on nicht mehr antwortet.

## 🔑 Schlüssel (PSK) einrichten

Bei der Einrichtung "Automatisch erkennen" oder "Enpal API" wählen, in den Optionen ebenso, oder den Hinweis unter Reparaturen öffnen. Danach:

1. **Neuen Schlüssel von der Box holen:** Enpal Box über die eingebaute Sicherung 5 bis 10 Minuten ausschalten, wieder einschalten und innerhalb von 10 Minuten im Assistenten fortfahren. Ist die Box noch nicht ganz hochgefahren, wartet der Assistent bis zu 1,5 Minuten auf sie. Er zeigt an, wie lange das Einrichtungsfenster noch offen ist.
2. **Oder vorhandenen Schlüssel eingeben**, z. B. aus evcc oder ioBroker (64 Hex-Zeichen).

Jeder Schlüssel wird vor dem Speichern mit einer Testverbindung geprüft.

> ⚠️ Es gibt nur **einen** Schlüssel für alle Programme. Ein neu angeforderter oder erneuerter Schlüssel macht den bisherigen ungültig, andere Programme (evcc, ioBroker, …) brauchen dann den neuen. Die Integration zeigt einen neuen Schlüssel deshalb **einmal** an. Er wird sofort gespeichert und erscheint nie im Log oder in der Diagnose.

**Schlüssel abgelehnt:** Die Box meldet einen falschen Schlüssel ausdrücklich. Lehnt sie ihn mehrfach hintereinander ab, meldet Home Assistant "Neu-Authentifizierung erforderlich" und führt durch die Einrichtung. Die Entitäten werden nicht stillschweigend `unavailable`. Netzwerkprobleme oder ein Neustart der Box lösen keine Neu-Authentifizierung aus, die Integration verbindet sich dann einfach neu. Bei Firmware mit der ersten Fassung der Schnittstelle schließt die Integration aus dem Verbindungsabbruch auf einen falschen Schlüssel.

**Kein Schlüssel oder Firmware zu alt:** Die Integration unterscheidet beide Fälle und zeigt die passende Meldung.

**Schlüssel erneuern:** In den Optionen unter "Schlüssel der Enpal API" → "PSK erneuern". Nach einer ausdrücklichen Bestätigung erzeugt die Box einen neuen Schlüssel und trennt alle Verbindungen. Die Integration speichert ihn sofort und verbindet sich neu. Eine automatische Erneuerung gibt es nicht.

- Bis sich ein Programm mit dem neuen Schlüssel verbunden hat, bleibt der bisherige gültig (höchstens 24 Stunden). Geht die Antwort der Box unterwegs verloren, ist die Integration also nicht ausgesperrt. Da sie sich sofort mit dem neuen Schlüssel verbindet, gilt der alte in der Praxis direkt danach nicht mehr.
- Kann die Box keinen neuen Schlüssel erzeugen, zeigt der Assistent ihre Meldung an. Der bisherige Schlüssel bleibt gültig.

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
- **Weniger Log-Einträge:** Die Liste aller Sensoren steht nur noch im Debug-Log. Bisher löste sie bei jedem Laden die Home-Assistant-Warnung "logging too frequently" aus. Schlägt bei der automatischen Erkennung die Probe-Verbindung per WebSocket fehl, steht das nur noch im Debug-Log statt als Fehler.
- **Home Assistant 2026.12:** Keine Deprecation-Warnungen mehr zu `DeviceInfo`.
- **Firmware 8.53:** Die Integration erkennt die Box jetzt an ihrer Startseite ("Smart Energy Manager") statt an `/deviceMessages` und liest die Firmware-Version auch im neuen Format "Smart Energy Manager 8.53.x". Bisher wurde die Version ab 8.53 nicht erkannt.
- **HTML-Modus:** Ab Firmware 8.53 liefert `/deviceMessages` die Gerätetabellen wieder direkt. Der Hinweis "HTML-Modus funktioniert nicht mehr" erscheint deshalb nur noch, wenn die Seite tatsächlich keine Gerätedaten enthält.
- **Stabilität beim Neuladen:** Der tägliche DC-Energiesensor, der Wallbox-Schalter und die Moduswahl hängen nach einem Neuladen nicht mehr mit alten Instanzen an Zustandsänderungen. Ein Fehler beim Entfernen der Integration ist behoben.

## 🧪 Bekannte Einschränkungen der Beta

- Die Abläufe sind gegen einen nachgebauten Server und in Home Assistant 2026.12 getestet. An einer Box mit Entwickler-Firmware sind Erkennung, Hinweis unter Reparaturen, Schlüsselabruf und Datenstrom geprüft. Rückmeldungen von weiteren Boxen sind sehr willkommen.
- Der Schutz vor Zählersprüngen ist mit 24 Stunden aufgezeichneter Daten einer Huawei-Anlage geprüft. Dabei hielt er nur den falschen Wert und das Zurücksetzen um Mitternacht zurück. Wer einen Zähler sieht, der hängen bleibt, findet den zurückgehaltenen Wert im Attribut `enpal_held_back_value` und im Log. Rückmeldungen dazu sind besonders willkommen, auch aus dem WebSocket-, HTML- und InfluxDB-Modus.
- Firmware mit dem Kartenlayout vor 8.51 zeigt einige Werte (z. B. Phasenleistungen) in zwei Karten; die Schnittstelle liefert jeden Wert nur einmal. Betroffen sind nur ältere Layouts.

## 🔄 Kompatibilität

- Keine Änderungen an Entity-IDs, auch nicht bei neuen Installationen
- Neue Anzeigenamen: Home Assistant setzt den Gerätenamen vor den Namen der Entität. Dashboards und Karten ohne eigene Namen zeigen die neuen Namen.
- Nur noch eine Enpal Box pro Home Assistant
- Energiezähler aller Datenquellen halten unplausible Sprünge zurück. Tageszähler gehen deshalb erst etwa 2 Minuten nach Mitternacht auf 0.
- Ist die Box länger als drei Abfrageintervalle (Standard: 3 Minuten) nicht erreichbar, werden die Entitäten `unavailable`. Bisher blieb der letzte Wert stehen.
- Die Auswahl der Sensorgruppen entfällt. Im WebSocket-Modus können dadurch einige neue Sensoren erscheinen.
- **Die Wallbox-Steuerung braucht Firmware 8.50 oder neuer** oder die Enpal API. Das alte Wallbox Add-on wird nicht mehr genutzt.
- Die Option "HTTP-Timeout" entfällt, sie hatte keine Wirkung.
- Die Abhängigkeit `psutil` entfällt. Die Integration nutzt dafür die Home-Assistant-Integration `network`, die in jeder Installation vorhanden ist.
- Nicht mehr genutzte Optionen werden beim ersten Start aus der Konfiguration entfernt.
- WebSocket-, HTML- und InfluxDB-Modus sonst unverändert. Bestehende Einträge behalten ihre Datenquelle, die Umstellung auf die Enpal API wird nur angeboten.
- "Automatisch erkennen" wählt jetzt die Enpal API, wenn die Box sie anbietet
- Neue Abhängigkeit: `noiseprotocol==0.3.1` (wird von Home Assistant automatisch installiert)
- **Neue Mindestversion: Home Assistant 2026.10.0.** Mit einer älteren Version bietet HACS das Update nicht an.
- Enthält alle Änderungen aus 3.3.0

## ❤️ Unterstützung

Wenn dir die Integration hilft und du die Weiterentwicklung unterstützen möchtest, freue ich mich über eine Spende über die **Sponsoring-Sektion** dieses Repositories (Button "Sponsor" oben auf der [Projektseite](https://github.com/derolli1976/enpal)) oder über [Buy Me a Coffee](https://buymeacoffee.com/derolli1976). Danke!
