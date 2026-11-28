# Plugin-System & Store

Pixelwand wird über **Plugins** erweitert: Animationen, Widgets, Dashboards, Übergänge,
Icon- und Font-Pakete sowie Integrationen. Plugins lassen sich in der Web-UI über einen **Store**
suchen, installieren, aktualisieren und entfernen, ohne den Dienst neu zu starten.

> Grundsatz: **Auch die mitgelieferten Szenen sind Plugins.** Der Kern enthält nur
> Leinwand, Compositor, Scheduler, Outputs und das Plugin-Laufzeitsystem. Dadurch wird die
> Plugin-API von Anfang an im Alltag genutzt und getestet.

## Umsetzungsstand (Version 0.1.0)

| Baustein | Stand |
|---|---|
| Manifest, Komponenten-Registry, mitgeliefertes Core-Plugin | umgesetzt |
| Installieren, Aktualisieren, Rollback, Entfernen (`.mxp`, Ordner, Store) | umgesetzt |
| Prüfung von SHA-256 und minisign-Signatur des Index | umgesetzt |
| Plugin-Host-Prozess mit Shared Memory, Neustart nach Absturz, gefilterte HA-Zustände | umgesetzt |
| Store in Web-UI und CLI, lokale Quellen und entfernte Indizes | umgesetzt |
| Vorlage für neue Plugins (`pixelwand plugin new`) | umgesetzt |
| Fünf offizielle Plugins: Regenbogen, Polarlicht, Schneefall, Wortuhr, Smart-Home-Icons | umgesetzt |
| Betriebssystem-Sandbox für Plugin-Hosts (eigener Benutzer, Netzwerkfilter, Speicher-/CPU-Limits) | **offen** |
| Offizieller Index mit Projektseite (GitHub Pages), gebaut aus `store/plugins/` | umgesetzt und signiert (siehe [site.md](site.md)) |
| Formulare aus dem Konfigurationsschema in der Web-UI | **offen** (Schema ist über die API abrufbar) |
| Verlaufsdaten (`history`) und Übergänge in isolierten Plugins | **offen** |
| Updates: Prüfung, Richtlinie (`auto_update`), Healthcheck, automatisches Zurückrollen, Update-Entities in Home Assistant | umgesetzt |

Bis die Betriebssystem-Sandbox steht, gilt: Ein Code-Plugin läuft zwar in einem eigenen Prozess und
kann den Kern nicht zum Absturz bringen, hat aber die Dateirechte des Dienstes. Installiere deshalb
nur Code-Plugins, denen du vertraust.

---

## 1. Plugin-Arten

| Art | Inhalt | Code? | Vertrauensstufe |
|---|---|---|---|
| `content` | GIF/APNG/MP4-Animationen, Bilder, Playlists, Dashboard-Vorlagen (YAML) | nein | sicher, ohne Rückfrage |
| `iconpack` / `fontpack` | Pixel-Icons, BDF/TTF-Fonts | nein | sicher, ohne Rückfrage |
| `scene` | Eigene Szenen, z. B. prozedurale Animationen oder Spiele | Python | Sandbox und Berechtigungen |
| `widget` | Bausteine für Dashboards, z. B. ÖPNV-Abfahrten oder Aktienkurs | Python | Sandbox und Berechtigungen |
| `transition` | Szenenübergänge | Python | Sandbox und Berechtigungen |
| `integration` | Datenquellen außerhalb von HA, z. B. Spotify oder ein Kalender | Python | Sandbox und Berechtigungen |

Ein Plugin darf mehrere Komponenten enthalten, z. B. ein Widget plus das dazugehörige Iconpack.

---

## 2. Paketformat

Ein Plugin ist ein Verzeichnis. Verteilt wird es als ZIP mit der Endung `.mxp`.

```
weather-pro/
├── plugin.toml          # Manifest (Pflicht)
├── README.md
├── CHANGELOG.md
├── LICENSE
├── preview.gif          # Vorschau für den Store (Pflicht für den offiziellen Index)
├── src/weather_pro/     # nur bei Code-Plugins
│   └── __init__.py
├── assets/              # Icons, Fonts, GIFs
└── tests/
```

