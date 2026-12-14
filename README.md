# Kona EV Monitor

Liest per OBD2-Adapter (ELM327 über USB, Bluetooth, Bluetooth LE oder WLAN) die Daten eines **Hyundai Kona Elektro (64 kWh mit 98 Zellen oder 39,2 kWh mit 90 Zellen, 2019–2023)** aus, speichert alles in einer SQLite-Datenbank und zeigt sie live im Browser. Schwerpunkt ist die Hochvoltbatterie: alle Zellspannungen (98 bzw. 90, wird automatisch erkannt), SOC, SOH laut BMS und eine eigene Schätzung des echten SOH.

Läuft komplett lokal und offline, keine Cloud, keine Zusatzbibliotheken außer `pyserial` (und optional `bleak` für Bluetooth-LE-Adapter).

![Übersicht (Simulationsmodus)](docs/screenshots/uebersicht.png)

<details>
<summary>Weitere Screenshots (alle aus dem Simulationsmodus)</summary>

| | |
|---|---|
| ![3D-Modell, Türen offen](docs/screenshots/3d_tuer.png) | ![3D-Modell, Heck](docs/screenshots/3d_heck.png) |
| ![Hochvolt-Batterie](docs/screenshots/batterie.png) | ![Fahrzeugstatus](docs/screenshots/fahrzeug.png) |
| ![Aufzeichnungen](docs/screenshots/aufzeichnungen.png) | ![Modding-Infos](docs/screenshots/modding.png) |

</details>

## Starten (Windows)

1. Einmalig **Python 3.9 oder neuer** installieren: <https://www.python.org/downloads/> (beim Installieren **„Add python.exe to PATH“** anhaken).
2. Repository klonen oder als ZIP herunterladen (grüner Button „Code“ → „Download ZIP“) und entpacken, dann
   * **`start_simulation.bat`** doppelklicken → startet ohne Auto mit einem simulierten Kona (zum Ausprobieren)
   * **`start.bat`** doppelklicken → startet normal, Adapter wird in der Oberfläche gewählt
3. Der Browser öffnet sich mit <http://127.0.0.1:8765/>. Beenden: Konsolenfenster schließen oder Strg+C.

Beim ersten Start wird automatisch eine eigene Python-Umgebung (`.venv`) angelegt. Linux/macOS: `./start.sh` bzw. `./start.sh --sim`.

## Mit dem Auto verbinden

1. Adapter in die OBD-Buchse stecken (Kona: Fahrerseite unten links, hinter der Abdeckung).
2. Auto einschalten (**READY** oder zumindest Zündung an). Das BMS antwortet nur, wenn das Auto wach ist.
3. Links unten den Adaptertyp wählen, Verbindungsdaten angeben, **Verbinden**. Oben steht dann „Daten werden empfangen“.

| Adapter | So geht's | Kommandozeile |
|---|---|---|
| **USB** | COM-Port auswählen (↻ sucht neu). Baudrate wird automatisch erkannt (38400/115200/…). Kein COM-Port? Im Geräte-Manager unter „Anschlüsse (COM & LPT)“ nachsehen; viele günstige Adapter brauchen einen **CH340**- oder **FTDI**-Treiber. | `start.bat --port COM3` |
| **Bluetooth** (klassisch, z. B. die meisten blauen ELM327-Clones, OBDLink LX) | Adapter erst in den Windows-Bluetooth-Einstellungen **koppeln** (PIN meist `1234` oder `0000`). Windows legt dafür COM-Ports an („Serielle Standardverbindung über Bluetooth“); in der Liste stehen sie oben, meist ist der *ausgehende* Port der richtige. Alternativ die MAC-Adresse eintragen, dann verbindet die App direkt per RFCOMM. | `start.bat --port COM7` oder `start.bat --bt 00:1D:A5:68:98:8B` |
| **Bluetooth LE** (z. B. vLinker FS/MC, Veepeak BLE, „iOS“-Adapter, Kiwi 3) | **Nicht** in Windows koppeln. Auf ↻ klicken, die App sucht 5 s nach Geräten (OBD-typische Namen mit ★), dann auswählen. Braucht das Python-Paket `bleak`, das `start.bat` beim Start automatisch mitinstalliert (sonst: `.venv\Scripts\python.exe -m pip install bleak`). | `start.bat --ble-scan`, dann `start.bat --ble ADRESSE` |
| **WLAN** (z. B. „WiFi_OBDII“-Adapter) | Laptop mit dem WLAN des Adapters verbinden (dann ist meist kein Internet da, das ist normal). Standard ist `192.168.0.10`, Port `35000`; manche Adapter nutzen `192.168.4.1`. | `start.bat --wifi` oder `start.bat --wifi 192.168.4.1:35000` |

