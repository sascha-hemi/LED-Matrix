from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT, make_config
from pixelwand.app import App
from pixelwand.config.models import Config
from pixelwand.engine.state import StateCache
from pixelwand.integrations.mqtt import MqttBridge
from pixelwand.plugins import PluginManager
from pixelwand.plugins.manifest import Permissions
from pixelwand.plugins.scaffold import create_plugin
from pixelwand.plugins.updates import PermissionsRequired, UpdateError, UpdateService, permissions_added
from pixelwand.web.server import create_app

PLUGIN = "de.test.demo"
SCENE = f"{PLUGIN}/example"


class Harness:
    """Update-Dienst mit echtem Plugin-Manager und einer lokalen Quelle, deren Plugin sich verändern lässt."""

    def __init__(self, tmp_path: Path, policy: str = "notify", isolate: bool = True, use_scene: bool = False) -> None:
        self.source = tmp_path / "source"
        self.plugin_dir = self.source / "demo"
        create_plugin(self.plugin_dir, PLUGIN, "Demo")
        scenes = {"a": {"type": "core.color"}, "b": {"type": "core.color"}, "c": {"type": "core.plasma"}}
        if use_scene:
            scenes["demo"] = {"type": SCENE}
        self.config: Config = make_config(
            tmp_path,
            scenes=scenes,
            plugins={
                "data_dir": str(tmp_path / "var"),
                "auto_update": policy,
                "isolate": isolate,
                "sources": [{"name": "lokal", "path": str(self.source)}],
            },
        )
        self.manager: PluginManager
        self.reloads = 0
        self._build()
        self.manager.installer.install_dir(self.plugin_dir)
        self._build()
        self.service = UpdateService(lambda: self.manager, lambda: self.config, self._reload, lambda: (64, 64))

    def _build(self) -> None:
        if hasattr(self, "manager"):
            self.manager.shutdown()
        entries = self.manager.store.entries if hasattr(self, "manager") else []
        self.manager = PluginManager(self.config.plugins, self.config.assets_dir, StateCache())
        self.manager.discover()
        self.manager.store.entries = entries

    def _reload(self) -> bool:
        self.reloads += 1
        self._build()
        return True

    def release(self, version: str, code: str | None = None, permissions: str | None = None) -> None:
        """Veröffentlicht eine neue Version in der Quelle."""
        manifest = self.plugin_dir / "plugin.toml"
        text = manifest.read_text()
        current = text.split('version     = "')[1].split('"')[0]
        text = text.replace(f'version     = "{current}"', f'version     = "{version}"')
        if permissions is not None:
            text = text.replace("network = []", permissions)
        manifest.write_text(text)
        if code is not None:
            module = self.plugin_dir / "src" / "demo" / "__init__.py"
            module.write_text(module.read_text() + "\n" + code + "\n")

    @property
    def installed(self) -> str:
        return self.manager.plugins[PLUGIN].manifest.plugin.version

    def close(self) -> None:
        self.manager.shutdown()


@pytest.fixture
def harness(tmp_path: Path):
    instance = Harness(tmp_path)
    yield instance
    instance.close()


def test_permissions_added_lists_only_new_rights():
    old = Permissions.model_validate({"network": ["a.example"], "homeassistant": {"read": ["sensor.x"]}})
    new = Permissions.model_validate(
        {"network": ["a.example", "b.example"], "homeassistant": {"read": ["sensor.x", "lock.*"]}, "storage": "plugin"}
    )
    added = permissions_added(old, new)
    assert added == ["Netzwerkzugriff auf b.example", "Home-Assistant-Entities lesen: lock.*", "eigene Daten speichern"]
    assert permissions_added(new, old) == []


async def test_no_update_when_current(harness: Harness):
    assert await harness.service.check() == []
    with pytest.raises(UpdateError, match="keine neuere"):
        await harness.service.update(PLUGIN)


async def test_update_installs_new_version(harness: Harness):
    harness.release("0.2.0")
    updates = await harness.service.check()
    assert [(u.id, u.installed, u.latest, u.automatic) for u in updates] == [(PLUGIN, "0.1.0", "0.2.0", False)]
    result = await harness.service.update(PLUGIN)
    assert result.ok and (result.previous, result.version) == ("0.1.0", "0.2.0")
    assert harness.installed == "0.2.0" and harness.reloads == 1
    assert harness.service.available == []
    assert harness.service.history[0]["ok"]