### Manifest `plugin.toml`

```toml
[plugin]
id          = "de.example.weather-pro"     # Reverse-DNS, global eindeutig
name        = "Weather Pro"
version     = "1.2.0"                      # SemVer
api         = ">=1.0,<2.0"                 # kompatible pixelwand-Plugin-API
description = "Wetter-Widget mit 5-Tage-Vorhersage und animierten Icons"
authors     = ["Jane Doe"]
license     = "MIT"
homepage    = "https://github.com/example/pixelwand-weather-pro"
categories  = ["widget", "weather"]
min_canvas  = [64, 64]                     # kleinste sinnvolle Fläche

[python]                                    # nur bei Code-Plugins
requires = ["httpx>=0.27"]

[permissions]                               # wird vor der Installation angezeigt
network        = ["api.open-meteo.com"]     # erlaubte Hosts
homeassistant  = { read = ["weather.*", "sensor.outdoor_*"], call_services = [] }
storage        = "plugin"                   # eigenes Datenverzeichnis

[[components]]
type  = "widget"
id    = "forecast"
entry = "weather_pro:ForecastWidget"

[[components]]
type  = "iconpack"
path  = "assets/icons"
```

**Konfigurationsschema:** Jede Komponente beschreibt ihre Optionen als JSON Schema.
Die Web-UI erzeugt daraus automatisch ein Formular, die YAML-Config wird gegen das Schema validiert.

---

## 3. Laufzeitmodell: Code-Plugins außerhalb des Hauptprozesses

Code von Dritten läuft **nicht im Hauptprozess**:

```
┌──────────────── pixelwand (Kern) ─────────────────┐        ┌──── Plugin-Host (je Plugin) ────┐
│ Compositor ── Shared-Memory-Framebuffer ◀───────┼────────┼── Szene/Widget rendert hinein  │
│ Plugin-Manager ◀──── RPC (JSON über Pipes)  ────┼───────▶│ SDK: ctx.ha, ctx.config, ...   │
│ Berechtigungs-Proxy (HA, Netz, Dateien)         │        │ eigene Abhängigkeiten           │
└─────────────────────────────────────────────────┘        └────────────────────────────────┘
```

- **Ein Prozess pro Code-Plugin** ("Plugin-Host"). Die Abhängigkeiten jedes Plugins liegen in einem
  eigenen Ordner (`deps/<plugin-id>`, installiert mit `uv pip install --target`) und kollidieren
  dadurch nicht mit denen anderer Plugins.
- **Frames per Shared Memory:** Das Plugin zeichnet in seinen Bereich (ganze Szene oder
  Widget-Zelle), der Kern setzt die Bereiche zusammen. Es wird nichts kopiert, die Latenz bleibt klein.
- **Isolation:** Unprivilegierter Benutzer, systemd-Sandboxing (`ProtectSystem`, `PrivateTmp`,
  `MemoryMax`, `CPUQuota`). Netzwerkzugriff nur über den Proxy auf die freigegebenen Hosts.
  HA-Zugriff nur über den Kern, gefiltert nach den Berechtigungen im Manifest.
- **Fehlertoleranz:** Stürzt ein Plugin ab oder überschreitet sein Frame-Budget, überspringt der
  Scheduler die Szene, zeigt in der Web-UI einen Fehler an und startet den Host mit Backoff neu.
  Das Display läuft weiter.
- **Content-Plugins** (ohne Code) lädt der Kern direkt. Sie brauchen keinen eigenen Prozess.

> Später möglich: **WebAssembly** (wasmtime) als zweite Laufzeit für noch stärkere Isolation
> und Plugins in Rust, Go oder AssemblyScript. Die RPC- und Framebuffer-Schnittstelle ist
> bewusst so gehalten, dass das ohne API-Bruch geht.

---

## 4. SDK (`pixelwand-sdk`)

Eigenes, schlankes Python-Paket mit **stabiler, versionierter API** (SemVer, `api = "1.x"`):

