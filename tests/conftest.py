from __future__ import annotations

from pathlib import Path

import pytest

from pixelwand.config.models import Config
from pixelwand.core.player import Player
from pixelwand.engine.state import StateCache
from pixelwand.engine.templates import HAAccess
from pixelwand.layout import build_layout
from pixelwand.outputs.base import NullOutput
from pixelwand.plugins import PluginManager

ROOT = Path(__file__).resolve().parents[1]


def make_config(tmp_path: Path, **overrides: object) -> Config:
    data: dict[str, object] = {
        "display": {"layout": {"preset": "grid", "columns": 2, "rows": 1}, "outputs": [{"type": "null"}]},
        "scenes": {
            "a": {"type": "core.color", "color": "red"},
            "b": {"type": "core.color", "color": "blue"},
            "c": {"type": "core.plasma"},
        },
        "playlists": {
            "main": {"items": [{"scene": "a", "duration": 10}, {"scene": "b", "duration": 10}]},
            "other": {"items": [{"scene": "c", "duration": 5}]},
        },
        "default_playlist": "main",
        "plugins": {"data_dir": str(tmp_path / "var")},
        "assets_dir": str(tmp_path / "assets"),
    }
    data.update(overrides)
    return Config.model_validate(data)


@pytest.fixture
def cache() -> StateCache:
    return StateCache()


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return make_config(tmp_path)


@pytest.fixture
def plugins(config: Config, cache: StateCache):
    manager = PluginManager(config.plugins, config.assets_dir, cache)
    manager.discover()
    yield manager
    manager.shutdown()


@pytest.fixture
def player(config: Config, plugins: PluginManager, cache: StateCache) -> Player:
    return Player(config, build_layout(config.display), plugins, HAAccess(cache), [NullOutput()])