async def test_broken_import_is_rolled_back_and_not_retried(tmp_path: Path):
    harness = Harness(tmp_path, policy="all")
    try:
        harness.release("0.2.0", code="import modul_das_es_nicht_gibt")
        await harness.service.check()
        assert harness.service.available[0].automatic
        result = (await harness.service.run_automatic())[0]
        assert not result.ok and result.rolled_back and "modul_das_es_nicht_gibt" in result.message
        assert harness.installed == "0.1.0"
        info = harness.service.available[0]
        assert info.failed and not info.automatic
        assert await harness.service.run_automatic() == []  # dieselbe Version nicht noch einmal versuchen
        # Eine reparierte Folgeversion wird wieder automatisch eingespielt
        module = harness.plugin_dir / "src" / "demo" / "__init__.py"
        module.write_text(module.read_text().replace("import modul_das_es_nicht_gibt", ""))
        harness.release("0.2.1")
        await harness.service.check()
        assert (await harness.service.run_automatic())[0].ok
        assert harness.installed == "0.2.1"
        assert json.loads((tmp_path / "var" / "updates.json").read_text())["failed"] == {}
    finally:
        harness.close()


@pytest.mark.parametrize("isolate", [True, False])
async def test_scene_that_fails_to_render_is_rolled_back(tmp_path: Path, isolate: bool):
    harness = Harness(tmp_path, isolate=isolate, use_scene=True)
    try:
        broken = (
            "def _kaputt(self, canvas, t, dt):\n    raise RuntimeError('Renderfehler')\nExampleScene.render = _kaputt"
        )
        harness.release("0.2.0", code=broken)
        await harness.service.check()
        result = await harness.service.update(PLUGIN)
        assert (
            not result.ok
            and result.rolled_back
            and "Renderfehler" in result.message
            and "Szene 'demo'" in result.message
        )
        assert harness.installed == "0.1.0"
        # Die alte Version zeichnet danach wieder
        scene = harness.manager.create("scene", SCENE, {}, (64, 64))
        from pixelwand_sdk import Canvas

        canvas = Canvas.new(64, 64)
        scene.render(canvas, 0.0, 0.0)
        assert canvas.pixels.any() and getattr(scene, "error", None) is None
    finally:
        harness.close()


async def test_update_without_isolation_loads_new_code(tmp_path: Path):
    harness = Harness(tmp_path, isolate=False)
    try:
        assert not hasattr(harness.manager.create("scene", SCENE, {}, (64, 64)), "marke")
        harness.release("0.2.0", code="ExampleScene.marke = 'neu'")
        await harness.service.check()
        assert (await harness.service.update(PLUGIN)).ok
        assert harness.manager.create("scene", SCENE, {}, (64, 64)).marke == "neu"
    finally:
        harness.close()


async def test_new_permissions_need_consent_and_block_automatic_updates(tmp_path: Path):
    harness = Harness(tmp_path, policy="all")
    try:
        harness.release("0.2.0", permissions='network = ["api.example.com"]')
        await harness.service.check()
        info = harness.service.available[0]
        assert info.new_permissions == ["Netzwerkzugriff auf api.example.com"] and not info.automatic
        assert await harness.service.run_automatic() == []
        with pytest.raises(PermissionsRequired) as caught:
            await harness.service.update(PLUGIN)
        assert caught.value.added == ["Netzwerkzugriff auf api.example.com"]
        assert harness.installed == "0.1.0"
        assert (await harness.service.update(PLUGIN, accept_permissions=True)).ok
        assert harness.manager.plugins[PLUGIN].manifest.permissions.network == ["api.example.com"]
    finally:
        harness.close()


@pytest.mark.parametrize(
    ("policy", "version", "automatic"),
    [
        ("off", "0.2.0", False),
        ("notify", "0.2.0", False),
        ("minor", "0.2.0", True),
        ("minor", "1.0.0", False),
        ("all", "1.0.0", True),
    ],
)
async def test_policy_decides_what_is_automatic(tmp_path: Path, policy: str, version: str, automatic: bool):
    harness = Harness(tmp_path, policy=policy)
    try:
        harness.release(version)
        await harness.service.check()
        assert harness.service.available[0].automatic is automatic
        results = await harness.service.run_automatic()
        assert (harness.installed == version) is automatic and len(results) == int(automatic)
    finally:
        harness.close()