```python
from pixelwand_sdk import Canvas, ComponentConfig, Scene


class PlasmaDeluxe(Scene):
    class Config(Scene.Config):  # pydantic → JSON Schema wird automatisch erzeugt
        speed: float = 0.5
        palette: str = "sunset"

    def setup(self, ctx: Context) -> None:
        self.w, self.h = ctx.size

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        canvas.pixels[:] = plasma(self.w, self.h, t * self.config.speed, self.config.palette)
```

Bestandteile des SDK:
- Basisklassen `Scene`, `Widget`, `Transition`, `Integration`
- `Canvas` (numpy-Array plus Zeichenhelfer, Fonts, Icons)
- `Context`: `ctx.ha.state()`, `ctx.ha.subscribe()`, `ctx.http` (Proxy), `ctx.storage`, `ctx.log`, `ctx.assets`
- **Dev-Tools:** `pixelwand plugin new` (Vorlage), `pixelwand plugin run` (Simulator auf Mac/PC mit
  Fake-HA-States), `pixelwand plugin test` (Snapshot-Tests), `pixelwand plugin validate`, `pixelwand plugin pack`

---

## 5. Store / Registry

### Aufbau: Git-basierter Index, ähnlich wie bei HACS oder Homebrew-Taps

- Jedes Plugin liegt in einem **eigenen Git-Repository**. Releases enthalten die `.mxp`-Datei.
- Ein **Index-Repository** (`pixelwand-plugins/index`) enthält pro Plugin eine kleine
  YAML-Datei (Repo-URL, Kategorie, Maintainer). Neue Plugins werden per Pull Request eingereicht.
- **CI im Index-Repo** baut daraus regelmäßig eine `index.json` und veröffentlicht sie, z. B. über GitHub Pages:
  - prüft das Manifest, das Schema und die API-Kompatibilität,
  - lädt Release-Artefakte, berechnet **SHA-256** und **signiert** den Index (minisign),
  - erzeugt Vorschaubilder und Suchmetadaten.
- **Mehrere Quellen** sind konfigurierbar: offizieller Index, eigener privater Index,
  lokale Ordner und direkte Git-URLs (für Entwicklung).

```yaml
# config/pixelwand.yaml
plugins:
  sources:
    - { name: official, url: https://sascha-hemi.github.io/pixelwand/plugins/index.json, key: RWRzGiWDXnB0i7w5S7Lzly8lKkuKCQBqdQ6ODOVbDp21WwgpCYTK+J8p }
    - { name: local, path: /home/pixelwand/dev-plugins }
  isolate: true                # Code-Plugins in eigenen Prozessen ausführen
```

### Ablauf der Installation

1. Index laden → Plugin suchen. Die Web-UI zeigt Vorschau-GIF, Beschreibung, Versionen,
   Kompatibilität und **Berechtigungen**.
2. Herunterladen → **Hash und Signatur prüfen** → Manifest validieren.
3. Berechtigungen bestätigen. Das entfällt bei `content`, `iconpack` und `fontpack`.
4. Abhängigkeiten in den Plugin-eigenen Ordner installieren (`uv pip install --target`).
5. Aktivieren: Das Plugin wird zur Laufzeit geladen, seine Szenen und Widgets stehen sofort bereit.
6. **Updates mit Rollback:** Die vorherige Version bleibt erhalten. Besteht die neue Version den
   Healthcheck nicht, wird automatisch zurückgerollt (siehe Abschnitt „Updates“).

### Store in der Web-UI

- Kategorien (Animationen, Dashboards, Widgets, Spiele, Icons, Integrationen), Suche, Filter „kompatibel mit meiner Leinwand“
- Installierte Plugins: aktivieren/deaktivieren, konfigurieren (Formular aus JSON Schema), Logs, Ressourcenverbrauch
- Hinweise auf verfügbare Updates im Kopf der Seite und als `update`-Entity je Plugin in Home Assistant

### CLI

