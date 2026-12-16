# Changelog

## [Unreleased]

### Shelly-Anmeldung (OAuth)

- Neue Seite **Shelly-Cloud** in der Weboberfläche (`/shelly`): einmal mit
  E-Mail und Passwort des Shelly-Kontos anmelden. SensIR speichert nur das
  Refresh-Token (neue Tabelle `shelly_oauth`, Migration 0007), nie das
  Passwort.
- SensIR fragt den Server aus dem Anmelde-Token ab statt `SHELLY_API_HOST`,
  erneuert das Token rechtzeitig vor Ablauf (~12 h) und meldet einen
  Serverwechsel im Admin-Chat. Scheitert das Erneuern, kommt einmal die Bitte,
  sich neu anzumelden; die Abfrage läuft mit dem zuletzt bekannten Server
  weiter.
- Echtzeit-WebSocket über `wss://<server>:6113/shelly/wss/hk_sock` (vorher
  falsche Adresse, verband nie): `Shelly:StatusOnChange` wird zu Ereignissen,
  `Shelly:Online` zur Erreichbarkeit. Ping alle 30 s, Neuverbinden mit
  Backoff bis 60 s. Kommt eine Bewegung über WebSocket und Abfrage, zählt sie
  innerhalb von 60 s nur einmal.
- Die Shelly-Quelle startet auch ohne `SHELLY_AUTH_KEY`, wenn eine Anmeldung
  vorliegt (dann Abfrage mit dem OAuth-Token).

### Ausfallüberwachung

- Neuer optionaler Totmann-Ping (`HEALTHCHECK_PING_URL`, z. B.
  healthchecks.io): SensIR meldet sich alle 5 Minuten ausgehend; bleibt der
  Ping aus, alarmiert der externe Dienst. Bei nicht erreichbarer Datenbank
  geht sofort `<url>/fail` raus. Anlass: Am 17.11. lief der Docker-Dienst
  der Synology rund sechs Stunden nicht, ohne dass jemand benachrichtigt
  wurde.
- Warnung bei Shelly-Serverwechsel: Gelten alle Shelly-Sensoren länger als
  `OFFLINE_ALERT_MINUTES` als offline, führt die Geräteliste der Cloud sie
  aber als online, geht einmal pro Ausfall eine Nachricht an den Admin-Chat
  mit dem Hinweis, den Server in der Shelly-App zu prüfen und
  `SHELLY_API_HOST` anzupassen. Die Shelly-Geräteliste zeigt den
  Online-Status jetzt korrekt (Feld `cloud_online`).
- Vorlage `homeassistant/sensir_monitor.yaml`: Home Assistant prüft
  `/healthz` und meldet Ausfall und Entwarnung per App-Push.

### Korrekturen

- Tuya: Zustandswerte zählen bei der Abfrage nur noch, wenn sie sich seit dem
  letzten Poll geändert haben. Bisher wurde ein offener Tür-/Fensterkontakt,
  ein eingeschaltetes Licht, eine eingeschaltete Tuya-Steckdose (`switch_1`
  zählt als Licht), ein PIR-Zustand oder der letzte Tastendruck bei jeder
  Abfrage erneut als Aktivität gezählt. Echtzeit-Meldungen (Pulsar) zählen
  weiter immer und verhindern, dass der nächste Poll sie doppelt zählt. Rauch-
  und Gasalarme melden bewusst weiter bei jeder Abfrage.
- Shelly: Keine Phantom-Ereignisse mehr aus einem eingefrorenen Cloud-Status.
  Meldet die Shelly-Cloud ein Gerät offline, wertet SensIR dessen letzten
  Status nicht mehr aus, und ein unveränderter Status (`_updated`) zählt nur
  einmal. Anlass: Am 11.12. wurde das Shelly-Konto vom Cloud-Server
  `shelly-129-eu` auf `shelly-334-eu` verschoben. Der alte Server lieferte
  ab 10:31 UTC einen eingefrorenen Status mit `motion: true`, daraus wurde
  bei jedem Poll ein Bewegungsereignis (~28 pro Stunde). Zwei Haushalte
  zeigten so stundenlang „Alles in Ordnung“ ohne echte Daten. Bei
  gleichzeitigen Offline-Meldungen aller Haushalte die Server-Adresse in der
  Shelly-App prüfen (Benutzereinstellungen → Autorisierungs-Cloud-Key) und
  `SHELLY_API_HOST` anpassen.
