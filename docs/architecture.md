# Architektur

## 1. Überblick

Pixelwand ist ein **einzelner Kernprozess** (Python, asyncio), der eine virtuelle Leinwand rendert
und auf einen oder mehrere Outputs schreibt. Inhalte liefern **Plugins**, auch die mitgelieferten.
Zeit- und Ereignissteuerung übernehmen **Scheduler** und **Rule Engine**, die Daten kommen aus
**Home Assistant**.

```
                    ┌──────────────────────── Home Assistant ────────────────────────┐
                    │  States / Events (WebSocket)          MQTT Broker (Discovery)  │
                    └───────────┬───────────────────────────────────┬────────────────┘
                                │                                   │
┌───────────────────────────────▼───────────────────────────────────▼──────────────────┐
│ pixelwand-Kern                                                                         │
│                                                                                      │
│  ┌────────────┐   ┌──────────────┐   ┌───────────────────┐   ┌────────────────────┐  │
│  │ HA-Client  │──▶│  State-Cache │──▶│  Rule Engine      │──▶│  Scheduler /       │  │
│  │ (WS/REST)  │   │  + Event-Bus │   │  (Trigger, Bed.)  │   │  Playlist-Manager  │  │
│  └────────────┘   └──────┬───────┘   └───────────────────┘   └─────────┬──────────┘  │
│  ┌────────────┐          │                                             │             │
│  │ MQTT       │◀────────▶│                                             ▼             │
│  │ Discovery  │          │            ┌──────────────────────────────────────────┐   │
│  └────────────┘          └───────────▶│ Compositor (Frame-Loop)                  │   │
│  ┌────────────┐                       │  • aktive Szene + Übergang               │   │
│  │ Web-UI /   │◀── Vorschau ──────────│  • Overlays: Notifications, Statusleiste │   │
│  │ REST-API   │─── Befehle ──────────▶│  • Helligkeit, Nachtmodus, ABL           │   │
│  └─────┬──────┘                       └──────▲─────────────────┬─────────────────┘   │
│        │                                     │ Shared Memory   │ RGB-Frame (numpy)   │
│  ┌─────▼──────────────┐                ┌─────┴──────────┐   ┌──▼─────────────────┐   │
│  │ Plugin-Manager     │──── startet ──▶│ Plugin-Hosts   │   │ Output-Schicht     │   │
│  │ (Store, Install,   │                │ (je Code-Plugin│   │ HUB75 · Simulator  │   │
│  │  Updates, Rechte)  │◀──── RPC ─────▶│  ein Prozess)  │   │ WebPreview · DDP   │   │
│  └────────────────────┘                └────────────────┘   └──┬──────────────┬──┘   │
└────────────────────────────────────────────────────────────────┼──────────────┼──────┘
                                                                 ▼              ▼
                                                     RB-MATRIXCTRL (3× HUB75)   weitere Pis / ESP32 / WLED
```

## 2. Software-Stack