async def test_incompatible_versions_are_not_offered(harness: Harness):
    manifest = harness.plugin_dir / "plugin.toml"
    manifest.write_text(manifest.read_text().replace('">=1.0,<2.0"', '">=9.0"'))
    harness.release("0.2.0")
    assert await harness.service.check() == []


# --- Home Assistant (MQTT) -----------------------------------------------------------


class Core:
    def __init__(self, harness: Harness) -> None:
        self._harness = harness
        self.updates = harness.service
        self.requested: list[str] = []
        self.updates.request = self.requested.append  # type: ignore[method-assign]

    @property
    def plugins(self) -> PluginManager:
        return self._harness.manager


async def test_mqtt_exposes_update_entities(harness: Harness, tmp_path: Path):
    config = make_config(tmp_path, mqtt={"host": "broker", "device_id": "wz", "allow_insecure": True})
    core = Core(harness)
    bridge = MqttBridge(config, lambda: None, lambda: None, core)  # type: ignore[arg-type, return-value]
    assert bridge.plugin_update_states()[PLUGIN]["latest_version"] == "0.1.0"
    harness.release("0.2.0", permissions='network = ["api.example.com"]')
    await harness.service.check()
    state = bridge.plugin_update_states()[PLUGIN]
    assert (state["installed_version"], state["latest_version"], state["title"]) == ("0.1.0", "0.2.0", "Demo")
    assert "zusätzliche Berechtigungen" in state["release_summary"]
    topic, payload = bridge.plugin_discovery(PLUGIN, "Demo")
    assert topic == "homeassistant/update/wz/plugin_de_test_demo/config"
    assert payload["command_topic"] == f"pixelwand/wz/set/plugin_update/{PLUGIN}"
    assert payload["state_topic"] == "pixelwand/wz/plugins/plugin_de_test_demo"
    bridge.handle(payload["command_topic"], "install")
    assert core.requested == [PLUGIN]
    with pytest.raises(KeyError):
        bridge.handle("pixelwand/wz/set/plugin_update/gibt.es.nicht", "install")


# --- Web-API -------------------------------------------------------------------------


def test_web_update_and_rollback(tmp_path: Path):
    source = tmp_path / "source"
    create_plugin(source / "demo", PLUGIN, "Demo")
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    shutil.copy(ROOT / "config" / "display.yaml", config_dir / "display.yaml")
    (config_dir / "scenes.yaml").write_text(yaml.safe_dump({"scenes": {"clock": {"type": "core.clock"}}}))
    (config_dir / "pixelwand.yaml").write_text(
        yaml.safe_dump({"plugins": {"data_dir": "var", "sources": [{"name": "lokal", "path": str(source)}]}})
    )
    core = App(config_dir)
    client = TestClient(create_app(core))
    try:
        assert client.post("/api/updates/check").json()["updates"] == []
        assert client.post("/api/store/install", json={"id": PLUGIN, "accept_permissions": True}).status_code == 200
        manifest = source / "demo" / "plugin.toml"
        manifest.write_text(
            manifest.read_text().replace('"0.1.0"', '"0.2.0"').replace("network = []", 'network = ["x.example"]')
        )
        updates = client.post("/api/updates/check").json()["updates"]
        assert [(u["installed"], u["latest"]) for u in updates] == [("0.1.0", "0.2.0")]
        assert client.get("/api/status").json()["updates_available"] == 1
        listed = next(p for p in client.get("/api/plugins").json() if p["id"] == PLUGIN)
        assert listed["update"]["latest"] == "0.2.0" and not listed["can_rollback"]

        refused = client.post(f"/api/plugins/{PLUGIN}/update", json={})
        assert refused.status_code == 409 and refused.json()["detail"]["new_permissions"] == [
            "Netzwerkzugriff auf x.example"
        ]
        done = client.post(f"/api/plugins/{PLUGIN}/update", json={"accept_permissions": True}).json()
        assert done["ok"] and done["version"] == "0.2.0"
        listed = next(p for p in client.get("/api/plugins").json() if p["id"] == PLUGIN)
        assert listed["version"] == "0.2.0" and listed["update"] is None and listed["can_rollback"]
        assert client.get("/api/updates").json()["history"][0]["ok"]

        assert client.post(f"/api/plugins/{PLUGIN}/rollback").json()["version"] == "0.1.0"
        assert client.post(f"/api/plugins/{PLUGIN}/update", json={}).status_code == 409
        assert client.post("/api/plugins/dev.pixelwand.core/update", json={}).status_code == 400
    finally:
        core.player.close()
        core.plugins.shutdown()