- Die Weboberfläche bindet `style.css` mit einem Hash des Dateiinhalts ein
  (vorher fest `?v=2`). Browser mit alter CSS im Cache zeichneten die
  TV-Balken schwarz und in der Tagesansicht über den ganzen Tag.
- „Alle Daten“: Das Datum „seit …“ und der Dateiname nutzen die Zeitzone des
  Haushalts statt UTC (ein Ereignis um 00:13 Uhr erschien sonst am Vortag).

### Testnachricht für die ganze Familie

Auf der Haushaltsseite schickt „Testnachricht senden“ (neben „Überwachung
pausieren“) eine Testnachricht an alle aktiven Telegram-Kontakte der Familie,
also an dieselben Empfänger wie ein Alarm. Danach zeigt die Seite, an wie viele
Kontakte sie ging und ob etwas fehlgeschlagen ist; das gilt jetzt auch für die
Testnachricht an einen einzelnen Kontakt. Jede Testnachricht steht im Alarm-Log.

### Telegram-Button „Alle Daten“

Neben „Heatmap“ gibt es den Button „Alle Daten“ (auch `/daten`): Er schickt je
aktiver Familie eine CSV mit allen bisher gespeicherten Ereignissen. Gleiche
Berechtigung wie bei den Heatmaps.

### Offline-Meldungen für Shelly und Tuya

SensIR merkt sich den Online-Status der Cloud je Sensor (Migration 0006) und
meldet einen Ausfall nach `OFFLINE_ALERT_MINUTES` (Standard 30) einmalig an
`ADMIN_TELEGRAM_CHAT_ID`, bei Rückkehr folgt eine Entwarnung. Die
Sensortabelle der Detailseite zeigt den Status in der Spalte „Erreichbar“.

### TV-Zeiten und Ereignisse des Tages

Aus den `appliance_on`/`appliance_off`-Meldungen der Zwischenstecker (TV)
werden Einschaltzeiträume berechnet. Tagesgrafik (Detailseite und
Home-Assistant-Kachel), Wochenübersicht und das Telegram-Wochenbild zeigen sie
als blaue waagerechte Balken; dazu kommen „TV heute“ im Status, TV-Summen je
Tag und die TV-Zeit der Woche. Die Ereignisliste auf der Detailseite und in der
Kachel zeigt nur noch den aktuellen Tag; die API bietet dafür `?today=true`.
Kachel-Version 1.7.0 (Ressource `?v=8`).

### TV-Stecker zählt nicht mehr als Lebenszeichen

`appliance_on`/`appliance_off` (`NON_ACTIVITY_KINDS`) zählen nicht mehr für
Beobachtungsfenster, ML-Training, „Letzte Aktivität“ und „Ereignisse seit
Mitternacht“. Bisher konnte ein eingeschalteter TV einen Alarm verhindern,
obwohl die Person bewusstlos davor liegen kann.

### Wöchentlicher Telegram-Versand Sonntag 23:50

CSV-Export und Wochen-Heatmaps gehen automatisch jeden Sonntag um 23:50
Europe/Berlin raus (bisher nur CSV, Sonntag 05:00 UTC; Heatmaps nur manuell).
Neue Einstellungen `WEEKLY_EXPORT_TIME` und `WEEKLY_EXPORT_TIMEZONE` ersetzen
`WEEKLY_EXPORT_HOUR_UTC`.

### Vollständige Ereignisliste pro Haushalt

Die SensIR-Haushaltsdetailseite und die aufklappbaren Home-Assistant-Kacheln
zeigen jetzt alle gespeicherten Ereignisse statt der bisherigen letzten 20
bzw. standardmäßig 10. Die REST-API liefert ohne `limit` ebenfalls alle
Ereignisse; `?limit=` bleibt als optionale Begrenzung verfügbar.

### SensIR-Übersicht in Home Assistant

Die Haushaltskarten erscheinen untereinander. Unter „Letzte Aktivität“ zeigt
jede Karte eine Tagesgrafik mit Ereigniszeitpunkten und Stundenbalken. Die
Karte lädt die Stundenwerte über `GET /api/households/{id}/activity/today`.

