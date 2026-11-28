# Konfiguration

Die Konfiguration liegt als YAML in `config/`. Sie wird mit pydantic validiert und bei
Änderungen automatisch neu geladen (Hot-Reload). Fehlerhafte Änderungen werden abgelehnt,
die letzte gültige Konfiguration bleibt aktiv.

| Datei | Inhalt |
|---|---|
| `display.yaml` | Hardware, Panels, Layout, Strom |
| `scenes.yaml` | Szenen und Dashboards |
| `playlists.yaml` | Playlists, Zeitplan, Regeln |
| `pixelwand.yaml` | Web-UI, Plugin-Quellen, Testwerte ohne Home Assistant (`dev_states`) |
| `homeassistant.yaml` | URL und Token für Home Assistant |
| `mqtt.yaml` | Broker, TLS, x.509-Zertifikate (siehe [home-assistant.md](home-assistant.md#mqtt-mit-tls-und-x509)) |
| `secrets.yaml` | HA-Token, Schlüsselpasswort (nicht im Git) |

Zertifikate und Schlüssel liegen nicht in `config/`, sondern unter `/etc/pixelwand/pki/`.

Prüfen ohne Neustart: `pixelwand config validate`

## display.yaml

```yaml
hardware:
  mapping: regular            # hzeller --led-gpio-mapping; für RB-MATRIXCTRL zu verifizieren
  chain_order: far_first      # near_first, falls der Identifizierungsmodus die Kette verkehrt herum zeigt
  slowdown_gpio: 3            # Pi 4: 2–4
  pwm_bits: 8
  pwm_lsb_nanoseconds: 130
  limit_refresh_hz: 0         # 0 = unbegrenzt
  brightness: 70

panel_type: { rows: 64, cols: 64, row_addr_type: 0, multiplexing: 0 }

# 3 Ausgänge × 2 Panels → Leinwand 192×128 (3 breit, 2 hoch)
panels:
  - { output: 0, index: 0, x: 0,   y: 0,  rotate: 0 }
  - { output: 0, index: 1, x: 64,  y: 0,  rotate: 0 }
  - { output: 1, index: 0, x: 128, y: 0,  rotate: 0 }
  - { output: 1, index: 1, x: 0,   y: 64, rotate: 0 }
  - { output: 2, index: 0, x: 64,  y: 64, rotate: 0 }
  - { output: 2, index: 1, x: 128, y: 64, rotate: 0 }

power:
  enabled: true
  max_watts: 180              # Gesamtlimit, zur Laufzeit änderbar (Web-UI, HA, MQTT)
  calibration:
    watts_per_panel_white: 40 # gemessene Leistung eines Panels bei Vollweiß, 100 % Helligkeit
    idle_watts_per_panel: 1.5
  supplies:                   # beliebig viele Netzteile, frei zugeordnet
    - { name: psu-a, panels: [0, 1, 2], max_watts: 100 }
    - { name: psu-b, panels: [3, 4, 5], max_watts: 100 }

outputs:
  - { type: hub75 }
  - { type: webpreview, fps: 15 }
```

`panels` bestimmt die Leinwandgröße und das Mapping vollständig. Für ein 6×1-Band reicht es,
die `x`/`y`-Werte zu ändern. Der Szenen-Code bleibt unverändert.

### Flexibles Layout

Die Panel-Anordnung ist frei, es gibt kein festes Raster:

- **Beliebige Positionen:** Panels dürfen versetzt, mit Lücken oder in L-/T-Form angeordnet sein.
  Die Leinwand ist das umschließende Rechteck, nicht belegte Flächen werden nicht ausgegeben.
- **Rotation** in 90°-Schritten pro Panel, optional **Spiegelung** (`flip: h|v`) für verkehrt montierte Module.
- **Beliebige Kettenlängen** pro Ausgang, auch ungleich lang. Die Zahl der Ausgänge (1–3) ergibt sich aus den Panels.
- **Andere Panelgrößen:** `panel_type` gilt für alle Panels einer Installation (Vorgabe der hzeller-Bibliothek).
  Unterschiedliche Größen sind über mehrere Geräte und DDP möglich.
- **Layout-Presets:** `grid` erzeugt Standardanordnungen ohne Einzelangaben:

  ```yaml
  layout:
    preset: grid
    columns: 3
    rows: 2
    wiring: rows-serpentine   # rows | rows-serpentine | columns | columns-serpentine
    outputs: 3
  ```

- **Layout-Editor in der Web-UI:** Panels per Drag-and-Drop anordnen und drehen.
  Der **Identifizierungsmodus** zeigt auf jedem physischen Panel Nummer, Ausgang, Kettenindex und
  einen Pfeil nach oben. So lässt sich die Verkabelung schnell zuordnen. Der Editor schreibt `display.yaml`.
- **Layoutwechsel zur Laufzeit:** Der Treiber wird kurz neu initialisiert (ca. 1 s Schwarzbild),
  die Szenen werden für die neue Leinwandgröße neu aufgebaut.

### Strombegrenzung

- Wird pro Frame berechnet: Strom ≈ Summe der Subpixel-Werte × Kalibrierfaktor + Ruheleistung, nach Gamma und Helligkeit.
- Es gelten **gleichzeitig** das Gesamtlimit und jedes Netzteil-Limit. Der strengste Wert bestimmt die Skalierung.
- Die Skalierung wird über ca. 200 ms geglättet, damit helle Szenen nicht pumpen.
- Limits sind **zur Laufzeit einstellbar**: Web-UI, `number.led_matrix_max_power` in HA oder MQTT.
- Kalibrierung: `pixelwand power calibrate --panel 0` zeigt Vollweiß auf einem Panel. Den gemessenen Wert trägst du ein.
- Der Sensor „Leistung“ in Home Assistant meldet die geschätzte Leistung gesamt und je Netzteil.
- `enabled: false` schaltet die Begrenzung ab. Das ist nur sinnvoll, wenn die Netzteile die Maximallast tragen.

## scenes.yaml

```yaml
scenes:
  home:
    type: core.dashboard
    layout: { columns: 3, rows: 2 }
    widgets:
      - { type: core.clock, cell: [0, 0], style: morph }
      - { type: core.weather, cell: [1, 0], entity: weather.home }
      - { type: core.value, cell: [2, 0], icon: thermometer,
          text: "{{ states('sensor.wohnzimmer_temperatur') | round(1) }}°" }
      - { type: core.energy_flow, cell: [0, 1], span: [2, 1],
          pv: sensor.pv_power, grid: sensor.grid_power, battery: sensor.battery_power }
      - { type: core.sparkline, cell: [2, 1], entity: sensor.pv_power, hours: 12 }

  plasma:   { type: core.plasma, speed: 0.6 }
  fire:     { type: core.fire }
  forecast: { type: de.example.weather-pro/forecast, entity: weather.home }   # aus einem Store-Plugin
  nyan:     { type: core.media, file: gifs/nyan.gif, fit: cover }   # relativ zu assets/
  doorbell: { type: core.notification, icon: bell, text: "Es klingelt!", color: "#ffaa00" }
```

`type` verweist immer auf eine Plugin-Komponente: `core.*` für mitgelieferte Plugins,
`<plugin-id>/<komponente>` für installierte.

## playlists.yaml

```yaml
playlists:
  day:
    transition: { type: core.slide, duration: 0.6 }
    items:
      - { scene: home, duration: 30 }
      - { scene: plasma, duration: 15 }
      - { scene: energy, duration: 20, when: "{{ states('sensor.pv_power') | float > 100 }}" }
      - { scene: nyan, duration: 10 }
  night:
    brightness: 10
    items:
      - { scene: clock_minimal, duration: 0 }   # 0 = dauerhaft

schedule:
  - { between: ["06:30", "23:00"], playlist: day }
  - { between: ["23:00", "06:30"], playlist: night }

rules:
  - trigger: { state: binary_sensor.tuerklingel, to: "on" }
    action: { show: doorbell, duration: 20, priority: 10 }
  - trigger: { event: pixelwand_notify }
    action: { notify: "{{ trigger.event.data }}" }
  - trigger: { state: media_player.wohnzimmer_tv, to: "playing" }
    action: { brightness: 20 }
  - trigger: { state: group.familie, to: "not_home" }
    action: { power: off }
```

## pixelwand.yaml

```yaml
web:
  host: 127.0.0.1              # für Zugriff aus dem Netz 0.0.0.0 und ein auth_token setzen
  port: 8080
  auth_token: !secret web_token

plugins:
  data_dir: var                # installierte Plugins, Plugin-Daten, Laufzeitwerte
  isolate: true                # Code-Plugins in eigenen Prozessen ausführen
  auto_update: notify          # off | notify | minor | all (siehe plugins.md, Abschnitt Updates)
  update_interval_hours: 12
  sources:
    - { name: official, url: https://sascha-hemi.github.io/pixelwand/plugins/index.json, key: RWRzGiWDXnB0i7w5S7Lzly8lKkuKCQBqdQ6ODOVbDp21WwgpCYTK+J8p }
    - { name: lokal, path: examples/plugins }

dev_states:                    # Testwerte, solange homeassistant.yaml fehlt
  sensor.pv_power: 2350
```

Alle YAML-Dateien im Ordner werden zusammengeführt. Dateien mit der Endung `.example.yaml` werden
ignoriert und dienen als Vorlage. Zur Laufzeit geänderte Werte (Helligkeit, Leistungslimits) stehen
in `<data_dir>/runtime.json` und haben Vorrang vor `display.yaml`.
