"""Simulator-Fassade für den Browser. Sie läuft hier unter normalem Python, im Browser unter Pyodide."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import ROOT
from pixelwand.browser import MAX_COLUMNS, MAX_ROWS, BrowserSimulator


@pytest.fixture
def sim(tmp_path: Path) -> BrowserSimulator:
    return BrowserSimulator(ROOT / "config", [ROOT / "store" / "plugins"], tmp_path / "var")


def call(sim: BrowserSimulator, method: str, **arguments: Any) -> Any:
    answer = json.loads(sim.call(method, json.dumps(arguments)))
    assert answer["ok"], answer
    return answer["value"]


def error(sim: BrowserSimulator, method: str, **arguments: Any) -> str:
    answer = json.loads(sim.call(method, json.dumps(arguments)))
    assert not answer["ok"]
    return str(answer["error"])


def test_starts_with_the_bundled_configuration_and_store_plugins(sim: BrowserSimulator):
    info = call(sim, "info")
    assert info["canvas"] == [192, 128] and info["panels"] == 6
    keys = {scene["key"] for scene in info["scenes"]}
    assert {"home", "plasma", "ticker", "wordclock", "aurora"} <= keys
    assert info["playlists"] == ["day", "night"] and info["status"]["manual_playlist"] == "day"
    assert "bell" in info["icons"] and "sensor.pv_power" in info["states"]


def test_tick_returns_one_rgb_frame(sim: BrowserSimulator):
    frame = sim.tick()
    assert len(frame) == sim.width * sim.height * 3
    assert any(frame) and 0 < sim.brightness <= 1


def test_every_layout_renders_every_scene_that_fits(sim: BrowserSimulator):
    for columns, rows in [(1, 1), (2, 1), (3, 2), (MAX_COLUMNS, MAX_ROWS)]:
        info = call(sim, "set_layout", columns=columns, rows=rows)
        assert info["canvas"] == [columns * 64, rows * 64]
        assert info["status"]["power_limit_watts"] == 30 * columns * rows
        for scene in info["scenes"]:
            if not scene["fits"]:
                continue
            call(sim, "show", scene=scene["key"])
            sim.tick()
            assert len(sim.tick()) == columns * rows * 64 * 64 * 3
            assert sim.player.last_error is None, (columns, rows, scene["key"])
    small = {scene["key"]: scene["fits"] for scene in call(sim, "set_layout", columns=1, rows=1)["scenes"]}
    assert small["wordclock"] is False and small["plasma"] is True
    assert "1 bis" in error(sim, "set_layout", columns=MAX_COLUMNS + 1, rows=1)


def test_layout_change_keeps_playlist_pin_and_brightness(sim: BrowserSimulator):
    call(sim, "set_brightness", percent=40)
    call(sim, "show", scene="fire")
    status = call(sim, "set_layout", columns=2, rows=2)["status"]
    assert status["brightness"] == 40 and status["pinned"] == "fire" and status["manual_playlist"] == "day"


def test_scene_can_be_edited_and_errors_are_reported(sim: BrowserSimulator):
    assert "core.plasma" in call(sim, "scene_source", scene="plasma")
    call(sim, "show", scene="plasma")
    sim.tick()
    call(sim, "update_scene", scene="plasma", source="type: core.color\ncolor: '#ff0000'\n")
    frame = sim.tick()
    assert frame[:3] == b"\xff\x00\x00" and call(sim, "status")["scene"] == "plasma"
    assert "speeed" in error(sim, "update_scene", scene="plasma", source="type: core.plasma\nspeeed: 2")
    assert "YAML" in error(sim, "update_scene", scene="plasma", source="type: [")
    assert "Mapping" in error(sim, "update_scene", scene="plasma", source="- 1")
    assert "type" in error(sim, "update_scene", scene="plasma", source="color: red")
    assert sim.config.scenes["plasma"]["type"] == "core.color"  # fehlerhafte Eingaben ändern nichts
    assert "Unbekannte Szene" in error(sim, "show", scene="nope")
    assert "Unbekannter Aufruf" in error(sim, "format_disk")


def test_rules_react_to_state_changes(sim: BrowserSimulator):
    sim.tick()
    call(sim, "set_state", entity="binary_sensor.tuerklingel", state="on")
    sim.tick()
    status = call(sim, "status")
    assert status["scene"] == "doorbell" and status["source"] == "interrupt"


def test_states_keep_their_attributes_and_notifications_interrupt(sim: BrowserSimulator):
    call(sim, "set_state", entity="weather.home", state="rainy")
    weather = sim.cache.get("weather.home")
    assert weather is not None and weather.state == "rainy" and weather.attributes["temperature"] == 7
    call(sim, "notify", text="Hallo", icon="bell", color="#00ff00")
    sim.tick()
    assert str(call(sim, "status")["scene"]).startswith("__notify")
    assert "text" in error(sim, "notify", text="  ")


def test_power_limit_dims_a_bright_scene(sim: BrowserSimulator):
    call(sim, "update_scene", scene="plasma", source="type: core.color\ncolor: white\n")
    call(sim, "show", scene="plasma")
    call(sim, "set_brightness", percent=100)
    call(sim, "set_power_limit", enabled=True, watts=60)
    sim.tick()
    limited = call(sim, "status")
    assert limited["power_limited"] and limited["power_watts"] <= 60.5 and sim.brightness < 0.6
    call(sim, "set_power_limit", enabled=False)
    sim.tick()
    assert call(sim, "status")["power_limit_enabled"] is False  # hochgeregelt wird sanft über die Zeit
    call(sim, "set_identify", on=True)
    sim.tick()
    assert call(sim, "status")["identify"] is True


def test_import_needs_nothing_that_is_missing_in_the_browser():
    """Im Browser fehlen aiohttp, watchfiles und cryptography; der Simulator darf sie nicht laden.

    Auch ``ssl`` fehlt dort. Das lässt sich hier nicht prüfen, weil asyncio es unter normalem Python selbst lädt.
    """
    code = (
        "import sys, pixelwand.browser\n"
        "print(sorted({'aiohttp', 'aiomqtt', 'watchfiles', 'cryptography', 'fastapi', 'uvicorn', 'pygame'}"
        " & set(sys.modules)))"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert result.stdout.strip() == "[]"
