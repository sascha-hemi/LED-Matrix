from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import pixelwand
from conftest import make_config
from pixelwand import selfupdate
from pixelwand.integrations.mqtt import MqttBridge
from pixelwand.selfupdate import (
    Release,
    SelfUpdateError,
    SelfUpdateService,
    Updater,
    UpdateSettings,
    add_release,
    backup_install,
    download_wheel,
    fetch_manifest,
    load_settings,
    parse_manifest,
    pick_release,
    read_result,
    restore_install,
)
from test_plugins import minisign

CURRENT = pixelwand.__version__
WHEEL = "pixelwand-9.0.0-py3-none-any.whl"


def publish(
    directory: Path, version: str = "9.0.0", content: bytes = b"wheel-inhalt", **extra: object
) -> UpdateSettings:
    """Legt ein Paket und eine Release-Liste in ``directory`` ab."""
    directory.mkdir(parents=True, exist_ok=True)
    name = f"pixelwand-{version}-py3-none-any.whl"
    (directory / name).write_bytes(content)
    manifest = directory / "releases.json"
    data = json.loads(manifest.read_text()) if manifest.exists() else {"releases": []}
    data["releases"].append({"version": version, "url": name, "sha256": hashlib.sha256(content).hexdigest(), **extra})
    manifest.write_text(json.dumps(data))
    return UpdateSettings(manifest_url=str(manifest))


# --- Einstellungen und Release-Liste -------------------------------------------------


def test_settings_missing_means_disabled_and_remote_needs_https_and_key(tmp_path: Path):
    path = tmp_path / "update.yaml"
    assert load_settings(path) is None
    path.write_text("manifest_url: http://example.org/releases.json\nkey: abc\n")
    with pytest.raises(SelfUpdateError, match="https"):
        load_settings(path)
    path.write_text("manifest_url: https://example.org/releases.json\n")
    with pytest.raises(SelfUpdateError, match="Signaturschlüssel"):
        load_settings(path)
    path.write_text("manifest_url: /srv/releases.json\nunbekannt: 1\n")
    with pytest.raises(SelfUpdateError, match="ungültig"):
        load_settings(path)


def test_pick_release_takes_newest_compatible_stable():
    releases = parse_manifest(
        json.dumps(
            {
                "releases": [
                    {"version": "0.0.1", "url": "a.whl", "sha256": "0" * 64},
                    {"version": "9.1.0", "url": "b.whl", "sha256": "0" * 64},
                    {"version": "9.2.0rc1", "url": "c.whl", "sha256": "0" * 64},
                    {"version": "9.9.0", "url": "d.whl", "sha256": "0" * 64, "requires_python": ">=99"},
                ]
            }
        ).encode()
    )
    assert pick_release(releases, CURRENT).version == "9.1.0"
    assert pick_release(releases, CURRENT, allow_prerelease=True).version == "9.2.0rc1"
    assert pick_release(releases, "9.1.0") is None


@pytest.mark.parametrize(
    "broken",
    [
        b"kein json",
        b'{"releases": [{"version": "1.0"}]}',
        b'{"releases": [{"version": "x", "url": "a", "sha256": "0"}]}',
    ],
)
def test_invalid_manifest_is_rejected(broken: bytes):
    with pytest.raises(SelfUpdateError):
        parse_manifest(broken)


async def test_signed_manifest_is_verified(tmp_path: Path):
    settings = publish(tmp_path)
    manifest = Path(settings.manifest_url)
    signature, key = minisign(manifest.read_bytes())
    Path(str(manifest) + ".minisig").write_text(signature)
    signed = UpdateSettings(manifest_url=str(manifest), key=key)
    assert (await fetch_manifest(signed))[0].version == "9.0.0"
    manifest.write_text(manifest.read_text().replace("9.0.0", "9.0.1"))  # nachträglich verändert
    with pytest.raises(SelfUpdateError, match="Signatur"):
        await fetch_manifest(signed)


