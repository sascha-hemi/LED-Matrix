# Updates für Pixelwand

Pixelwand kann sich selbst aktualisieren: aus Home Assistant, aus der Web-UI oder von der Kommandozeile.
Eine neue Version wird vor dem Neustart getestet und bei Problemen automatisch zurückgerollt.
Updates für Plugins sind in [plugins.md](plugins.md#6-updates) beschrieben.

> Ohne `update.yaml` sind Updates abgeschaltet. Pixelwand lädt nie von selbst eine neue Version;
> installiert wird nur, wenn du es auslöst.

## Einrichten

1. Release-Quelle bereitstellen (siehe [Veröffentlichen](#veröffentlichen)).
2. `deploy/update.example.yaml` nach `/etc/pixelwand/update.yaml` kopieren und anpassen:

   ```yaml
   manifest_url: https://example.org/pixelwand/releases.json   # oder ein lokaler Pfad
   key: RWQ...                                               # öffentlicher minisign-Schlüssel
   check_interval_hours: 24
   allow_prerelease: false
   ```

   Die Datei gehört `root` (Rechte 644). Für `https`-Quellen ist der Schlüssel Pflicht.
   Bei einem lokalen Pfad (NAS, USB-Stick) ist er optional.

Das Installationsskript richtet den Update-Helfer (`pixelwand-update.service` und `pixelwand-update.path`) bereits ein.

## Bedienung

| Weg | Funktion |
|---|---|
| Home Assistant | `update`-Entity „Pixelwand“ mit installierter und neuester Version, Hinweisen und Installieren-Knopf |
| Web-UI, Reiter „Plugins“ | Version, „Nach Update suchen“, „Installieren“, Ergebnis des letzten Updates |
| `pixelwand self-update check` | Zeigt, ob eine neuere Version vorliegt |
| `sudo pixelwand self-update apply --config /etc/pixelwand/config --restart systemd` | Installiert sofort |

MQTT-Topics: Zustand auf `pixelwand/<device_id>/update`, Befehl `install` an `pixelwand/<device_id>/set/self_update`.

## Ablauf eines Updates

```
Home Assistant / Web-UI ──▶ Dienst (ohne Root-Rechte)          Update-Helfer (root, systemd)
                             legt nur eine Anforderung ab ──▶  1. Release-Liste laden, Signatur prüfen
                             /var/lib/pixelwand/self-update/     2. Paket laden, SHA-256 prüfen
                                                               3. Laufende Version sichern
                                                               4. Neue Version installieren
                                                               5. Test: Version + Konfiguration prüfen
                                                               6. Dienst neu starten, 45 s beobachten
                                                               7. Bei Fehlern: zurückrollen, neu starten
                             zeigt das Ergebnis an ◀────────── /var/lib/pixelwand-update/result.json
```

- **Test vor dem Neustart:** Die neue Version wird in einem eigenen Prozess gestartet und prüft deine
  vorhandene Konfiguration samt aller Szenen (`pixelwand config validate`).
- **Beobachtung nach dem Neustart:** Startet der Dienst nicht oder stürzt er innerhalb von 45 Sekunden ab,
  wird die vorherige Version wiederhergestellt und gestartet.
- **Zurückrollen** stellt die Paketordner von Pixelwand wieder her. Mit dem Update neu installierte
  Abhängigkeiten bleiben liegen; das ist unschädlich.
- Das Ergebnis jedes Versuchs steht in der Web-UI und als Hinweis in der Home-Assistant-Entity.

## Sicherheit

- **Getrennte Rechte:** Der Dienst gibt nach der GPIO-Initialisierung seine Root-Rechte ab und kann die
  eigene Installation nicht verändern. Er legt nur eine Anforderungsdatei ab. Deren Inhalt wird vom Helfer
  nicht ausgewertet: Quelle, Schlüssel und Zielversion bestimmt allein der Helfer aus `/etc/pixelwand/update.yaml`.
- **Signatur und Hash:** Die Release-Liste ist mit minisign signiert, jedes Paket ist darin mit SHA-256
  eingetragen. Ein manipuliertes Paket oder eine veränderte Liste wird abgelehnt.
- **Nur https oder lokale Pfade**, keine unverschlüsselten Quellen.
- Sicherung, Cache und Ergebnis liegen in `/var/lib/pixelwand-update` und sind nur für root schreibbar.

Siehe auch [ADR-0007](adr/0007-self-update.md).

## Veröffentlichen

```bash
uv build --wheel
```

```bash
uv run pixelwand release add dist/pixelwand-0.2.0-py3-none-any.whl --manifest releases.json --notes "Kurzbeschreibung"
```

```bash
uv run pixelwand sign file releases.json --key-file pixelwand-signing.key
```

Danach `releases.json`, `releases.json.minisig` und das Paket an denselben Ort laden (z. B. eigener Webserver, NAS).

**Automatisch über die Projektseite:** Bei jedem Push auf `main` baut die GitHub-Action das Paket der aktuellen
Version und veröffentlicht es mit Release-Liste unter `https://sascha-hemi.github.io/pixelwand/releases/releases.json`. Ein Update sehen die
Geräte, sobald die Versionsnummer erhöht wurde. Ist das Secret `PIXELWAND_SIGNING_KEY` gesetzt, wird die Liste signiert
(siehe [site.md](site.md)). Die Version steht in `pyproject.toml` und in `src/pixelwand/__init__.py`; beide
müssen übereinstimmen. Den Schlüssel erzeugst du einmalig mit `pixelwand sign keygen`; die Signaturen sind
minisign-kompatibel.

## Ohne systemd

Läuft Pixelwand ohne den Helfer (z. B. von Hand gestartet) und darf der Prozess seine Installation ändern,
installiert er das Update selbst, testet es und startet sich neu. Die Beobachtung nach dem Neustart
entfällt dann. Entwicklungsinstallationen (`uv sync`) werden nicht aktualisiert, dort geht es über git.

## Grenzen

- Der Panel-Treiber (hzeller-Bibliothek) und das Betriebssystem werden nicht aktualisiert.
- Ein Release, das zurückgerollt wurde, wird weiter als verfügbar angezeigt, bis ein neueres erscheint.
- Auf einem Raspberry Pi mit systemd ist der Ablauf noch nicht erprobt; getestet ist er in einer
  Test-Umgebung ohne systemd (Update, Neustart, Zurückrollen eines fehlerhaften Releases).