### Pause stoppt Sensordaten und entfernte Sensoren behalten ihre Historie

Pausierte Haushalte werden jetzt bereits beim Ingest ausgeschlossen. Sensoren
werden beim Entfernen archiviert statt physisch gelöscht; Ereignishistorie
bleibt erhalten, die Geräteidentität wird freigegeben und zugehörige
Beobachtungsfenster werden deaktiviert. Migration `0005` ergänzt das
Archivierungskennzeichen.

### Tagesereignisse in Web-Dashboard und Home Assistant

Das SensIR-Web-Dashboard und die Lovelace-Karte zeigen unter jeder
Haushaltskachel die Anzahl der heutigen Nicht-Sicherheitsereignisse. Die
Zählung verwendet den lokalen Tagesbeginn der Haushaltszeitzone. Auf jeder
Haushaltsdetailseite ergänzt eine Tagesgrafik die Ereignispunkte über 24
Stunden sowie die Stundenverteilung als Balken. Darunter zeigt eine
Wochen-Heatmap die Ereignisse je Stunde von Montag bis Sonntag. Sicherheits-
und Appliance-Ereignisse bleiben in beiden Grafiken außen vor. Die Detailseite
aktualisiert sich alle 30 Minuten.

Der neue Button „Heatmap an Telegram senden“ verschickt für jede aktive
Familie ein PNG der Wochen-Heatmap an deren aktive Telegram-Kontakte. Der
Versand wird pro Empfänger protokolliert.

### Sensoren bearbeiten/entfernen und Haushalt löschen

Auf Nutzerwunsch, als Ergänzung zum Onboarding-Assistenten: fertig
eingerichtete Haushalte ließen sich bisher nur per API ändern.

- Haushaltsseite: "+ Sensor hinzufügen" öffnet denselben Tuya-/Shelly-
  Geräte-Picker wie im Onboarding-Assistenten (Discovery- und Anlege-Logik
  jetzt als gemeinsame Helfer `_discover_unassigned_devices()` /
  `_add_sensors_from_form()` extrahiert, Picker-Markup als Include
  `_sensor_picker.html`).
- Sensor-Tabelle: Name umbenennen und Aktiv/Inaktiv umschalten direkt
  inline ("Speichern"), Button "Entfernen" pro Sensor (mit
  Bestätigungsdialog) — löscht den Sensor, nicht seine Ereignishistorie.
- Neuer Button "Haushalt löschen" auf der Haushaltsseite (mit
  Bestätigungsdialog) — löscht den Haushalt inkl. aller Sensoren,
  Ereignisse, Kontakte, Zeitfenster per DB-Cascade.
- Nebenbei behoben: `GET /households/{id}` einer nicht (mehr)
  existierenden ID lieferte vorher einen 500er statt eines sauberen 404
  (fiel beim Testen des Lösch-Flows auf).

### Onboarding-Assistent für neue Haushalte

Auf Nutzerwunsch: neue Haushalte konnten bisher nur per `curl`/API angelegt
werden. Jetzt gibt es einen geführten 3-Schritte-Assistenten im Dashboard
("+ Neuen Haushalt anlegen" → `/onboarding`):

1. Haushalt (Name, Zeitzone).
2. Sensoren: unzugeordnete Tuya-/Shelly-Cloud-Geräte zum Ankreuzen mit
   editierbarem Namen (Tuya/Shelly `list_cloud_devices()` wiederverwendet,
   nach bereits zugeordneten Geräten gefiltert); IR-Bridge-Sensoren manuell
   per MQTT-Topic, da nicht per Cloud-API entdeckbar. Überspringbar.
3. Kontakt(e) anlegen inkl. sofortiger Testnachricht pro Kontakt. Das
   Standard-Zeitfenster 08:00–22:00 Uhr gilt automatisch.

Danach Weiterleitung zur normalen Haushaltsseite, auf der sich alles
weiter bearbeiten lässt — der Assistent ist ein zusätzlicher, linearer
Einstieg, kein Ersatz für die bestehenden Seiten/Routen.

### Mehrere Zeitfenster pro Haushalt: ODER-Verknüpfung, Sensor-Scoping, confirmation_only