async def test_download_checks_hash_and_name(tmp_path: Path):
    settings = publish(tmp_path / "quelle")
    release = (await fetch_manifest(settings))[0]
    wheel = await download_wheel(settings, release, tmp_path / "cache")
    assert wheel.name == WHEEL and wheel.read_bytes() == b"wheel-inhalt"
    (tmp_path / "quelle" / WHEEL).write_bytes(b"manipuliert")
    with pytest.raises(SelfUpdateError, match="SHA-256"):
        await download_wheel(settings, release, tmp_path / "cache")
    assert not (tmp_path / "cache" / WHEEL).exists()
    evil = Release(version="9.0.0", url="../../etc/passwd", sha256="0" * 64)
    with pytest.raises(SelfUpdateError, match="Paketname"):
        await download_wheel(settings, evil, tmp_path / "cache")


def test_add_release_builds_sorted_manifest(tmp_path: Path):
    manifest = tmp_path / "releases.json"
    for version in ("0.3.0", "0.2.0", "0.3.0"):
        wheel = tmp_path / f"pixelwand-{version}-py3-none-any.whl"
        wheel.write_bytes(version.encode())
        add_release(manifest, wheel, None, f"Version {version}", ">=3.11", "2026-12-01")
    releases = parse_manifest(manifest.read_bytes())
    assert [r.version for r in releases] == ["0.2.0", "0.3.0"]
    assert releases[1].sha256 == hashlib.sha256(b"0.3.0").hexdigest()
    with pytest.raises(SelfUpdateError):
        add_release(manifest, tmp_path / "anderes-1.0-py3-none-any.whl", None, "", ">=3.11", "")


# --- Helfer: Sicherung, Test, Zurückrollen -------------------------------------------


def fake_site(tmp_path: Path, version: str = CURRENT) -> Path:
    site = tmp_path / "site-packages"
    for name in ("pixelwand", "pixelwand_sdk"):
        (site / name).mkdir(parents=True)
        (site / name / "__init__.py").write_text(f"version = '{version}'\n")
    (site / f"pixelwand-{version}.dist-info").mkdir()
    (site / "numpy").mkdir()
    return site


def installed(site: Path) -> str:
    return (site / "pixelwand" / "__init__.py").read_text().split("'")[1]


def test_backup_and_restore_only_touch_pixelwand(tmp_path: Path):
    site = fake_site(tmp_path)
    backup_install(site, tmp_path / "backup")
    (site / "pixelwand" / "__init__.py").write_text("version = '9.0.0'\n")
    (site / f"pixelwand-{CURRENT}.dist-info").rename(site / "pixelwand-9.0.0.dist-info")
    restore_install(site, tmp_path / "backup")
    assert installed(site) == CURRENT
    assert sorted(p.name for p in site.iterdir()) == [
        "numpy",
        "pixelwand",
        f"pixelwand-{CURRENT}.dist-info",
        "pixelwand_sdk",
    ]


class FakeUpdater(Updater):
    """Ersetzt pip und systemd durch Attrappen; Sicherung, Hash-Prüfung und Ablauf bleiben echt."""

    health: str | None = None
    restart_problems: list[str | None]
    install_error: str | None = None

    def install_wheel(self, wheel: Path) -> None:
        if self.install_error:
            raise SelfUpdateError(self.install_error)
        version = wheel.name.split("-")[1]
        (self.site / "pixelwand" / "__init__.py").write_text(f"version = '{version}'\n")
        (self.site / f"pixelwand-{self.current}.dist-info").rename(self.site / f"pixelwand-{version}.dist-info")

    def health_check(self, version: str) -> str | None:
        return self.health

    def restart_service(self) -> str | None:
        self.restarts = getattr(self, "restarts", 0) + 1
        return self.restart_problems.pop(0) if self.restart_problems else None


