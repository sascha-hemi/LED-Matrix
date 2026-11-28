# Roadmap

## Stand (28.11.2026)

Version 0.1.0 deckt die Software der Meilensteine M1 bis M7 weitgehend ab und läuft im Simulator.
Noch offen:

- **M0 Hardware-Bring-up:** Auf dem Pi mit RB-MATRIXCTRL und Panels wurde noch nichts getestet.
  Zu prüfen sind GPIO-Mapping, `slowdown_gpio`, Kettenrichtung (`chain_order`) und die Refresh-Rate.
- **Home Assistant und MQTT gegen echte Systeme:** Bisher nur mit Tests geprüft (Discovery-Inhalte,
  Befehle, TLS-Handshake mit Client-Zertifikat), nicht gegen einen echten Broker oder eine HA-Instanz.
- **Betriebssystem-Sandbox für Plugin-Prozesse.**
- **Signaturschlüssel einrichten:** Erst danach nehmen Geräte den offiziellen Plugin-Index und die Release-Liste an.
- **Web-UI:** Formulare für Szenen- und Plugin-Einstellungen, Uploads, Bearbeiten von Playlists.
- **Weitere Inhalte:** Kalender- und ÖPNV-Widget, Videos (MP4), DDP-Ein- und -Ausgang.
- Strombegrenzung an echten Netzteilen kalibrieren.
- **Updates für pixelwand:** Ablauf mit systemd-Helfer auf dem Pi erproben; Release-Quelle und Signaturschlüssel einrichten.

## Meilensteine

| # | Meilenstein | Umfang | Ergebnis |
|---|---|---|---|
| **M0** | Hardware-Bring-up | hzeller-Demo auf 1, dann 6 Panels; Mapping, Slowdown, PWM ermitteln; Refresh messen; Boot-Tuning | Dokumentierte, funktionierende Panel-Parameter |
| **M1** | Kern | Repo-Gerüst (uv, ruff, mypy, pytest, CI), Config + Validierung, freies Layout (Positionen, Rotation, Spiegelung, Presets) → Remap, Canvas, Frame-Loop, Strombegrenzung, HUB75- und Simulator-Output | Text und Uhr auf allen Panels in beliebiger Anordnung, Entwicklung am Mac möglich |
| **M2** | Plugin-Grundlage | `pixelwand-sdk`, Manifest, lokales Laden, Content-Plugins, Kernszenen als `core`-Plugins | Szenen kommen nur noch aus Plugins |
| **M3** | Szenen & Rotation | Animationen (Plasma, Feuer, Partikel …), GIF-Player, Playlists, Übergänge, Zeitplan | Wechselnde Inhalte nach Zeit |
| **M4** | Home Assistant | WebSocket-State-Cache (`wss://`), Jinja-Bindings, Regeln, MQTT Discovery über TLS mit x.509 (`pixelwand pki`, `pixelwand mqtt test`), Notifications, Strombegrenzung aus HA | Event-gesteuerte Anzeige, sichere Steuerung aus HA |
| **M5** | Dashboards | Widget-Layout, Wetter, Sparkline/History, Energiefluss, Icon-Set | Dashboards aus HA-Daten |
| **M6** | Web-UI | Live-Vorschau, Szenen/Playlists, Layout-Editor mit Identifizierungsmodus, Strombegrenzung, Plugin-Konfiguration (JSON-Schema-Formulare), Uploads | Bedienung im Browser |
| **M7** | Sandbox & Store | Plugin-Host-Prozesse, Shared Memory, Berechtigungen, Index-Repo mit CI, Signaturen, Store-UI, Updates mit Rollback | Plugins per Klick aus dem Store |
| **M8** | Härtung & Release 1.0 | ABL-Kalibrierung, Watchdog, Logging/Metriken, Installer, Doku | Stabile 1.0 |

## Nach 1.0

- DDP-Output für Multi-Node-Displays (mehrere Pis oder ESP32)
- DDP-/E1.31-Eingang als Szene (WLED, LedFx, xLights)
- Native HA-Integration über HACS
- WebAssembly-Laufzeit für Plugins
- Plugin-Entwicklerportal mit Vorlagen und Galerie

## Offene Punkte

1. GPIO-Mapping des RB-MATRIXCTRL in der Joy-IT-Anleitung verifizieren.
2. CA-Variante für MQTT: einfache OpenSSL-CA oder `step-ca` mit automatischer Erneuerung?

## Entschieden

- Projektname: Pixelwand (zuvor Arbeitstitel „matrixd“).
- Lizenz: MIT für Kern, SDK und mitgelieferte Plugins.
- Panel-Anordnung: frei konfigurierbar (Positionen, Rotation, Spiegelung, Presets, Layout-Editor).
- Netzteile: beliebig viele, Strombegrenzung gesamt und je Netzteil, zur Laufzeit einstellbar.
- MQTT wird genutzt, ausschließlich über TLS mit x.509-Client-Zertifikaten ([ADR-0006](docs/adr/0006-mqtt-mtls.md)).
