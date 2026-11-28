"""Baut die Projektseite für GitHub Pages: Plugin-Index, Pakete, Vorschau-Animationen und Release-Liste.

Aufruf: ``uv run python tools/build_site.py --out _site --base-url https://<name>.github.io/<repo>/``

Ist die Umgebungsvariable ``PIXELWAND_SIGNING_KEY`` gesetzt, werden Plugin-Index und Release-Liste signiert.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, features

import pixelwand
from pixelwand.browser import demo_history
from pixelwand.config import load_config
from pixelwand.config.models import PluginsConfig
from pixelwand.engine.state import StateCache
from pixelwand.plugins import PluginManager, load_manifest
from pixelwand.plugins.installer import pack, sha256_file
from pixelwand.plugins.manifest import CODE_TYPES
from pixelwand.plugins.signing import public_key, sign_minisign
from pixelwand.selfupdate import add_release
from pixelwand_sdk import Canvas
from pixelwand_sdk.icons import ICONS

ROOT = Path(__file__).resolve().parents[1]
PROJECT_NAME = "Pixelwand"  # Anzeigename der Seite; bei einer Umbenennung nur hier ändern
REPOSITORY = "sascha-hemi/pixelwand"
PREVIEW_SIZE = (192, 128)
SIGNING_KEY_ENV = "PIXELWAND_SIGNING_KEY"

# Simulator: Python-Laufzeit für den Browser und die Pakete, die der Renderer daraus braucht
PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.27.7/full/"
PYODIDE_PACKAGES = ["numpy", "pillow", "pydantic", "pyyaml", "jinja2", "packaging"]
SIMULATOR_CONFIG = ("display.yaml", "pixelwand.yaml", "playlists.yaml", "scenes.yaml")
PYODIDE_DOWNLOAD_MB = 12  # ungefähre Größe des ersten Ladens, steht als Hinweis auf der Seite

# Einstellungen, mit denen mitgelieferte Szenen für die Galerie gerendert werden
CORE_DEMOS: dict[str, tuple[str, dict[str, Any]]] = {
    "core.dashboard": ("Dashboard", {}),  # Optionen kommen aus config/scenes.yaml (Szene "home")
    "core.clock": ("Uhr", {}),
    "core.plasma": ("Plasma", {}),
    "core.fire": ("Feuer", {}),
    "core.matrix_rain": ("Matrix-Regen", {}),
    "core.starfield": ("Sternenfeld", {}),
    "core.life": ("Game of Life", {}),
    "core.metaballs": ("Metaballs", {}),
    "core.notification": ("Benachrichtigung", {"text": "Waschmaschine fertig", "icon": "washing", "color": "#00c8ff"}),
    "core.text": (
        "Lauftext",
        {"text": "Hallo Welt – Text und Werte aus Home Assistant", "scroll": "always", "color": "#ffd28a"},
    ),
}


def render_animation(
    scene: Any, size: tuple[int, int], seconds: float, fps: int, warmup: float = 2.0
) -> list[Image.Image]:
    """Rendert eine Szene zu Einzelbildern (doppelt vergrößert, harte Pixelkanten)."""
    canvas = Canvas.new(*size)
    scene.on_show()
    step = 1.0 / 30.0
    clock = 0.0
    while clock < warmup:  # Effekte wie Feuer brauchen Anlauf
        scene.render(canvas, clock, step)
        clock += step
    frames = []
    for _ in range(int(seconds * fps)):
        for _ in range(max(1, 30 // fps)):
            scene.render(canvas, clock, step)
            clock += step
        image = Image.fromarray(canvas.pixels.copy(), "RGB")
        frames.append(image.resize((size[0] * 2, size[1] * 2), Image.Resampling.NEAREST))
    return frames


def save_animation(frames: list[Image.Image], target: Path, fps: int) -> Path:
    """Speichert als animiertes WebP, ersatzweise als GIF. Liefert den tatsächlichen Pfad."""
    duration = round(1000 / fps)
    if features.check("webp"):
        path = target.with_suffix(".webp")
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration, loop=0, quality=82, method=4)
    else:
        path = target.with_suffix(".gif")
        frames[0].save(path, save_all=True, append_images=frames[1:], duration=duration, loop=0, optimize=True)
    return path


def icon_sheet(names: list[str], target: Path, scale: int = 8, columns: int = 4) -> Path:
    """Übersichtsbild für ein Icon-Paket im Seitenverhältnis der übrigen Vorschauen."""
    width, height = PREVIEW_SIZE[0] * 2, PREVIEW_SIZE[1] * 2
    rows = math.ceil(len(names) / columns)
    cell = 8 * scale + 2 * scale
    while (columns * cell > width or rows * cell > height) and scale > 1:
        scale -= 1
        cell = 8 * scale + 2 * scale
    sheet = np.zeros((height, width, 3), dtype=np.uint8)
    sheet[:] = (10, 12, 16)
    canvas = Canvas(sheet)
    left = (width - columns * cell) // 2 + scale
    top = (height - rows * cell) // 2 + scale
    for number, name in enumerate(names):
        icon = np.repeat(np.repeat(ICONS[name], scale, axis=0), scale, axis=1)
        canvas.blit(icon, left + (number % columns) * cell, top + (number // columns) * cell)
    path = target.with_suffix(".png")
    Image.fromarray(sheet, "RGB").save(path)
    return path


def demo_states(cache: StateCache, config_dir: Path) -> dict[str, Any]:
    """Lädt die Beispielwerte der mitgelieferten Konfiguration und einen künstlichen PV-Verlauf."""
    config = load_config(config_dir)
    cache.load(config.dev_states)
    demo_history(cache)
    home = dict(config.scenes.get("home", {}))
    home.pop("type", None)
    return home


def simulator_bundle(target: Path) -> Path:
    """Packt Quelltext, Beispielkonfiguration und Store-Plugins für den Simulator im Browser."""
    skip = {"__pycache__", ".DS_Store"}
    sources = [
        (ROOT / "src" / "pixelwand", "lib/pixelwand"),
        (ROOT / "src" / "pixelwand_sdk", "lib/pixelwand_sdk"),
        (ROOT / "plugins", "lib/pixelwand/_bundled"),
        (ROOT / "store" / "plugins", "store/plugins"),
        (ROOT / "config", "config"),
    ]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for directory, prefix in sources:
            for path in sorted(directory.rglob("*")):
                relative = path.relative_to(directory)
                if not path.is_file() or skip & set(relative.parts) or path.suffix == ".pyc":
                    continue
                if prefix == "config" and path.name not in SIMULATOR_CONFIG:
                    continue  # nie lokale Dateien wie secrets.yaml oder homeassistant.yaml veröffentlichen
                entry = zipfile.ZipInfo(f"{prefix}/{relative.as_posix()}", date_time=(2020, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(entry, path.read_bytes())
    return target


def build(out: Path, base_url: str, release: bool, seconds: float, fps: int) -> dict[str, Any]:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "site", out)
    (out / "plugins").mkdir()
    (out / "previews").mkdir()
    (out / "data").mkdir()
    (out / "sim").mkdir()
    bundle = simulator_bundle(out / "sim" / "pixelwand.zip")
    print(f"  Simulator-Paket {bundle.stat().st_size // 1024:>14} KB")
    base_url = base_url.rstrip("/") + "/"

    work = Path(tempfile.mkdtemp(prefix="pixelwand-site-"))
    cache = StateCache()
    dashboard_options = demo_states(cache, ROOT / "config")
    # Die Plugins stammen aus diesem Repository und werden für die Vorschau direkt geladen
    plugins_config = PluginsConfig(data_dir=work / "var", dirs=[ROOT / "store" / "plugins"], isolate=False)
    manager = PluginManager(plugins_config, ROOT / "assets", cache)
    manager.discover()

    # --- Mitgelieferte Komponenten ------------------------------------------------
    core = manager.plugins["dev.pixelwand.core"]
    gallery = []
    for type_name, (title, options) in CORE_DEMOS.items():
        if type_name == "core.dashboard":
            options = dashboard_options
        scene = manager.create("scene", type_name, options, PREVIEW_SIZE)
        frames = render_animation(scene, PREVIEW_SIZE, seconds, fps)
        path = save_animation(frames, out / "previews" / type_name.replace(".", "-"), fps)
        gallery.append({"type": type_name, "title": title, "preview": f"previews/{path.name}"})
        print(f"  {type_name:<22} {path.stat().st_size // 1024:>5} KB")
    components: dict[str, list[dict[str, str]]] = {"scene": [], "widget": [], "transition": []}
    for component in core.manifest.components:
        if component.type in components:
            components[component.type].append(
                {"name": core.manifest.component_name(component, True), "description": component.description}
            )

    # --- Store-Plugins ------------------------------------------------------------
    entries = []
    for directory in sorted((ROOT / "store" / "plugins").iterdir()):
        if not (directory / "plugin.toml").is_file():
            continue
        manifest = load_manifest(directory)
        info = manifest.plugin
        package = pack(directory, out / "plugins")
        preview = None
        scenes = [c for c in manifest.components if c.type == "scene"]
        if scenes:
            name = manifest.component_name(scenes[0], False)
            size = (max(PREVIEW_SIZE[0], info.min_canvas[0]), max(PREVIEW_SIZE[1], info.min_canvas[1]))
            frames = render_animation(manager.create("scene", name, {}, size), size, seconds, fps)
            preview = save_animation(frames, out / "previews" / info.id.replace(".", "-"), fps)
        elif any(c.type == "iconpack" for c in manifest.components):
            pack_dirs = [directory / (c.path or "") for c in manifest.components if c.type == "iconpack"]
            names = sorted(p.stem for d in pack_dirs for p in d.glob("*.png"))
            preview = icon_sheet(names, out / "previews" / info.id.replace(".", "-"))
        print(f"  {info.id:<30} {package.stat().st_size // 1024:>4} KB Paket")
        entries.append(
            {
                "id": info.id,
                "name": info.name,
                "description": info.description,
                "categories": info.categories,
                "authors": info.authors,
                "license": info.license,
                "homepage": info.homepage,
                "min_canvas": list(info.min_canvas),
                "has_code": manifest.has_code,
                "permissions": manifest.permissions.model_dump(),
                "preview": f"previews/{preview.name}" if preview else None,
                "components": [
                    {
                        "type": c.type,
                        "name": manifest.component_name(c, False) if c.type in CODE_TYPES else None,
                        "description": c.description,
                    }
                    for c in manifest.components
                ],
                "versions": [
                    {
                        "version": info.version,
                        "api": info.api,
                        "url": f"{base_url}plugins/{package.name}",
                        "sha256": sha256_file(package),
                        "size": package.stat().st_size,
                    }
                ],
            }
        )
    manager.shutdown()
    index = out / "plugins" / "index.json"
    index.write_text(json.dumps({"plugins": entries}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # --- Release von pixelwand ------------------------------------------------------
    releases = None
    if release:
        target = out / "releases"
        target.mkdir()
        subprocess.run(["uv", "build", "--wheel", "--quiet", "--out-dir", str(target)], cwd=ROOT, check=True)
        wheel = next(target.glob("pixelwand-*.whl"))
        releases = target / "releases.json"
        add_release(releases, wheel, None, f"Version {pixelwand.__version__}", ">=3.11", date.today().isoformat())
        for extra in target.iterdir():
            if extra.suffix not in (".whl", ".json"):
                extra.unlink()

    # --- Signaturen ---------------------------------------------------------------
    secret = os.environ.get(SIGNING_KEY_ENV, "").strip()
    key = None
    if secret:
        key = public_key(secret)
        for path in [index, *([releases] if releases else [])]:
            Path(str(path) + ".minisig").write_text(
                sign_minisign(path.read_bytes(), secret, f"file:{path.name}"), encoding="utf-8"
            )

    site = {
        "name": PROJECT_NAME,
        "version": pixelwand.__version__,
        "repository": REPOSITORY,
        "base_url": base_url,
        "built": date.today().isoformat(),
        "signed": key is not None,
        "public_key": key,
        "has_release": releases is not None,
        "simulator": {
            "bundle": "sim/pixelwand.zip",
            "pyodide_url": PYODIDE_URL,
            "packages": PYODIDE_PACKAGES,
            "download_mb": PYODIDE_DOWNLOAD_MB,
        },
        "gallery": gallery,
        "core": components,
    }
    (out / "data" / "site.json").write_text(json.dumps(site, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for page in out.glob("*.html"):
        html = page.read_text(encoding="utf-8")
        for token, value in (
            ("{{name}}", PROJECT_NAME),
            ("{{version}}", pixelwand.__version__),
            ("{{repo}}", REPOSITORY),
        ):
            html = html.replace(token, value)
        page.write_text(html, encoding="utf-8")
    (out / ".nojekyll").write_text("")
    shutil.rmtree(work, ignore_errors=True)
    return site


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT / "_site")
    parser.add_argument(
        "--base-url", required=True, help="Öffentliche Adresse der Seite; steht in den Paket-URLs des Index."
    )
    parser.add_argument(
        "--no-release", action="store_true", help="Kein pixelwand-Paket bauen und keine Release-Liste schreiben."
    )
    parser.add_argument("--seconds", type=float, default=4.0, help="Länge der Vorschau-Animationen.")
    parser.add_argument("--fps", type=int, default=10)
    args = parser.parse_args()
    site = build(args.out, args.base_url, not args.no_release, args.seconds, args.fps)
    total = sum(p.stat().st_size for p in args.out.rglob("*") if p.is_file())
    signed = "signiert" if site["signed"] else f"NICHT signiert ({SIGNING_KEY_ENV} fehlt)"
    print(f"Seite in {args.out}: {total / 1e6:.1f} MB, Index und Releases {signed}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
