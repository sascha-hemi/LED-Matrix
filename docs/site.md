# Projektseite und offizieller Plugin-Index

Die Seite <https://sascha-hemi.github.io/pixelwand/> wird bei jedem Push auf `main` von der GitHub-Action
[`pages.yml`](../.github/workflows/pages.yml) gebaut und veröffentlicht. Sie erfüllt drei Aufgaben:

| Adresse | Inhalt |
|---|---|
| `/` | Projektvorstellung, Galerie der mitgelieferten Szenen, Plugin-Store |
| `/plugins/index.json` | Plugin-Index, den auch das Display als Store-Quelle liest, dazu die `.mxp`-Pakete |
| `/releases/releases.json` | Release-Liste und Paket für Updates von Pixelwand selbst ([updates.md](updates.md)) |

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

1. Ordner unter `store/plugins/` anlegen, am einfachsten mit `pixelwand plugin new store/plugins/<name> --id <id>`.
2. `pixelwand plugin validate store/plugins/<name>` ausführen.
3. Pull Request stellen. Die CI prüft Manifest, Paket und Vorschau; nach dem Merge erscheint das Plugin auf der Seite.

Eine neue Version veröffentlichst du, indem du `version` in der `plugin.toml` erhöhst.

## Signieren

Ein Display nimmt eine entfernte Quelle nur an, wenn ihr Index signiert ist. Der Schlüssel ist eingerichtet:
Die GitHub-Action signiert Plugin-Index und Release-Liste bei jedem Bau.

Öffentlicher Schlüssel: `RWRzGiWDXnB0i7w5S7Lzly8lKkuKCQBqdQ6ODOVbDp21WwgpCYTK+J8p`

Der geheime Schlüssel liegt als Secret `PIXELWAND_SIGNING_KEY` im Repository und beim Projektinhaber.
So wurde er eingerichtet (nötig nur bei einem Schlüsselwechsel):

```bash
uv run pixelwand sign keygen --out pixelwand-signing.key
```

```bash
gh secret set PIXELWAND_SIGNING_KEY < pixelwand-signing.key
```

Der erste Befehl zeigt den öffentlichen Schlüssel an. Die Datei mit dem geheimen Schlüssel gehört nicht ins
Repository; verwahre sie sicher, denn wer sie hat, kann Plugins und Updates für alle Geräte signieren.
Nach dem nächsten Bau der Seite ist der Index signiert, und die Seite zeigt den fertigen Eintrag für
`config/pixelwand.yaml` samt öffentlichem Schlüssel an:

```yaml
plugins:
  sources:
    - name: official
      url: https://sascha-hemi.github.io/pixelwand/plugins/index.json
      key: RWRzGiWDXnB0i7w5S7Lzly8lKkuKCQBqdQ6ODOVbDp21WwgpCYTK+J8p
```

Denselben öffentlichen Schlüssel trägst du für Updates von Pixelwand in `/etc/pixelwand/update.yaml` ein.
