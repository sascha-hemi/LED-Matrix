from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT
from pixelwand.app import App, history_entities
from pixelwand.web.server import create_app


@pytest.fixture
def core(tmp_path: Path):
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    for name in ("display.yaml", "playlists.yaml"):
        shutil.copy(ROOT / "config" / name, config_dir / name)
    scenes = yaml.safe_load((ROOT / "config" / "scenes.yaml").read_text())
    scenes["scenes"] = {k: v for k, v in scenes["scenes"].items() if v["type"].startswith("core.")}
    (config_dir / "scenes.yaml").write_text(yaml.safe_dump(scenes, allow_unicode=True))
    (config_dir / "pixelwand.yaml").write_text("plugins: {data_dir: var}\n")
    application = App(config_dir)
    yield application
    application.player.close()
    application.plugins.shutdown()


@pytest.fixture
def client(core: App) -> TestClient:
    return TestClient(create_app(core))


def test_status_and_controls(core: App, client: TestClient):
    core.player.tick()
    status = client.get("/api/status").json()
    assert status["canvas"] == [192, 128] and "home" in status["scenes"]
    assert client.post("/api/show", json={"scene": "plasma"}).status_code == 200
    assert core.player.scheduler.pinned == "plasma"
    assert client.post("/api/show", json={"scene": None}).status_code == 200
    assert client.post("/api/show", json={"scene": "gibtsnicht"}).status_code == 404
    assert client.post("/api/playlist", json={"name": "night"}).status_code == 200
    assert client.post("/api/playlist", json={"name": "nope"}).status_code == 404
    assert client.post("/api/brightness", json={"value": 0}).status_code == 422
    assert client.post("/api/notify", json={}).status_code == 400
    assert client.post("/api/notify", json={"text": "Hallo"}).status_code == 200


def test_power_limit_is_adjustable_and_persisted(core: App, client: TestClient):
    response = client.post("/api/power-limit", json={"max_watts": 90, "supplies": {"psu-a": 45}})
    assert response.status_code == 200
    assert core.player.power.max_watts == 90 and core.player.power.supply_limits["psu-a"] == 45
    assert client.post("/api/power-limit", json={"supplies": {"fremd": 10}}).status_code == 404
    assert core.reload()
    assert core.player.power.max_watts == 90  # überlebt Neuladen und Neustart


def test_layout_can_be_rearranged(core: App, client: TestClient):
    layout = client.get("/api/layout").json()
    assert len(layout["panels"]) == 6
    row = [{"output": i // 2, "index": i % 2, "x": i * 64, "y": 0, "rotate": 0} for i in range(6)]
    assert client.put("/api/layout", json={"panels": row}).status_code == 200
    assert client.get("/api/status").json()["canvas"] == [384, 64]
    core.player.tick()  # Szenen laufen auf der neuen Leinwand
    assert core.player.status()["last_error"] is None
    overlapping = [dict(row[0]), {**row[1], "x": 10}]
    response = client.put("/api/layout", json={"panels": overlapping})
    assert response.status_code == 400 and "überlappen" in response.json()["detail"]
    assert client.get("/api/status").json()["canvas"] == [384, 64]


def test_invalid_config_keeps_the_running_one(core: App):
    path = core.config_dir / "playlists.yaml"
    path.write_text("playlists: {day: {items: [{scene: fehlt}]}}\n")
    assert not core.reload()
    assert "fehlt" in core.reload_error
    assert "day" in core.config.playlists and core.config.playlists["day"].items[0].scene == "home"


def test_token_protects_api_and_preview(core: App):
    core.config.web.auth_token = "geheim"
    client = TestClient(create_app(core))
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer falsch"}).status_code == 401
    assert client.get("/api/status", headers={"Authorization": "Bearer geheim"}).status_code == 200
    assert client.get("/").status_code == 200
    with pytest.raises(Exception), client.websocket_connect("/ws/preview"):  # noqa: B017
        pass


def test_preview_stream_delivers_frames(core: App, client: TestClient):
    with client.websocket_connect("/ws/preview") as socket:
        core.player.tick()
        packet = socket.receive_bytes()
    width, height = int.from_bytes(packet[0:2], "little"), int.from_bytes(packet[2:4], "little")
    assert (width, height) == (192, 128) and len(packet) == 5 + width * height * 3


def test_plugins_and_store_listing(client: TestClient):
    plugins = client.get("/api/plugins").json()
    assert plugins[0]["id"] == "dev.pixelwand.core" and plugins[0]["bundled"]
    assert client.delete("/api/plugins/dev.pixelwand.core").status_code == 400
    assert client.get("/api/store").json()["entries"] == []
    assert client.post("/api/store/install", json={"id": "nix"}).status_code == 404


def test_history_entities_are_collected_from_scenes():
    scenes = {
        "x": {
            "type": "core.dashboard",
            "widgets": [{"type": "core.sparkline", "entity": "sensor.pv", "hours": 6}],
        }
    }
    assert history_entities(scenes) == {"sensor.pv": 6.0}
