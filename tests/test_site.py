from __future__ import annotations

import importlib.util
import json
import zipfile
from pathlib import Path

import pytest

from conftest import ROOT
from pixelwand.plugins import load_manifest
from pixelwand.plugins.installer import Installer, sha256_file
from pixelwand.plugins.signing import generate_key, verify_minisign
from pixelwand.plugins.store import _entries_from_index

BASE = "https://example.org/matrix/"


def load_builder():
    spec = importlib.util.spec_from_file_location("build_site", ROOT / "tools" / "build_site.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def site(tmp_path_factory: pytest.TempPathFactory):
    out = tmp_path_factory.mktemp("site") / "out"
    secret, public = generate_key()
    patch = pytest.MonkeyPatch()
    patch.setenv("PIXELWAND_SIGNING_KEY", secret)
    try:
        info = load_builder().build(out, BASE, release=False, seconds=0.3, fps=10)
    finally:
        patch.undo()
    return out, info, public


def test_every_store_plugin_has_a_valid_manifest():
    directories = [d for d in (ROOT / "store" / "plugins").iterdir() if d.is_dir()]
    assert len(directories) >= 5
    ids = [load_manifest(d).id for d in directories]
    assert len(ids) == len(set(ids)) and all(i.startswith("dev.pixelwand.") for i in ids)
    assert all(load_manifest(d).api_compatible and load_manifest(d).plugin.license for d in directories)


def test_index_is_readable_by_the_device_store_and_signed(site):
    out, info, public = site
    index = out / "plugins" / "index.json"
    entries = _entries_from_index(json.loads(index.read_text()), "official")
    assert {e.id for e in entries} >= {
        "dev.pixelwand.wordclock",
        "dev.pixelwand.aurora",
        "dev.pixelwand.smarthome-icons",
    }
    assert info["signed"] and info["public_key"] == public
    verify_minisign(index.read_bytes(), (out / "plugins" / "index.json.minisig").read_text(), public)


def test_packages_match_their_hashes_and_install(site, tmp_path: Path):
    out, _, _ = site
    installer = Installer(tmp_path / "var")
    for plugin in json.loads((out / "plugins" / "index.json").read_text())["plugins"]:
        version = plugin["versions"][0]
        assert version["url"].startswith(BASE + "plugins/")
        package = out / "plugins" / version["url"].rsplit("/", 1)[1]
        assert sha256_file(package) == version["sha256"] and package.stat().st_size == version["size"]
        assert "plugin.toml" in zipfile.ZipFile(package).namelist()
        assert installer.install_package(package, version["sha256"]).id == plugin["id"]
        assert (out / plugin["preview"]).stat().st_size > 500


def test_page_has_no_unfilled_placeholders_and_all_previews(site):
    out, info, _ = site
    html = (out / "index.html").read_text()
    assert "{{" not in html and info["name"] in html
    assert (out / ".nojekyll").exists() and (out / "style.css").exists() and (out / "app.js").exists()
    data = json.loads((out / "data" / "site.json").read_text())
    assert len(data["gallery"]) >= 8
    assert all((out / item["preview"]).stat().st_size > 500 for item in data["gallery"])
    assert (out / "previews" / "core-dashboard.webp").exists()  # Bild im Kopf der Seite
    assert {c["name"] for c in data["core"]["widget"]} >= {"core.clock", "core.energy_flow"}


def test_wordclock_phrases():
    spec = importlib.util.spec_from_file_location(
        "pixelwand_wordclock", ROOT / "store" / "plugins" / "wordclock" / "src" / "pixelwand_wordclock" / "__init__.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def phrase(hour: int, minute: int) -> str:
        return " ".join(module.GRID[r][c : c + n] for r, c, n in module.lit_words(hour, minute))

    assert phrase(13, 0) == "ES IST EIN UHR"
    assert phrase(2, 25) == "ES IST FÜNF VOR HALB DREI"
    assert phrase(2, 37) == "ES IST FÜNF NACH HALB DREI"
    assert phrase(11, 55) == "ES IST FÜNF VOR ZWÖLF"
    assert phrase(0, 20) == "ES IST ZWANZIG NACH ZWÖLF"
    assert phrase(23, 45) == "ES IST VIERTEL VOR ZWÖLF"
    for hour in range(24):
        for minute in range(0, 60, 5):
            cells = [(r, c + i) for r, c, n in module.lit_words(hour, minute) for i in range(n)]
            assert len(cells) == len(set(cells)), f"{hour}:{minute} nutzt Buchstaben doppelt"


def test_simulator_bundle_runs_on_its_own(site, tmp_path: Path):
    """Das Paket für den Browser enthält alles, was der Simulator braucht, und keine lokalen Dateien."""
    import subprocess
    import sys

    out, info, _ = site
    settings = info["simulator"]
    assert settings["pyodide_url"].startswith("https://cdn.jsdelivr.net/pyodide/") and "numpy" in settings["packages"]
    bundle = out / settings["bundle"]
    with zipfile.ZipFile(bundle) as archive:
        names = archive.namelist()
        archive.extractall(tmp_path)
    config = sorted(name for name in names if name.startswith("config/"))
    assert config == ["config/display.yaml", "config/pixelwand.yaml", "config/playlists.yaml", "config/scenes.yaml"]
    assert not any("__pycache__" in name or name.endswith((".pyc", ".key")) for name in names)
    code = (
        "import sys, json\n"
        f"sys.path.insert(0, {str(tmp_path / 'lib')!r})\n"
        "from pathlib import Path\n"
        "import pixelwand\n"
        "from pixelwand.browser import BrowserSimulator\n"
        f"root = Path({str(tmp_path)!r})\n"
        "assert Path(pixelwand.__file__).is_relative_to(root)\n"
        "sim = BrowserSimulator(root / 'config', [root / 'store' / 'plugins'], root / 'var')\n"
        "frame = sim.tick()\n"
        "info = json.loads(sim.call('info'))['value']\n"
        "print(len(frame), len(info['scenes']), sim.player.last_error)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [str(192 * 128 * 3), "15", "None"]


def test_pages_have_no_unreplaced_tokens(site):
    out, _, _ = site
    pages = sorted(page.name for page in out.glob("*.html"))
    assert pages == ["index.html", "simulator.html"]
    for page in out.glob("*.html"):
        assert "{{" not in page.read_text(encoding="utf-8")
    assert 'href="simulator.html"' in (out / "index.html").read_text(encoding="utf-8")
    assert (out / "sim-worker.js").is_file() and (out / "simulator.js").is_file()