Auf Nutzerwunsch: unterschiedliche Sensortypen lösen naturgemäß unterschiedlich
oft aus (Bewegungsmelder im Flur viel öfter als eine TV-Fernbedienung) —
bisher zählten aber alle Sensoren eines Haushalts gemeinsam in einem
einzigen Fenster, was entweder zu unempfindlich (auf den selteneren Sensor
kalibriert) oder zu empfindlich (auf den häufigeren) war.

- **`ObservationWindow.sensor_id`** (Migration `0004`, nullable FK):
  `null` = Fenster zählt alle Sensoren des Haushalts (bisheriges Verhalten,
  abwärtskompatibel), gesetzt = nur dieser eine Sensor zählt. Im Dashboard
  per Dropdown wählbar.
- **Mehrere Fenster sind jetzt ODER-verknüpft**
  (`alerting/engine.py::_check_household`): reicht irgendein Fenster,
  gilt der Haushalt als "in Ordnung". Alarm nur, wenn **alle** heutigen
  Fenster negativ abschließen — ein Sammelalarm pro Haushalt und Tag
  (entprellt über `AlertLog`-Marker), nicht mehr ein Alarm pro negativem
  Einzelfenster.
- **`Sensor.config["confirmation_only"] = true`**: Sensor (typischerweise
  eine Kamera) zählt in keinem Fenster mit, auch nicht bei explizitem
  Scoping darauf — bleibt im Ereignis-Log sichtbar, löst aber nie selbst
  "positiv" aus.
- ML-Erwartung (5.2) gilt weiterhin nur fürs Alle-Sensoren-Fenster ohne
  `sensor_id` — sensor-gescopte Fenster nutzen den festen `min_actions`.
- Dashboard: Sensor-Spalte in der Zeitfenster-Tabelle, Sensor-Dropdown im
  Formular, Badges "(nur Bestätigung...)"/"(Notrufknopf)" in der
  Sensoren-Liste.
- Neue Tests `tests/test_engine.py` (ODER-Logik, Sensor-Scoping,
  confirmation_only, Alarm-Entprellung) — erste Tests für `alerting/engine.py`.

### Standard-Zeitfenster auf 08:00–22:00 erweitert

Der bisherige Default (`DEFAULT_WINDOW_START/END`, 18:00–23:59) deckte nur
den Abend ab — historisch bedingt durch die ursprüngliche IR-Fernbedienungs-
Quelle (abendliches Fernsehen), aber zu eng für eine Multi-Source-Über-
wachung mit Bewegungsmeldern, Kameras, Steckdosen. Nutzer wies darauf hin,
dass bei völliger Inaktivität den ganzen Vormittag aktuell **kein** Alarm
ausgelöst würde, weil dieser Zeitraum gar nicht geprüft wurde.

- `.env.example`/`sensir.md`: neuer Default `DEFAULT_WINDOW_START=08:00`,
  `DEFAULT_WINDOW_END=22:00` — deckt die wachen Stunden ab.
- Live auf der Synology übernommen (gilt für alle drei Haushalte, da bisher
  keiner ein eigenes `ObservationWindow` konfiguriert hat).

### Fix: zweites Tuya-Kameramodell nutzt anderen Bewegungs-Code

Nach dem Fix für `movement_detect_pic` (Eintrag unten) meldete eine
*zweite*, echte Kamera (batteriebetriebenes Solar-Modell, anderer
`productId`) weiterhin keine Bewegung, obwohl Messaging Rule und Camera
Service laut Tuya-Konsole aktiv waren. Live-Diagnose (temporäres
Debug-Logging, Details in
[`docs/tuya-camera-motion-troubleshooting.md`](docs/tuya-camera-motion-troubleshooting.md))
zeigte: dieses Modell schläft zwischen PIR-Auslösungen und meldet Bewegung
über den DP **`wireless_awake`** (`true` beim Aufwachen), nicht über
`movement_detect_pic` — Tuyas DP-Schema für "Bewegung erkannt" ist nicht
einheitlich über Kameramodelle hinweg.

- `app/ingest/normalize.py`: `wireless_awake` zu `_TUYA_MOTION` ergänzt
  (normaler `_truthy()`-Pfad, `false` beim Einschlafen löst nichts aus).
- Neuer Test `test_tuya_camera_wireless_awake`.
- Temporäres Debug-Logging (Commit `73bfebe`) wieder entfernt.

### Fix: automatischer Neustart bei stillem Einfrieren des Backends