```bash
pixelwand plugin search fire
pixelwand plugin install de.example.weather-pro
pixelwand plugin outdated
pixelwand plugin update --all
pixelwand plugin rollback de.example.weather-pro
pixelwand plugin remove de.example.weather-pro
pixelwand plugin list
```

---

## 6. Updates

### Richtlinie

In `config/pixelwand.yaml`:

```yaml
plugins:
  auto_update: notify          # off | notify | minor | all
  update_interval_hours: 12
```

| Wert | Verhalten |
|---|---|
| `off` | Es wird nie von selbst geprüft. Manuell geht es weiterhin. |
| `notify` | Regelmäßig prüfen und Updates anzeigen (Web-UI, Home Assistant), aber nichts einspielen. |
| `minor` | Updates innerhalb derselben Hauptversion automatisch einspielen (1.2 → 1.3, nicht 1.x → 2.0). |
| `all` | Alle Updates automatisch einspielen. |

Zwei Dinge werden **nie automatisch** eingespielt, egal welche Richtlinie gilt:

- Updates, die **zusätzliche Berechtigungen** verlangen (neue Hosts, weitere HA-Entities, Speicher).
  Sie brauchen deine Zustimmung in der Web-UI oder auf der Kommandozeile. Maßgeblich sind die Rechte
  im Paket selbst, nicht die Angaben im Index.
- Eine Version, die schon einmal **zurückgerollt** wurde. Erst eine neuere Version wird wieder versucht.

### Ablauf eines Updates

1. Paket laden, SHA-256 gegen den (signierten) Index prüfen.
2. Manifest aus dem Paket lesen: richtige Plugin-ID, neuere Version, Berechtigungen vergleichen.
3. Neue Version neben der alten installieren und aktivieren. Der Dienst läuft weiter.
4. **Healthcheck:**
   - Alle Komponenten werden in einem eigenen Prozess geladen (Importfehler, fehlende Abhängigkeiten).
   - Jede Szene und jedes Dashboard-Widget aus deiner Konfiguration, das dieses Plugin nutzt, wird mit
     deinen Einstellungen erzeugt und gezeichnet.
5. Schlägt der Healthcheck fehl, wird **automatisch auf die vorherige Version zurückgerollt** und die
   Version als fehlerhaft vermerkt (`<data_dir>/updates.json`).

Der Healthcheck prüft den Start, nicht den Dauerbetrieb. Stürzt ein Plugin erst später ab, wird die
Szene übersprungen und der Plugin-Prozess neu gestartet; zurückrollen kannst du dann von Hand.

### Bedienung

| Weg | Funktion |
|---|---|
| Web-UI, Reiter „Plugins“ | Verfügbare Updates, „Jetzt nach Updates suchen“, Aktualisieren, „Vorherige Version“, Verlauf |
| `pixelwand plugin outdated` | Verfügbare Updates anzeigen |
| `pixelwand plugin update <id>` / `--all` | Aktualisieren (mit Healthcheck und Zurückrollen) |
| `pixelwand plugin rollback <id>` | Auf die vorherige Version zurück |
| Home Assistant | Je Plugin eine `update`-Entity mit installierter und neuester Version und Installieren-Knopf |

Über Home Assistant lassen sich nur Updates ohne zusätzliche Berechtigungen einspielen.

## 7. Verzeichnisse auf dem Gerät

```
/var/lib/pixelwand/
├── plugins/
│   └── de.example.weather-pro/
│       ├── 1.2.0/            # aktive Version
│       ├── 1.1.3/            # Rollback
│       └── current -> 1.2.0
├── deps/<plugin-id>/ 
├── data/<plugin-id>/         # ctx.storage
└── cache/index.json
```

---

## 8. Versionierung der API

- `pixelwand-sdk` folgt SemVer. Breaking Changes nur mit neuer Major-Version.
- Der Kern unterstützt die **aktuelle und die vorherige Major-API** parallel, mit Übergangsfrist.
- Der Store zeigt nur kompatible Versionen an. Inkompatible Plugins werden beim Kern-Update
  markiert statt stillschweigend kaputtzugehen.