Bluetooth und WLAN sind nach dem gleichen ELM327-Befehlssatz umgesetzt wie USB, aber **noch an keinem echten Adapter getestet** (der WLAN-Weg ist mit einem nachgebauten Adapter in `tests/test_transports.py` geprüft). Funkadapter sind etwas langsamer, die Zellspannungen kommen dann seltener.

> Hinweis: Lass die App nicht stundenlang bei ausgeschaltetem Auto laufen, das Abfragen hält Steuergeräte wach und belastet die 12V-Batterie. Die App liest ausschließlich (Dienste 0x21/0x22/0x1A, OBD-Modus 03/07). Es wird nichts geschrieben und kein Fehlerspeicher gelöscht.

## Was die App kann

| Bereich | Inhalt |
|---|---|
| **Übersicht** | drehbares 3D-Modell des Kona (Dark Knight, three.js lokal) mit Live-Türen, Heckklappe, Fronthaube, Schloss, Abblendlicht, Warnblinker, Ladekabel; SOC (BMS & Anzeige), SOH (BMS & geschätzt), Leistung, Spannung, Temperaturen, Reichweite, 12V, aktive Alarme, Verläufe |
| **Hochvolt-Batterie** | alle Zellspannungen (98 bzw. 90, wird automatisch erkannt) (absolut oder als Abweichung vom Mittel), Spreizung/Standardabweichung, auffällige Zellen, SOH-Vergleich mit Erklärung, Temperatur-Heatmap (4 Module, Kühlmittel, Heizung), Langzeit-Zelldrift, Spreizung über die Zeit |
| **Laden & Kapazitätstest** | automatische Erkennung von AC/DC-Ladevorgängen mit Ladekurve (kW über SOC, Temperatur), Kosten; geführter Kapazitätstest (echte kWh/Ah) |
| **Fahrten & Verbrauch** | automatisches Fahrtenbuch (km, kWh, kWh/100 km, Rekuperation, Kosten, Notiz), Verbrauch nach Fahrsituation und Geschwindigkeit, Verbrauch vs. Außentemperatur, Reichweitenprognose mit Szenarien, Rekuperationsstatistik |
| **Fahrzeug, 12V & Reifen** | TPMS (Druck/Temperatur je Reifen), 12V-Batterie mit Bewertung und Verlauf, VIN, km-Stand, Motor-/Inverter-Temperatur, Lebensdauer-Zähler des BMS |
| **Aufzeichnungen** | jede Verbindung wird automatisch als Aufzeichnung gespeichert; später öffnen, benennen, mit Zeitregler durch die 98 Zellspannungen blättern, Verläufe/Fahrten/Ladevorgänge/Alarme der Aufzeichnung; Sicherung der Datenbank herunterladen; Wechsel zwischen echten und Simulationsdaten |
| **Historie & Export** | Verläufe von 1 h bis „alles“, Export aller Tabellen als CSV (Semikolon, Dezimalkomma, öffnet direkt in deutschem Excel) |
| **Diagnose & Einstellungen** | Fehlerspeicher lesen (mit Erklärung), Steuergeräte-Scan (Teilenummern, Softwarestände), Alarm-Verlauf, PID-Liste, Rohantworten, Protokoll, Strompreise und Alarmschwellen |