def updater(tmp_path: Path, settings: UpdateSettings, restart: str = "systemd") -> FakeUpdater:
    instance = FakeUpdater(settings, tmp_path / "config", tmp_path / "state", restart, site=fake_site(tmp_path))
    instance.restart_problems = []
    return instance


def test_successful_update(tmp_path: Path):
    helper = updater(tmp_path, publish(tmp_path / "quelle", notes="Neu"))
    result = helper.apply()
    assert result.ok and (result.previous, result.version) == (CURRENT, "9.0.0")
    assert installed(helper.site) == "9.0.0" and helper.restarts == 1
    assert read_result(tmp_path / "state").message == "Aktualisiert auf 9.0.0"


def test_nothing_to_do_when_current(tmp_path: Path):
    helper = updater(tmp_path, publish(tmp_path / "quelle", version="0.0.1"))
    result = helper.apply()
    assert result.ok and result.version == CURRENT and "aktuell" in result.message
    assert not hasattr(helper, "restarts")


def test_failed_health_check_restores_previous_version(tmp_path: Path):
    helper = updater(tmp_path, publish(tmp_path / "quelle"))
    helper.health = "Konfigurationsprüfung schlägt fehl"
    result = helper.apply()
    assert not result.ok and result.rolled_back and "Zurückgerollt" in result.message
    assert installed(helper.site) == CURRENT
    assert (helper.site / f"pixelwand-{CURRENT}.dist-info").is_dir() and not (
        helper.site / "pixelwand-9.0.0.dist-info"
    ).exists()
    assert helper.restarts == 1  # alte Version wird wieder gestartet


def test_unstable_service_after_restart_is_rolled_back(tmp_path: Path):
    helper = updater(tmp_path, publish(tmp_path / "quelle"))
    helper.restart_problems = ["Dienst läuft mit der neuen Version nicht stabil"]
    result = helper.apply()
    assert not result.ok and result.rolled_back and "nicht stabil" in result.message
    assert installed(helper.site) == CURRENT and helper.restarts == 2


def test_failed_install_and_bad_hash_leave_installation_untouched(tmp_path: Path):
    helper = updater(tmp_path, publish(tmp_path / "quelle"))
    helper.install_error = "pip meldet einen Fehler"
    assert "pip meldet" in helper.apply().message and installed(helper.site) == CURRENT
    (tmp_path / "quelle" / WHEEL).write_bytes(b"manipuliert")
    helper.install_error = None
    result = helper.apply()
    assert not result.ok and "SHA-256" in result.message and installed(helper.site) == CURRENT


def test_development_install_is_not_updated(tmp_path: Path):
    helper = Updater(publish(tmp_path / "quelle"), tmp_path / "config", tmp_path / "state")
    result = helper.apply()
    assert not result.ok and "Entwicklungsinstallation" in result.message


# --- Dienstseite ----------------------------------------------------------------------


def service(tmp_path: Path, settings: UpdateSettings | None) -> SelfUpdateService:
    path = tmp_path / "update.yaml"
    if settings is not None:
        path.write_text(json.dumps(settings.model_dump()))
    return SelfUpdateService(path, tmp_path / "config", lambda: tmp_path / "var")


async def test_service_reports_available_update(tmp_path: Path):
    updates = service(tmp_path, publish(tmp_path / "quelle", notes="Fehlerbehebungen"))
    assert not updates.status()["update_available"]
    assert (await updates.check()).version == "9.0.0"
    status = updates.status()
    assert (status["installed"], status["latest"], status["notes"]) == (CURRENT, "9.0.0", "Fehlerbehebungen")
    assert status["configured"] and not status["supported"] and "Entwicklungsinstallation" in status["reason"]
    with pytest.raises(SelfUpdateError, match="Entwicklungsinstallation"):
        await updates.install()


async def test_service_without_settings_and_with_broken_source(tmp_path: Path):
    updates = service(tmp_path, None)
    assert await updates.check() is None and not updates.status()["configured"]
    broken = service(tmp_path, UpdateSettings(manifest_url=str(tmp_path / "fehlt.json")))
    assert await broken.check() is None and "nicht lesbar" in broken.status()["error"]


