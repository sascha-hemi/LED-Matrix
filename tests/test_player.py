from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from conftest import ROOT, make_config
from pixelwand.config import ConfigError, load_config
from pixelwand.core.player import Player
from pixelwand.engine.state import StateCache
from pixelwand.engine.templates import HAAccess
from pixelwand.layout import build_layout
from pixelwand.outputs.base import NullOutput, Output
from pixelwand.plugins import ComponentError, PluginManager


class Capture(Output):
    def __init__(self) -> None:
        self.frame: np.ndarray | None = None
        self.brightness = 0.0

    def present(self, frame: np.ndarray, brightness: float) -> None:
        self.frame = frame.copy()
        self.brightness = brightness


def build(tmp_path: Path, cache: StateCache, **overrides: object) -> tuple[Player, Capture, PluginManager]:
    config = make_config(tmp_path, **overrides)
    plugins = PluginManager(config.plugins, config.assets_dir, cache)
    plugins.discover()
    capture = Capture()
    return Player(config, build_layout(config.display), plugins, HAAccess(cache), [capture]), capture, plugins


def test_example_config_is_valid_and_every_scene_renders(cache: StateCache):
    config = load_config(ROOT / "config")
    cache.load(config.dev_states)
    plugins = PluginManager(config.plugins, config.assets_dir, cache)
    plugins.discover()
    player = Player(config, build_layout(config.display), plugins, HAAccess(cache), [NullOutput()])
    try:
        for name, scene in config.scenes.items():
            if not scene["type"].startswith("core."):
                continue  # Beispiel-Plugins sind nicht Teil des Repos
            frame = player.render_once(name, 1.0)
            assert frame.shape == (128, 192, 3), name
            assert frame.any(), f"Szene {name} bleibt schwarz"
    finally:
        plugins.shutdown()


def test_player_shows_playlist_and_notifications(tmp_path: Path, cache: StateCache):
    player, capture, _ = build(tmp_path, cache)
    player.tick()
    assert player.status()["scene"] == "a"
    assert tuple(capture.frame[0, 0]) == (255, 0, 0)
    player.notify({"text": "Hallo", "icon": "bell", "color": "#00ff00"})
    player.tick()
    assert player.status()["source"] == "interrupt"
    player.next()
    player.tick()
    assert player.status()["scene"] == "a"


def test_power_off_blanks_and_brightness_is_passed(tmp_path: Path, cache: StateCache):
    player, capture, _ = build(tmp_path, cache)
    player.set_brightness(40)
    player.tick()
    assert capture.brightness == pytest.approx(0.4)
    player.set_power(False)
    player.tick()
    assert capture.brightness == 0.0 and not capture.frame.any()


def test_playlist_brightness_overrides_base(tmp_path: Path, cache: StateCache):
    playlists = {"main": {"brightness": 10, "items": [{"scene": "a", "duration": 0}]}}
    player, capture, _ = build(tmp_path, cache, playlists=playlists)
    player.tick()
    assert capture.brightness == pytest.approx(0.1)


def test_identify_mode_shows_test_pattern(tmp_path: Path, cache: StateCache):
    player, capture, _ = build(tmp_path, cache)
    player.identify = True
    player.tick()
    assert capture.frame.any() and tuple(capture.frame[0, 0]) != (255, 0, 0)


def test_broken_scene_is_skipped(tmp_path: Path, cache: StateCache):
    scenes = {
        "a": {"type": "core.media", "file": "fehlt.gif"},
        "b": {"type": "core.color", "color": "blue"},
        "c": {"type": "core.plasma"},
    }
    player, _, _ = build(tmp_path, cache, scenes=scenes)
    player.tick()
    player.tick()
    assert player.status()["scene"] == "b"
    assert "fehlt.gif" in player.status()["last_error"]


def test_unknown_component_and_bad_options(tmp_path: Path, cache: StateCache):
    _, _, plugins = build(tmp_path, cache)
    with pytest.raises(ComponentError, match="Unbekannte Komponente"):
        plugins.create("scene", "core.gibtsnicht", {}, (64, 64))
    with pytest.raises(ComponentError, match="ungültig"):
        plugins.create("scene", "core.plasma", {"speed": "schnell"}, (64, 64))


@pytest.mark.parametrize("name", ["core.cut", "core.fade", "core.slide", "core.wipe", "core.dissolve"])
def test_transitions_start_old_and_end_new(tmp_path: Path, cache: StateCache, name: str):
    _, _, plugins = build(tmp_path, cache)
    transition = plugins.create("transition", name, {}, (16, 8))
    old = np.full((8, 16, 3), 10, dtype=np.uint8)
    new = np.full((8, 16, 3), 200, dtype=np.uint8)
    out = np.zeros_like(old)
    transition.blend(old, new, 1.0, out)
    assert np.array_equal(out, new)
    if name != "core.cut":
        transition.blend(old, new, 0.0, out)
        assert np.array_equal(out, old)


def test_config_rejects_unknown_references(tmp_path: Path):
    with pytest.raises(ValueError, match="unbekannte Szene"):
        make_config(tmp_path, playlists={"main": {"items": [{"scene": "nope"}]}})


def test_loader_reports_missing_secret(tmp_path: Path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "display.yaml").write_text("layout: {preset: grid, columns: 1, rows: 1}\n")
    (config_dir / "ha.yaml").write_text("homeassistant: {url: 'https://ha', token: !secret ha_token}\n")
    with pytest.raises(ConfigError, match="ha_token"):
        load_config(config_dir)
    (config_dir / "secrets.yaml").write_text("ha_token: abc\n")
    assert load_config(config_dir).homeassistant.token == "abc"


def test_mqtt_without_tls_needs_explicit_opt_in(tmp_path: Path):
    with pytest.raises(ValueError, match="allow_insecure"):
        make_config(tmp_path, mqtt={"host": "broker"})
    assert make_config(tmp_path, mqtt={"host": "broker", "allow_insecure": True}).mqtt is not None


def test_umlauts_are_drawn_with_the_builtin_font():
    from pixelwand_sdk import Canvas
    from pixelwand_sdk.canvas import _plain_text

    assert _plain_text("FÜNF vor ZWÖLF") == ("FUNF vor ZWOLF", [1, 11])
    assert _plain_text("Straße – 5 €")[0] == "Strasse - 5 EUR"
    assert _plain_text("21.4°") == ("21.4°", [])  # vorhandene Zeichen bleiben unverändert

    def ink(text: str) -> tuple[int, int]:
        canvas = Canvas.new(40, 40)
        canvas.text(20, 20, text, "white", size=24, align="center", valign="middle")
        rows = canvas.pixels.any(axis=(1, 2)).nonzero()[0]
        return int(canvas.pixels.any(axis=2).sum()), int(rows.max() - rows.min() + 1)

    plain_pixels, plain_height = ink("U")
    umlaut_pixels, umlaut_height = ink("Ü")
    assert umlaut_pixels > plain_pixels and umlaut_height > plain_height  # zwei Punkte über dem U
    assert Canvas.text_size("Ü", size=24)[1] == umlaut_height
    assert Canvas.text_size("Ü", size=24)[0] == Canvas.text_size("U", size=24)[0]