| Schicht | Wahl | Begründung |
|---|---|---|
| OS | Raspberry Pi OS Lite 64-bit (Bookworm) | Stabil, hzeller-Bibliothek erprobt |
| Panel-Treiber | [hzeller/rpi-rgb-led-matrix](https://github.com/hzeller/rpi-rgb-led-matrix) mit Python-Bindings | Standard für HUB75 am Pi; der Refresh läuft in einem C++-Thread und ist **unabhängig vom Python-GIL** ([ADR-0002](adr/0002-hzeller-driver.md)) |
| Sprache | Python 3.11+, asyncio | [ADR-0001](adr/0001-python-asyncio.md) |
| Rendering | Pillow + numpy | Pixelarbeit läuft in C; ~25k Pixel bei 30–60 fps |
| Fonts | BDF-Pixelfonts, TTF ohne Antialiasing | Bei 3 mm Pitch sind Pixelfonts schärfer |
| Icons | Eigene + freie Sets (z. B. pixelarticons, MIT) | Saubere Lizenzlage |
| Medien | PyAV (ffmpeg) | GIF/APNG/MP4, vorab auf Zielgröße skaliert und gecacht |
| Konfiguration | YAML + pydantic + watchfiles | Validierung, Hot-Reload |
| HA lesen | Eigener WebSocket-Client (aiohttp) | [home-assistant.md](home-assistant.md) |
| HA steuern | MQTT Discovery (aiomqtt), TLS + x.509-Client-Zertifikate | Display erscheint automatisch als Gerät, [ADR-0006](adr/0006-mqtt-mtls.md) |
| Templates | Jinja2 (sandboxed) | Gleiche Syntax wie in HA |
| Plugins | Eigener Plugin-Host pro Code-Plugin, Shared Memory + JSON-RPC über Pipes | [ADR-0004](adr/0004-out-of-process-plugins.md), [plugins.md](plugins.md) |
| Store | Git-basierter, signierter Index | [ADR-0005](adr/0005-git-based-plugin-registry.md) |
| Web | FastAPI + WebSocket-Vorschau, HTMX (später ggf. Svelte) | |
| Tooling | uv, ruff, mypy, pytest, pre-commit, GitHub Actions | |
| Deployment | systemd (nativ), Watchdog, Sandboxing | GPIO-Timing und Root-Init sind nativ einfacher |

## 3. Komponenten

### 3.1 Virtuelle Leinwand und Layout

Szenen zeichnen **immer auf eine virtuelle Leinwand**, wo die Pixel physisch landen, bestimmt
allein die Layout-Konfiguration ([ADR-0003](adr/0003-virtual-canvas.md)):

- Pro Panel: **Ausgang** (parallele Kette 0–2), **Index in der Kette**, **Position (x, y)**, **Rotation**.
- `layout/geometry.py` berechnet daraus Kettenlänge, Zahl der Ausgänge, die Größe der Leinwand und eine
  **Indextabelle**, mit der jeder Frame per numpy in den physischen Framebuffer umsortiert wird.
  Das kostet nur Mikrosekunden und ist unabhängig von der Version der hzeller-Bibliothek.
- Ungleich lange Ketten sind möglich: Die längste Kette bestimmt `chain`, nicht belegte Plätze bleiben dunkel.
- Freie Anordnung mit Lücken, Rotation und Spiegelung, dazu Presets (`grid`) und ein Layout-Editor
  mit Identifizierungsmodus in der Web-UI (siehe [configuration.md](configuration.md#flexibles-layout)).
- Über den **DDP-Output** lässt sich die Leinwand auf mehrere Geräte verteilen.

### 3.2 Compositor

- Fester Frame-Takt (Standard 60 fps), Double-Buffering per `SwapOnVSync`.
- Schichten: aktive Szene → Übergang → Overlays (Notifications, Statusleiste) → Nachbearbeitung
  (Helligkeit, Gamma, ABL).
- **Frame-Budget-Überwachung:** Szenen, die zu langsam rendern, werden protokolliert und bei
  Bedarf übersprungen.

### 3.3 Szenen

Szenen stammen immer aus Plugins (siehe [plugins.md](plugins.md)). Mitgeliefert wird ein Basis-Paket:

| Typ | Beispiele |
|---|---|
| Dashboard | Raster-/Flex-Layout aus Widgets, Werte per Jinja an HA-Entities gebunden |
| Widgets | Uhr (morphing digits), Wetter, Entity-Wert mit Icon, Sparkline, Energiefluss, Kalender |
| Animationen | Plasma, Feuer, Matrix-Regen, Sternenfeld, Game of Life, Metaballs |
| Medien | GIF/APNG/MP4, Slideshow |
| Extern | DDP-/E1.31-Empfänger, damit WLED, LedFx oder xLights das Display bespielen können |
| Notification | Icon + Lauftext, Farbe, Dauer, Priorität |

**Übergänge:** Crossfade, Slide, Wipe, Pixel-Dissolve, Zoom (ebenfalls als Plugin erweiterbar).

### 3.4 Scheduler und Rule Engine

Drei Ebenen, nach Priorität:

1. **Interrupts:** Notifications und Event-Szenen mit `priority`, `duration`, `queue`/`replace`.
   Danach wird die Playlist an der unterbrochenen Stelle fortgesetzt.
2. **Aktive Playlist**, abhängig von Zeitplan und Zuständen (Tag/Nacht, Anwesenheit, TV läuft …).
3. **Rotation** innerhalb der Playlist mit Dauer pro Eintrag und optionaler `when`-Bedingung.

### 3.5 Strombegrenzung (ABL)

Pro Frame wird die Leistung geschätzt: k × Σ(Subpixel/255) + Ruheleistung, gesamt und je Netzteil.
Überschreitet ein Wert sein Limit, wird der Frame geglättet herunterskaliert. Anzahl und Leistung
der Netzteile sind frei konfigurierbar, die Limits zur Laufzeit über Web-UI, HA oder MQTT
änderbar. `k` wird einmalig mit einem Weißbild kalibriert
(siehe [configuration.md](configuration.md#strombegrenzung)).

### 3.7 Sicherheit

- **MQTT** ausschließlich über TLS, Authentifizierung per **x.509-Client-Zertifikat** (mTLS)
  ([ADR-0006](adr/0006-mqtt-mtls.md), [home-assistant.md](home-assistant.md#mqtt-mit-tls-und-x509)).
- **HA-WebSocket** über `wss://` mit Prüfung des Serverzertifikats (eigene CA möglich).
- **Web-UI** optional über HTTPS mit eigenem Zertifikat, Zugang per Login oder Client-Zertifikat.
- **Zertifikate, Schlüssel und Tokens** liegen unter `/etc/pixelwand/pki/` bzw. `secrets.yaml`,
  lesbar nur für den Dienstbenutzer. **Plugin-Hosts haben keinen Zugriff** darauf, sie
  sprechen nur über den Berechtigungs-Proxy des Kerns.

### 3.6 Outputs

| Output | Zweck |
|---|---|
| `hub75` | RB-MATRIXCTRL über hzeller |
| `simulator` | Pygame-Fenster für die Entwicklung auf dem Mac/PC |
| `webpreview` | Live-Bild in der Web-UI (komprimiert, gedrosselt) |
| `ddp` | Netzwerk-Ausgabe an weitere Geräte (später) |

## 4. Projektstruktur

```
LED-Matrix/
├── pyproject.toml
├── config/                  # display.yaml, scenes.yaml, playlists.yaml, plugins.yaml, secrets.yaml
├── src/pixelwand/
│   ├── __main__.py          # CLI (Typer): run, plugin …, config validate
│   ├── app.py               # Wiring, Lifecycle, Signal-Handling
│   ├── config/              # pydantic-Modelle, Loader, Hot-Reload
│   ├── layout/              # Panels → virtuelle Leinwand, Remap, hzeller-Optionen
│   ├── core/                # Canvas, Compositor, Frame-Loop, Transitions, ABL, Fonts, Icons
│   ├── outputs/             # hub75, simulator, webpreview, ddp
│   ├── engine/              # scheduler, playlist, rules, templates
│   ├── integrations/        # ha_ws, ha_history, mqtt_discovery
│   ├── plugins/             # manager, registry, installer, host, sandbox, rpc, shm
│   └── web/                 # FastAPI, Vorschau, Store-UI
├── sdk/                     # pixelwand-sdk (eigenes Paket, stabile Plugin-API)
├── plugins/                 # mitgelieferte Plugins (core-scenes, core-widgets, core-icons)
├── deploy/                  # systemd-Units, install.sh, Boot-Konfiguration
├── tests/                   # unit/, integration/, snapshots/
└── docs/
```

## 5. Performance-Budget (Pi 4, 6 Panels)

- Der hzeller-Refresh belegt einen isolierten Kern (`isolcpus=3`). 3 Ketten à 2 Panels sind
  für den Pi 4 gut machbar. Den Refresh in M0 mit `--led-show-refresh` messen.
- Renderer: Ziel 60 fps für einfache Szenen, ≥ 30 fps für aufwendige.
  Statische Dashboard-Teile werden gecacht und nur bei State-Änderungen neu gezeichnet.
- Plugin-Hosts nutzen die übrigen Kerne, Frames werden per Shared Memory ohne Kopie übergeben.
- Reicht Python irgendwo nicht: einzelne Effekte mit numba oder als C-Extension umsetzen.
