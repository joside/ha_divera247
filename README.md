# ha_divera247 – DIVERA 24/7 für Home Assistant

[![Validate](https://github.com/joside/ha_divera247/actions/workflows/validate.yml/badge.svg)](https://github.com/joside/ha_divera247/actions/workflows/validate.yml)
[![Tests](https://github.com/joside/ha_divera247/actions/workflows/tests.yml/badge.svg)](https://github.com/joside/ha_divera247/actions/workflows/tests.yml)
[![HACS Default](https://img.shields.io/badge/HACS-Default-41BDF5.svg)](https://hacs.xyz/)

> Inoffizielle Integration, nicht mit der DIVERA GmbH verbunden.

Diese Integration bindet [DIVERA 24/7](https://www.divera247.com/) in Home Assistant ein.
Neue Einsätze kommen per WebSocket in Echtzeit an und stehen als Sensoren und als Event
für Automationen bereit.

## Installation

**Über HACS (empfohlen):** Die Integration ist im Standardkatalog von HACS. In HACS nach
„Divera247 Integration“ suchen, herunterladen und Home Assistant neu starten. Oder direkt:

[![In HACS öffnen](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=joside&repository=ha_divera247&category=integration)

**Manuell:** Den Ordner `custom_components/ha_divera247` in dein `custom_components`-Verzeichnis
kopieren und Home Assistant neu starten.

## Einrichtung

*Einstellungen → Geräte & Dienste → Integration hinzufügen → „Divera247 Integration“*

- **Accesskey:** dein persönlicher oder Einheits-Accesskey aus der DIVERA-Web-App
  (Einstellungen → Debug → API). Er wird beim Einrichten geprüft.
- **Abfrageintervall:** in Sekunden (10–3600, Standard 60). Lässt sich später über
  „Konfigurieren“ ändern.

- **Gruppenfilter (optional, unter „Konfigurieren“):** Die Integration liest die Gruppen
  deiner Einheit aus DIVERA (`/api/v2/pull/all`) und zeigt sie als Auswahlliste mit Namen.
  Ausgewählte Gruppen schalten `Einsatz aktiv` ein, keine Auswahl = alle Alarme.
  Gefiltert wird auf das Alarmfeld `group`. Enthält es andere Nummern als die Liste
  (z. B. RIC-basierte IDs), können diese direkt ins Auswahlfeld getippt werden. Liefert
  DIVERA für deinen Accesskey keine Gruppen, erscheint stattdessen ein Textfeld für
  kommagetrennte IDs.

Wird der Accesskey ungültig, fordert Home Assistant automatisch zur Neuanmeldung auf.
Den Accesskey wechseln kannst du jederzeit über **⋮ → Neu konfigurieren** an der Integration,
ohne sie zu löschen. Fehlen Alarme, nimm den Einheits-Accesskey: Ein persönlicher
Accesskey sieht nur Alarme, bei denen du selbst alarmiert wurdest.

## Echtzeit per WebSocket

Zusätzlich zum Abfrageintervall verbindet sich die Integration mit dem WebSocket von
DIVERA (`wss://ws.divera247.com/ws`). Meldet DIVERA dort eine Änderung, wird der Alarm
sofort per REST abgerufen – neue Einsätze kommen also ohne Wartezeit an. Solange die
Verbindung steht, wird nur noch alle 5 Minuten (oder seltener, falls so eingestellt)
zur Sicherheit abgefragt; bricht sie ab, gilt wieder das eingestellte Intervall und die
Verbindung wird automatisch neu aufgebaut. Ob der WebSocket steht, zeigt die
Diagnose-Entität `Push-Verbindung`.

Der WebSocket ist nicht offiziell dokumentiert. Lehnt DIVERA ihn für deinen Accesskey
ab, läuft die Integration einfach per Abfrage weiter.

## Event für Automationen

Bei jedem neuen Einsatz feuert die Integration das Event `ha_divera247_new_alarm`
(nicht für den Einsatz, der beim Start schon vorhanden war). Daten: `id`, `title`,
`text`, `address`, `latitude`, `longitude`, `priority`, `groups`, `group_names`,
`matches_group_filter`, `date`, `entry_id`.

```yaml
triggers:
  - trigger: event
    event_type: ha_divera247_new_alarm
    event_data:
      matches_group_filter: true
```

## Entitäten

| Entität | Inhalt |
|---|---|
| `sensor.divera247_letzter_einsatz` | Stichwort des letzten Einsatzes |
| `binary_sensor.divera247_push_verbindung` | Diagnose: `verbunden`, solange der DIVERA-WebSocket steht |
| `binary_sensor.divera247_einsatz_aktiv` | `an`, solange der letzte Einsatz offen und höchstens 60 Minuten alt ist. Fehlt ein auswertbarer Zeitstempel, gilt ein offener Einsatz als aktiv (lieber einmal zu viel als gar nicht alarmieren). |

Attribute Sensor: `id`, `text`, `address`, `latitude`, `longitude`, `priority`, `closed`, `groups`, `group_names`, `date`, `ts_update`.

Attribute Binärsensor: `id`, `title`, `groups`, `group_filter`, `matched_groups`, `matched_group_names`.

## Entwicklung

```bash
pip install -r requirements_test.txt
pytest
```

## Datenschutz

Der Accesskey wird nur in der Home-Assistant-Konfiguration gespeichert und ausschließlich
an `app.divera247.com` gesendet. Der WebSocket `ws.divera247.com` erhält nur ein
kurzlebiges Token, das die Integration dort abruft, nicht den Accesskey. Alarmtexte können personenbezogene Daten enthalten –
überlege, wo du sie anzeigen oder ansagen lässt.