Live beobachtet (2026-09-28): der Backend-Prozess fror nach einem
DNS-Ausfall offenbar komplett ein — kein Absturz, aber alle Hintergrund-
Threads (Shelly-Polling, APScheduler, Tuya-Pulsar) standen über zwei
Stunden lang unbemerkt still, während der HTTP-Server selbst weiter
normal auf Anfragen antwortete (`docker ps` zeigte "running", `GET /`
lieferte 200 OK) — dadurch blieben auch die Ergebnisse aus der
Tuya-Kamera-Fehlersuche vom vorherigen Eintrag unbestätigt, bis der
Container manuell neu gestartet wurde.

- Neues `app/health.py`: unabhängiger Minuten-Heartbeat-Job
  (`scheduler.py`) + `GET /healthz` (503, sobald der Heartbeat älter als
  5 Minuten ist).
- `backend/Dockerfile`: `HEALTHCHECK` gegen `/healthz`.
- `docker-compose.yml`: neuer `autoheal`-Sidecar (`willfarrell/autoheal`),
  startet den `backend`-Container automatisch neu, sobald der
  Docker-Healthcheck "unhealthy" meldet — Docker selbst tut das bei einem
  reinen Healthcheck-Fail nicht von sich aus.
- `sensir.md` 8.1 (neu).

### Neu: ausführliches Troubleshooting-Dokument für Tuya-IPC-Kameras

[`docs/tuya-camera-motion-troubleshooting.md`](docs/tuya-camera-motion-troubleshooting.md) —
Schritt-für-Schritt-Beschreibung (mit jedem Klick in der Tuya-Konsole) der
Fehlersuche unten, für den Fall, dass sie nochmal reproduziert werden muss
(neues Projekt, andere Kamera). Aus `README.md` und `sensir.md` 4.2 verlinkt.

### Fix: Tuya-IPC-Kamera-Bewegungsalarme kommen jetzt an