async def test_request_is_handed_to_systemd_helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(selfupdate, "install_kind", lambda: (True, ""))
    monkeypatch.setenv(selfupdate.HELPER_ENV, "systemd")
    monkeypatch.setenv(selfupdate.STATE_ENV, str(tmp_path / "state"))
    updates = service(tmp_path, publish(tmp_path / "quelle"))
    with pytest.raises(SelfUpdateError, match="kein Update"):
        await updates.install()
    await updates.check()
    await updates.install()
    request = tmp_path / "var" / "self-update" / "request"
    assert request.is_file() and updates.in_progress
    with pytest.raises(SelfUpdateError, match="läuft bereits"):
        await updates.install()
    # Der Helfer meldet sein Ergebnis im eigenen Ordner; danach gilt das Update als abgeschlossen
    selfupdate._write_result(
        tmp_path / "state", selfupdate.Result(time.time() + 1, False, CURRENT, "9.0.0", True, "Zurückgerollt")
    )
    assert not updates.in_progress
    assert updates.status()["last_result"]["rolled_back"]


# --- Home Assistant und Web-API -------------------------------------------------------


class Core:
    def __init__(self, updates: SelfUpdateService) -> None:
        self.self_update = updates
        self.requests = 0

    def request_self_update(self) -> None:
        self.requests += 1


async def test_mqtt_update_entity_for_pixelwand(tmp_path: Path):
    updates = service(tmp_path, publish(tmp_path / "quelle", notes="Fehlerbehebungen"))
    core = Core(updates)
    config = make_config(tmp_path, mqtt={"host": "broker", "device_id": "wz", "allow_insecure": True})
    bridge = MqttBridge(config, lambda: None, lambda: None, core)  # type: ignore[arg-type, return-value]
    topic, payload = bridge.self_update_discovery()
    assert topic == "homeassistant/update/wz/pixelwand/config"
    assert (payload["state_topic"], payload["command_topic"]) == ("pixelwand/wz/update", "pixelwand/wz/set/self_update")
    assert bridge.self_update_state()["latest_version"] == CURRENT
    with pytest.raises(KeyError, match="kein Update"):
        bridge.handle("pixelwand/wz/set/self_update", "install")
    await updates.check()
    state = bridge.self_update_state()
    assert (state["installed_version"], state["latest_version"], state["in_progress"]) == (CURRENT, "9.0.0", False)
    bridge.handle("pixelwand/wz/set/self_update", "install")
    assert core.requests == 1
    assert (
        "nicht eingerichtet"
        in MqttBridge(config, lambda: None, lambda: None, Core(service(tmp_path / "x", None))).self_update_state()[
            "release_summary"
        ]
    )  # type: ignore[arg-type, return-value]


def test_web_self_update_endpoints(tmp_path: Path):
    import shutil

    from conftest import ROOT
    from pixelwand.app import App
    from pixelwand.web.server import create_app

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    shutil.copy(ROOT / "config" / "display.yaml", config_dir / "display.yaml")
    (config_dir / "pixelwand.yaml").write_text("plugins: {data_dir: var}\n")
    settings = publish(tmp_path / "quelle", notes="Neu")
    (tmp_path / "update.yaml").write_text(json.dumps(settings.model_dump()))
    core = App(config_dir)
    client = TestClient(create_app(core))
    try:
        assert client.get("/api/self-update").json()["latest"] == CURRENT
        checked = client.post("/api/self-update/check").json()
        assert checked["update_available"] and checked["latest"] == "9.0.0"
        status = client.get("/api/status").json()
        assert status["self_update_available"] and status["version"] == CURRENT
        refused = client.post("/api/self-update/install")
        assert refused.status_code == 400 and "Entwicklungsinstallation" in refused.json()["detail"]
    finally:
        core.player.close()
        core.plugins.shutdown()
