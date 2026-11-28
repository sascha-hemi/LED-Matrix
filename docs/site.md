# Projektseite und offizieller Plugin-Index

Die Seite <https://sascha-hemi.github.io/LED-Matrix/> wird bei jedem Push auf `main` von der GitHub-Action
[`pages.yml`](../.github/workflows/pages.yml) gebaut und veröffentlicht. Sie erfüllt drei Aufgaben:

| Adresse | Inhalt |
|---|---|
| `/` | Projektvorstellung, Galerie der mitgelieferten Szenen, Plugin-Store |
| `/plugins/index.json` | Plugin-Index, den auch das Display als Store-Quelle liest, dazu die `.mxp`-Pakete |
| `/releases/releases.json` | Release-Liste und Paket für Updates von matrixd selbst ([updates.md](updates.md)) |

## Aufbau

| Pfad | Zweck |
|---|---|
| `site/` | Statische Seite: `index.html`, `style.css`, `app.js` |
| `store/plugins/<name>/` | Die offiziellen Plugins, je ein Ordner mit `plugin.toml` |
| `tools/build_site.py` | Baut Pakete, Index, Vorschau-Animationen, Release-Liste und füllt die Seite |

Die Vorschau-Animationen entstehen beim Bauen direkt aus dem Renderer: jede Szene wird ein paar Sekunden
gerendert und als animiertes WebP gespeichert. Der Anzeigename des Projekts steht an einer Stelle,
`PROJECT_NAME` in `tools/build_site.py`.

## Lokal ansehen

```bash
uv run python tools/build_site.py --out _site --base-url http://localhost:8765/ --no-release
```

```bash
python3 -m http.server 8765 --directory _site
```

## Ein Plugin in den Store aufnehmen

1. Ordner unter `store/plugins/` anlegen, am einfachsten mit `matrixd plugin new store/plugins/<name> --id <id>`.
2. `matrixd plugin validate store/plugins/<name>` ausführen.
3. Pull Request stellen. Die CI prüft Manifest, Paket und Vorschau; nach dem Merge erscheint das Plugin auf der Seite.

Eine neue Version veröffentlichst du, indem du `version` in der `plugin.toml` erhöhst.

## Signieren

Ein Display nimmt eine entfernte Quelle nur an, wenn ihr Index signiert ist. Bis der Schlüssel eingerichtet ist,
zeigt die Seite „Index ist noch nicht signiert“, und Plugins lassen sich nur aus dem geklonten Repository installieren.

Einmalig einrichten:

```bash
uv run matrixd sign keygen --out matrixd-signing.key
```

```bash
gh secret set MATRIXD_SIGNING_KEY < matrixd-signing.key
```

Der erste Befehl zeigt den öffentlichen Schlüssel an. Die Datei mit dem geheimen Schlüssel gehört nicht ins
Repository; verwahre sie sicher, denn wer sie hat, kann Plugins und Updates für alle Geräte signieren.
Nach dem nächsten Bau der Seite ist der Index signiert, und die Seite zeigt den fertigen Eintrag für
`config/matrixd.yaml` samt öffentlichem Schlüssel an:

```yaml
plugins:
  sources:
    - name: official
      url: https://sascha-hemi.github.io/LED-Matrix/plugins/index.json
      key: <öffentlicher Schlüssel>
```

Denselben öffentlichen Schlüssel trägst du für Updates von matrixd in `/etc/matrixd/update.yaml` ein.