Root Cause (nach ausführlicher Live-Fehlersuche, 2026-09-25): im Tuya-Projekt
existierte **keine Messaging Rule für die Production-Umgebung** — ohne Regel
liefert Pulsar grundsätzlich gar keine Nachrichten, unabhängig vom
Gerätetyp. Zusätzlich brauchen IPC-Kameras eine eigene Service-Freischaltung
(„Camera Service", Free Trial) und melden Bewegung über einen anderen
DP-Code (`movement_detect_pic`) und ein anderes Pulsar-Nachrichtenformat
(`bizData`/`properties` statt `data`/`status`) als normale Tuya-Geräte.

- `app/ingest/tuya.py`: `_on_pulsar()` versteht jetzt beide Nachrichtenformen
  (`data`/`status` **und** `bizData`/`properties`).
- `app/ingest/normalize.py`: neuer `_TUYA_MOTION_EVENT`-Codepfad für
  event-only-DPs wie `movement_detect_pic` (kein An/Aus-Wert wie bei
  normalen PIR-Meldern - das bloße Eintreffen zählt als Bewegungsereignis).
- Neuer Test `test_tuya_camera_movement_detect_pic`.
- `sensir.md` 4.2 um die komplette Diagnose ergänzt (Messaging Rules
  Test-/Production-Trennung, Camera-Service-Abo, Nachrichtenformat).

### sensir-card v1.3.0: Kacheln starten zugeklappt, kleiner Auf-/Zu-Pfeil

Feedback nach v1.2.0: die immer sichtbare Ereignisliste war zu viel auf
einen Blick. Kacheln zeigen jetzt standardmäßig nur den Status; ein kleiner
Pfeil rechts klappt die letzten Ereignisse separat auf/zu (Zustand pro
Karte, kein Neuladen). Klick auf den Haushaltsnamen öffnet weiterhin die
volle sensir-Seite in neuem Tab — beides jetzt getrennte Klickflächen
innerhalb derselben Kachel statt einem einzigen `<a>` über die ganze Karte.

### sensir-card v1.2.0: letzte Ereignisse statt Sensoren/Kontakte

Auf Nutzerwunsch die aufklappbare Sensoren/Kontakte-Ansicht aus v1.1.0
wieder entfernt — stattdessen zeigt jede Haushalts-Kachel direkt (kein
Klick nötig) die letzten `event_limit` Ereignisse (Standard 10), und ein
Klick auf die Kachel öffnet wieder die vollständige sensir-Seite in einem
neuen Tab (wie in v1.0.0).

- Neuer Endpunkt `GET /api/households/{id}/events?limit=` — die
  Ereignis-Abfrage aus der Web-Detailseite (`app/web/routes.py`) nach
  `status_service.recent_events()` extrahiert und geteilt, statt dupliziert.

### sensir-card v1.1.0: Sensoren/Kontakte direkt in der Karte aufklappbar

Klick auf eine Haushalts-Kachel öffnete bisher extern die volle sensir-Seite
(neuer Tab, Kontextwechsel raus aus Home Assistant). Jetzt klappt ein Klick
Sensoren + Kontakte direkt in der Karte auf; der externe Link bleibt als
Fallback für Aktionen, die die Karte bewusst nicht dupliziert (Zeitfenster
bearbeiten, Testnachricht senden, Sensor anlegen).

- `GET /api/sensors` bekommt einen optionalen `?household_id=`-Filter
  (vorher immer alle Sensoren aller Haushalte).

### Home Assistant Lovelace-Karte (`www/sensir-card.js`)

Neue Custom Card für Home Assistant: Ampel-Übersicht aller sensir-Haushalte
direkt in einem HA-Dashboard, analog zur sensir-eigenen Web-Oberfläche.
Fragt die sensir-REST-API direkt aus dem Browser ab (kein eigener
Home-Assistant-Custom-Component nötig), pollt periodisch neu, Klick öffnet
die sensir-Haushaltsseite. Setup/Konfiguration siehe `sensir.md` 9.1.

- `CORS_ALLOW_ORIGINS` (neue Setting in `app/config.py`/`.env`): Komma-Liste
  erlaubter Browser-Origins, per FastAPI `CORSMiddleware` nur auf GET
  beschränkt — leer per Default (kein CORS).

### Wöchentlicher CSV-Datenexport per Telegram (für eigenes ML-Training)

Neues `app/export.py`: einmal pro Woche (Standard: sonntags 5 Uhr UTC,
`WEEKLY_EXPORT_*`-Settings) bekommt jeder aktive Haushalt eine CSV mit allen
Sensor-Rohereignissen der letzten 7 Tage per Telegram (`sendDocument`) an
alle aktiven Kontakte mit `telegram_chat_id` geschickt — Grundlage für
eigenes ML-Training außerhalb des eingebauten KernelDensity-Modells.

- CSV-Format (eine Zeile pro Ereignis): `received_at_utc`,
  `received_at_local`, `sensor_id`, `sensor_name`, `sensor_kind`,
  `sensor_external_id_or_topic`, `event_kind`, `value`, `safety`.
- `POST /api/households/{id}/export?days=7` löst den Export sofort aus
  (Testen/außerhalb des Wochenrhythmus), statt auf den Scheduler zu warten.
- `alerting/telegram.py`: neue `send_telegram_document()`.
- Jeder Versand landet in `alert_log`, analog zur Kontakt-Testnachricht.

### Dashboard: Auto-Refresh, Zeitfenster-Formular korrigiert

- **Auto-Refresh**: alle Seiten laden sich per `<meta http-equiv="refresh">`
  alle 60s automatisch neu (`base.html`, per Page mit `{% block refresh %}`
  überschreibbar/abschaltbar) — vorher musste man manuell neu laden, um
  neue Ereignisse/Alarme zu sehen.
- **Fix Zeitfenster-Formular verschoben**: die "Zeitfenster hinzufügen"-
  Formularfelder standen in anderer Reihenfolge als die Tabellenspalten
  darüber (z. B. Wochentag-Auswahl unter "Min. Aktionen") und sahen dadurch
  verrutscht aus, obwohl Formular und Tabelle technisch unabhängig sind.
  Felder umsortiert (Wochentag/Von/Bis/Min. Aktionen) und mit `<label>`
  versehen, damit es auch ohne zufällige Spalten-Ausrichtung eindeutig ist.

### Fix: Zeitzone bei Ereignis-Anzeige + Sensor-Name in der Tabelle

`SensorEvent.received_at` liegt in der DB als UTC, wurde im Dashboard aber
ohne Umrechnung auf die Haushalts-Zeitzone angezeigt — live beobachtet:
Shelly-App zeigte für eine Bewegung 20:09 Lokalzeit, das Dashboard 18:10
(dasselbe Ereignis, 2h Differenz durch fehlende UTC→Lokalzeit-Umrechnung,
sah aus wie eine veraltete/verpasste Auswertung). Fix zentral in
`status_service.compute_status()` (`last_event_at`) und in der
Haushalts-Detailseite (`recent_events`).

Außerdem: die Tabelle "Letzte Ereignisse" (vorher "Letzte
Fernbedienungs-Ereignisse") zeigt jetzt den **Sensornamen** und die
**Ereignis-Art** (`kind`) pro Zeile — vorher nur `protocol`/`data_hex`,
die außerhalb der IR-Bridge-Quelle immer leer waren und bei Tuya/Shelly-
Ereignissen eine leere Tabelle vortäuschten.

### Fix: Tuya-Geräte-Discovery (`/v1.0/users/{uid}/devices` abgeschaltet)

`GET /api/sources/tuya/devices` lieferte immer `[]`: der genutzte Endpunkt
`/v1.0/users/{uid}/devices` existiert für neuere Tuya-Projekte (Space-
Berechtigungsmodell) nicht mehr — `code 1106 "permission deny"`, auch mit
korrekter UID (per Tuya-API-Explorer verifiziert). Umgestellt auf die
projektbezogene `GET /v2.0/cloud/thing/device` (mit Pagination,
`page_size<=20`), braucht keine App-Account-UID mehr. Gefunden und live
gegen ein echtes Tuya-Konto verifiziert.

### Notrufknopf: sofortiger Alarm

- Neues `Sensor.config["emergency"] = true` — jedes Ereignis dieses Sensors
  gilt als `safety=True` (wie Rauch/Gas), unabhängig vom erkannten `kind`.
- Sicherheitsalarme (Rauch/Gas, jetzt auch Notruftaster) lösen jetzt sofort
  beim Empfang aus (`send_immediate_safety_alert`, aus
  `app.ingest.sink.record_events` aufgerufen), statt bis zu
  `CHECK_INTERVAL_MINUTES` auf den nächsten periodischen Scheduler-Tick zu
  warten. Der periodische Check bleibt als Fallback-Sicherheitsnetz.
- `PATCH /api/sensors/{id}` ergänzt (fehlte bisher — nur GET/POST/DELETE
  waren da), zum Ändern von `name`/`config`/`is_active` ohne den Sensor
  löschen und neu anlegen zu müssen.

### MQTT-Broker: extern statt selbstgehostet

Die IR-Bridge-Quelle braucht einen Broker, den sowohl die Tasmota-Geräte in
den (mehreren, räumlich getrennten) Haushalten als auch das Backend erreichen
— ein per Docker Compose auf der Synology mitgehosteter Mosquitto ist dafür
ungeeignet, da dort kein Port-Forwarding eingerichtet ist und mehrere externe
Haushalte ihn ohnehin nicht erreichen könnten.

- `docker-compose.yml`: `mosquitto`-Service entfernt, `backend` verbindet
  sich direkt (ausgehend) zu einem extern konfigurierten Broker über
  `MQTT_HOST`/`MQTT_PORT` aus `.env`.
- Repo aufgeräumt: `mosquitto/` (Config/Datenverzeichnisse) und
  `scripts/create_mqtt_user.sh` entfernt (waren nur für den lokalen Broker).
- Ein gemeinsamer MQTT-Benutzer für alle Haushalte, Trennung über
  eindeutige `mqtt_topic`-Namen pro Sensor — **keine** Broker-ACLs, siehe
  `sensir.md` Abschnitt 9 für die daraus resultierende Sicherheitslücke.
- README/`sensir.md` (Abschnitte 2, 4.1, 7, 8, 9, 10) entsprechend
  aktualisiert.

### Mehrere Haushalte / Telegram-Kontakte: Pause, Priorität, Testnachricht, CRUD

Architektur für den Mehr-Haushalt-Betrieb mit gemeinsamem Tuya-/Shelly-Konto
abgerundet, plus Synology-taugliche Volume-Planung.

- **`Household.is_active`** (Migration `0003_household_active`, Default
  `true`): pausiert Zeitfenster-Auswertung, ML-Training und alle Alarme
  (inkl. Rauch/Gas-Sofortalarme) für einen Haushalt, ohne ihn oder seine
  Historie zu löschen (z. B. während eines Klinikaufenthalts). Umschalten
  über Dashboard-Button oder `PATCH /api/households/{id}`.
- **`Contact.priority`**: Kontaktlisten (API + Dashboard) sind jetzt danach
  sortiert (0 = zuerst benachrichtigt). Vorerst reine Sortierung — bei einem
  Alarm werden weiterhin alle aktiven Kontakte gleichzeitig benachrichtigt,
  keine Eskalationsstufen.
- **Kontakt-Testnachricht:** `POST /api/households/{id}/contacts/{id}/test`
  (und Dashboard-Button) schickt sofort eine Telegram-Testnachricht an einen
  Kontakt, unabhängig von Zeitfenstern, protokolliert in `alert_log`.
- **CRUD abgerundet:** `PATCH`/`DELETE` jetzt auch für Haushalte, Kontakte
  und Beobachtungsfenster (`api/households.py`, `api/contacts.py`,
  `api/windows.py`); manuelles Bearbeiten eines Fensters setzt
  `source=manual`.
- **Dashboard:** Pause-Toggle und "(pausiert)"-Kennzeichnung je Haushalt,
  gedimmte Karten für pausierte Haushalte (`.status-paused`), Prioritäts-Feld
  im Kontaktformular, "Testnachricht senden"-Button pro Kontakt.
- **Docker-Volumes → Bind-Mounts:** `postgres`- und `ml_models`-Daten liegen
  jetzt unter `./data/postgres` bzw. `./data/ml_models` statt in benannten
  Docker-Volumes, damit Synology Hyper Backup/Snapshot Replication den
  Projektordner als Ganzes sichern kann. Siehe `sensir.md` Abschnitt 8.1 für
  die empfohlene Ordnerstruktur und die Migrationsanleitung vom alten
  Named-Volume-Stand.

### Multi-Source-Backend

Das Backend ist von "nur IR-Bridge" auf **drei austauschbare Sensor-Quellen**
umgebaut. Ein Deployment, ein `config`/`.env`, ein ML-Modell über alle Sensoren
eines Haushalts.

- **Datenmodell:** `IrEvent` → generisches `SensorEvent` (`kind`, `value`,
  `safety`). `Sensor` bekommt `kind` (`ir_bridge`/`tuya`/`shelly`),
  `external_id` (Cloud-Geräte-ID), `config` (JSON), `last_seen_at`.
  `mqtt_topic` ist jetzt optional. Migration `0002_multi_source`.
- **Ingest-Schicht** (`app/ingest/`):
  - `registry.py` startet die per ENV aktiven Quellen.
  - `mqtt_ir.py` — die bisherige MQTT/Tasmota-Anbindung, jetzt als Quelle.
  - `tuya.py` — Tuya Cloud: Status-Polling + Pulsar-Echtzeit-Stream.
  - `shelly.py` — Shelly Cloud: Status-Polling + Cloud-WebSocket.
  - `normalize.py` — Tuya-/Shelly-Statuscodes → kanonische Ereignisse,
    Flankenerkennung für Steckdosen, Rauch/Gas → `safety`.
- **Alerting:** `engine.py` prüft weiterhin die Beobachtungs-Zeitfenster
  (jetzt über alle `SensorEvent`s), plus **sofortige Rauch-/Gas-Alarme**
  unabhängig vom Zeitfenster.
- **ML:** `window_model.py` unverändert im Prinzip, zählt nun alle
  Nicht-Safety-`SensorEvent`s.
- **API:** `POST /api/sensors` akzeptiert `kind`/`external_id`/`config`;
  neu `GET /api/sources/{tuya,shelly}/devices` (Cloud-Geräte-Discovery),
  `DELETE /api/sensors/{id}`.
- **Config/Deploy:** `TUYA_*` / `SHELLY_*` / `MQTT_ENABLED` in `.env`;
  Mosquitto im Compose als optional markiert.

### Offen

- Pulsar-/Shelly-WebSocket-Nachrichtenformat gegen echte Geräte verifizieren.
- Tuya-Trial-Kontingent verlängern (läuft nach ~1 Monat ab).
- Tests für Ingest/Normalize.
