# Changelog

Alle relevanten Änderungen werden hier dokumentiert.
Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionierung nach [SemVer](https://semver.org/lang/de/).

## [Unreleased]

### Added
- Simulator auf der Projektseite: der Renderer läuft über Pyodide im Browser, mit Szenenwahl, Home-Assistant-Werten,
  Panel-Anordnung, Strombegrenzung und einem Editor für Szenen (https://sascha-hemi.github.io/pixelwand/simulator.html)
- Projektseite auf GitHub Pages mit Galerie und Plugin-Store (https://sascha-hemi.github.io/pixelwand/); der Index dort ist dieselbe Datei,
  die das Display liest
- Fünf offizielle Store-Plugins: Regenbogen, Polarlicht, Schneefall, Wortuhr, Smart-Home-Icons
- `pixelwand sign keygen / file / public` zum Signieren von Plugin-Index und Release-Liste
- Updates für Pixelwand selbst: signierte Release-Liste, privilegierter Update-Helfer (systemd), Test vor dem
  Neustart, Beobachtung danach, automatisches Zurückrollen; `update`-Entity in Home Assistant, Web-UI,
  `pixelwand self-update check / apply`, `pixelwand release add`
- Plugin-Updates: regelmäßige Prüfung, Richtlinie `auto_update` (off, notify, minor, all), Healthcheck der neuen
  Version und automatisches Zurückrollen
- Rückfrage bei zusätzlichen Berechtigungen; solche Updates werden nie automatisch eingespielt
- `update`-Entity je Plugin in Home Assistant, Update-Ansicht in der Web-UI, `pixelwand plugin outdated / update`

### Changed
- Plugin-Index und Release-Liste der Projektseite sind signiert; die mitgelieferte Konfiguration nutzt den
  offiziellen Store als Quelle
- Das Projekt heißt jetzt **Pixelwand** (zuvor Arbeitstitel „matrixd“). Umbenannt sind Paket, Befehl (`pixelwand`),
  Plugin-IDs (`dev.pixelwand.*`), MQTT-Topics (`pixelwand/<device_id>/…`), das HA-Event (`pixelwand_notify`),
  Umgebungsvariablen, systemd-Units und die Pfade unter `/opt`, `/etc` und `/var/lib`
- Lizenz: MIT

### Fixed
- Umlaute und ß erschienen mit der eingebauten Schrift als Kästchen
- Installationsskript: Datenordner gehört jetzt dem Benutzer, unter dem der Dienst nach dem Start läuft
- Ohne Prozess-Isolation wurde nach einem Update weiter der alte Plugin-Code verwendet
- Der geladene Store-Index ging beim Neuladen der Konfiguration verloren

## [0.1.0] - 2026-11-28

Erste lauffähige Version. Im Simulator und mit automatischen Tests geprüft, noch nicht auf echter Hardware.

### Added
- Kern: Konfiguration mit Validierung und Neuladen im Betrieb, virtuelle Leinwand, Player mit Übergängen
- Ausgaben: HUB75 (hzeller), Web-Vorschau, Pygame-Simulator
- Scheduler mit Playlists, Zeitplan, Bedingungen, Unterbrechungen nach Priorität; Regeln für Zustände, Events und Uhrzeiten
- Core-Plugin: Uhr, Text, Benachrichtigung, Medien, Dashboard mit 6 Widgets, 6 Animationen, 5 Übergänge
- Plugin-System: Manifest, Installer mit Rollback, Store mit signiertem Index, isolierte Plugin-Prozesse, Vorlage
- Home Assistant über WebSocket, MQTT Discovery über TLS mit x.509, PKI-Befehle
- Web-UI mit Live-Vorschau, Steuerung, Layout-Editor und Store; REST-API
- systemd-Dienst, Installationsskript, CI
- Architektur, Roadmap und ADRs 0001–0006
- Konzept für Plugin-System und Store
- Freies Panel-Layout mit Presets, Layout-Editor und Identifizierungsmodus
- Einstellbare Strombegrenzung für beliebig viele Netzteile
- MQTT über TLS mit x.509-Client-Zertifikaten (mTLS)