### Eigene SOH-Schätzung, kurz erklärt

Das BMS zählt kumuliert alle Ah und kWh, die in den Akku hinein- und herausfließen. Zwischen zwei Zeitpunkten gilt **Kapazität = netto entnommene Ah ÷ SOC-Differenz**. Die App bildet solche Messfenster automatisch (jede Fahrt/jeder Ladevorgang mit mindestens 10 % SOC-Hub) und mittelt sie gewichtet. Bezug: 180 Ah bzw. 64 kWh nutzbar. Am genauesten wird es mit großem SOC-Hub und kurzer Standzeit vor Start und Ende (das BMS kalibriert den SOC dann über die Ruhespannung). Der **Kapazitätstest** im Reiter „Laden“ macht genau das gezielt: z. B. von 100 % bis 20 % fahren.

### Alarme

Zellspreizung (Warnung ab 60 mV, kritisch ab 120 mV, nur bei geringer Last), Zelle unter 3,2 V / über 4,21 V, Langzeit-Drift einzelner Zellen, Akku über 45 °C, Akku unter 0 °C, Temperaturunterschied ≥ 8 K, 12V unter 12,0 V im Stand, Reifendruck unter 2,2 bar oder ungleich (> 0,3 bar), DC-Laden langsamer als erwartet. Schwellen sind einstellbar.

## Daten

* `data/kona.db` – echte Fahrzeugdaten, `data/kona_sim.db` – Simulationsdaten (getrennt).
* Tabellen: `samples` (alle Messwerte, ca. 1/s), `cell_snapshots` (alle 98 Zellen, alle 20 s), `raw_responses` (Rohantworten aller Steuergeräte, alle 10 s), `trips`, `charges`, `charge_points`, `soh_estimates`, `alarms`, `dtcs`, `ecu_info`, `sessions`.
* Öffnen z. B. mit „DB Browser for SQLite“ oder über den Export.
* Der Ordner `data/` sowie Datenbanken, Exporte und Logs stehen in der `.gitignore` und landen nie im Repository. Sie enthalten u. a. die Fahrgestellnummer und Fahrtenzeiten.

## Technik und Quellen

* Abfragen: BMS `7E4` (`220101`–`220106`), VCU `7E2` (`2101`, `2102`, `1A80`), MCU `7E3`, Klima `7B3` (`220100`), Kombiinstrument `7C6` (`22B002`), BCM/TPMS `7A0` (`22C00B`), OBC `7E5`.
* Dekodierung nach dem Open Vehicle Monitoring System (Modul *vehicle_kianiroev*, gilt für Kona/e-Niro 64 kWh) und der Community-Sammlung *OBD-PIDs-for-HKMC-EVs*. Werte, die dort nicht eindeutig belegt sind, stehen in der PID-Liste als „prüfen“. Weil alle Rohantworten gespeichert werden, lassen sie sich später korrigieren und neu auswerten.
* Struktur: `konadash/protocol.py` (ISO-TP), `pids.py` (Definitionen), `elm327.py` (Adapter über USB, Bluetooth, BLE, WLAN), `simulator.py`, `collector.py` (Abfrageschleife), `analytics.py` (SOH, Fahrten, Laden, Alarme), `storage.py` (SQLite), `server.py` (API), `web/` (Oberfläche).

Optionen: `python -m konadash --help` (u. a. `--port`, `--bt`, `--ble`, `--ble-scan`, `--wifi`, `--sim-speed 20` für schnelleren Zeitraffer, `--http-port`, `--data`, `--debug`).

## Fremdkomponenten

* [three.js](https://threejs.org/) 0.187 in `konadash/web/vendor/three/` (MIT-Lizenz, siehe `LICENSE` dort)
* Schriften [Barlow / Barlow Condensed](https://github.com/jpt/barlow) in `konadash/web/fonts/` (SIL Open Font License 1.1, siehe `OFL.txt` dort)

Nutzung auf eigene Verantwortung. Während der Fahrt nicht auf den Laptop schauen.
