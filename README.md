# Pixelwand

**Steuersoftware für HUB75-LED-Matrizen am Raspberry Pi: Dashboards, Animationen und Home Assistant, erweiterbar über einen Plugin-Store.**

> Status: **Version 0.1.0, im Simulator lauffähig.** Auf echter Hardware noch nicht getestet
> (siehe [Roadmap](ROADMAP.md)).

**Projektseite mit Plugin-Store: <https://sascha-hemi.github.io/pixelwand/>** ·
**[Im Browser ausprobieren](https://sascha-hemi.github.io/pixelwand/simulator.html)**

![Beispiel-Dashboard auf 6 Panels](docs/images/dashboard.png)

## Funktionen

- **Beliebig viele Panels und Ausgänge:** bis zu 3 parallele HUB75-Ketten, beliebige Anordnung und Rotation, eine gemeinsame virtuelle Leinwand
- **Dashboards:** Uhr, Wetter, Energiefluss, Verlaufsdiagramme, Entity-Werte mit Icons
- **Animationen:** Plasma, Feuer, Matrix-Regen, Sternenfeld, Game of Life, Metaballs, GIF-Player
- **Automatischer Wechsel:** Playlists mit Zeitrotation, Zeitplänen und Bedingungen, Übergänge (Fade, Slide, Wipe …)
- **Home Assistant:** Live-States per WebSocket, Steuerung per MQTT Discovery, Benachrichtigungen mit Prioritäten
- **Plugin-Store:** Animationen, Widgets und Übergänge per Klick installieren, Code-Plugins laufen in eigenen Prozessen
- **Updates für Pixelwand selbst:** aus Home Assistant, Web-UI oder Kommandozeile, mit signierten Paketen, Test und Zurückrollen
- **Plugin-Updates:** manuell oder automatisch nach Richtlinie, mit Test der neuen Version und automatischem Zurückrollen
- **Web-UI:** Live-Vorschau, Szenenwahl, Nachrichten, Strombegrenzung, Layout-Editor, Store
- **Strombegrenzung:** Automatische Helligkeitsbegrenzung (ABL) passend zu den Netzteilen
- **Simulator:** Szenen und Plugins ohne Hardware auf Mac oder PC entwickeln

## Hardware

| Komponente | Referenz |
|---|---|
| Rechner | Raspberry Pi 4 oder Compute Module 4 (kein Pi 5) |
| Controller | Joy-IT RB-MATRIXCTRL (3× HUB75) oder kompatible HATs |
| Panels | Joy-IT LED-Matrix01, 64×64, P3, 1/32 Scan (andere HUB75-Panels möglich) |

Details: [docs/hardware.md](docs/hardware.md)

## Dokumentation

| Dokument | Inhalt |
|---|---|
| [Architektur](docs/architecture.md) | Komponenten, Datenfluss, Software-Stack, Performance |
| [Hardware](docs/hardware.md) | Verkabelung, Stromversorgung, Bring-up, Tuning |
| [Konfiguration](docs/configuration.md) | Panels, Szenen, Playlists, Regeln (YAML) |
| [Home Assistant](docs/home-assistant.md) | WebSocket, MQTT Discovery, Benachrichtigungen |
| [Plugins & Store](docs/plugins.md) | Paketformat, Sandbox, SDK, Registry |
| [Updates](docs/updates.md) | Pixelwand aus Home Assistant aktualisieren, Releases veröffentlichen |
| [Architekturentscheidungen](docs/adr/) | ADRs mit Begründungen |
| [Roadmap](ROADMAP.md) | Meilensteine und offene Punkte |
| [Projektseite](docs/site.md) | Aufbau der GitHub-Pages-Seite, Store-Plugins hinzufügen, Signieren |
| [Mitwirken](CONTRIBUTING.md) | Entwicklungsumgebung, Konventionen |

## Schnellstart ohne Hardware

Voraussetzung: [uv](https://docs.astral.sh/uv/) und Python ab 3.11.

```bash
uv sync
```

```bash
uv run pixelwand config validate
```

```bash
uv run pixelwand run
```

Danach zeigt <http://127.0.0.1:8080> die Live-Vorschau der sechs Panels mit Beispiel-Dashboard,
Animationen und Steuerung. Solange keine `config/homeassistant.yaml` existiert, kommen die Werte aus
`dev_states` in [config/pixelwand.yaml](config/pixelwand.yaml).

Weitere Befehle:

| Befehl | Zweck |
|---|---|
| `pixelwand render <szene> --out bild.png` | Szene als Bild rendern |
| `pixelwand run --simulator` | Zusätzliches Pygame-Fenster (`uv sync --extra simulator`) |
| `pixelwand plugin list / search / install / remove / new / pack` | Plugins verwalten und entwickeln |
| `pixelwand plugin outdated / update / rollback` | Updates anzeigen, einspielen, zurücknehmen |
| `pixelwand self-update check / apply`, `pixelwand release add` | Pixelwand selbst aktualisieren, Releases veröffentlichen |
| `pixelwand sign keygen / file / public` | Plugin-Index und Release-Liste signieren |
| `pixelwand pki init / create-ca / sign / info` | Schlüssel und Zertifikate für MQTT |
| `pixelwand mqtt test` | Verbindung, Zertifikat und Rechte prüfen |
| `pixelwand power calibrate` | Leistung eines Panels einmessen |

## Installation auf dem Raspberry Pi

```bash
sudo ./deploy/install.sh
```

Das Skript installiert Pixelwand nach `/opt/pixelwand`, baut den Panel-Treiber, legt die Konfiguration
unter `/etc/pixelwand/config` an und richtet den systemd-Dienst ein. Details: [docs/hardware.md](docs/hardware.md).
Home Assistant und MQTT richtest du über `homeassistant.yaml` und `mqtt.yaml` ein
(Vorlagen: `config/*.example.yaml`, Anleitung: [docs/home-assistant.md](docs/home-assistant.md)).

## Entwicklung

```bash
uv run pytest
```

```bash
uv run ruff check . && uv run mypy src plugins/core/src
```

## Lizenz

[MIT](LICENSE). Das gilt auch für das Plugin-SDK: Plugins dürfen unter jeder beliebigen Lizenz stehen.

Der Panel-Treiber [hzeller/rpi-rgb-led-matrix](https://github.com/hzeller/rpi-rgb-led-matrix) gehört nicht zu diesem
Repository und steht unter der GPL. Wer Pixelwand zusammen mit dem Treiber weitergibt (z. B. als fertiges Image),
muss dafür die Bedingungen der GPL einhalten.
