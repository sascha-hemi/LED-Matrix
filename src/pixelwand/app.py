"""Anwendung: verdrahtet Konfiguration, Plugins, Player, Integrationen und Web-UI."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
import signal
import socket
import time
from pathlib import Path
from typing import Any

import yaml
from watchfiles import awatch

from pixelwand.config import Config, ConfigError, load_config
from pixelwand.config.models import DisplayConfig, OutputConfig, PanelConfig
from pixelwand.core.player import Player
from pixelwand.engine.rules import RuleEngine
from pixelwand.engine.state import StateCache
from pixelwand.engine.templates import HAAccess
from pixelwand.layout import Layout, LayoutError, build_layout
from pixelwand.outputs import Output, WebPreviewOutput, create_output
from pixelwand.plugins import PluginManager
from pixelwand.plugins.updates import UpdateService
from pixelwand.selfupdate import SelfUpdateService, default_settings_path

log = logging.getLogger(__name__)


def sd_notify(message: str) -> None:
    """Meldet sich bei systemd (READY, WATCHDOG). Ohne systemd passiert nichts."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    with contextlib.suppress(OSError), socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(message.encode(), address)


def history_entities(scenes: dict[str, dict[str, Any]]) -> dict[str, float]:
    """Sucht Verlaufs-Widgets in der Szenenkonfiguration: Entity → Stunden."""
    found: dict[str, float] = {}

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if str(node.get("type", "")).endswith("sparkline") and isinstance(node.get("entity"), str):
                found[node["entity"]] = max(found.get(node["entity"], 0.0), float(node.get("hours", 12)))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(scenes)
    return found


class App:
    def __init__(
        self, config_dir: Path, simulator: bool = False, web: bool = True, update_settings: Path | None = None
    ) -> None:
        self.config_dir = config_dir
        self._simulator = simulator
        self._web_enabled = web
        self.cache = StateCache()
        self.config: Config = load_config(config_dir)
        self.plugins: PluginManager
        self.layout: Layout
        self.player: Player
        self.rules: RuleEngine
        self.outputs: list[Output] = []
        self.preview: WebPreviewOutput | None = None
        self.ha_client: Any = None
        self.mqtt_bridge: Any = None
        self._display_signature: str | None = None
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._stop = asyncio.Event()
        self.reload_error: str | None = None
        self._web_server: Any = None
        self._build(self.config, first=True)
        self.restart_requested = False
        self.self_update = SelfUpdateService(
            update_settings or default_settings_path(config_dir), config_dir, lambda: self.config.plugins.data_dir
        )
        self.updates = UpdateService(
            lambda: self.plugins, lambda: self.config, self.reload, lambda: (self.layout.width, self.layout.height)
        )

    # --- Aufbau -------------------------------------------------------------------

    @property
    def _runtime_file(self) -> Path:
        return self.config.plugins.data_dir / "runtime.json"

    def _load_runtime(self) -> dict[str, Any]:
        try:
            return dict(json.loads(self._runtime_file.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError):
            return {}

    def save_runtime(self) -> None:
        """Merkt sich zur Laufzeit geänderte Werte (Helligkeit, Limits) über Neustarts hinweg."""
        data = {
            "brightness": self.player.brightness,
            "power_limit_enabled": self.player.power.enabled,
            "max_watts": self.player.power.max_watts,
            "supply_limits": self.player.power.supply_limits,
        }
        try:
            self._runtime_file.parent.mkdir(parents=True, exist_ok=True)
            self._runtime_file.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("Laufzeitwerte ließen sich nicht speichern: %s", exc)

    def _apply_runtime(self, player: Player) -> None:
        data = self._load_runtime()
        if "brightness" in data:
            player.set_brightness(int(data["brightness"]))
        if "power_limit_enabled" in data:
            player.power.enabled = bool(data["power_limit_enabled"])
        if "max_watts" in data:
            player.power.max_watts = float(data["max_watts"])
        for name, watts in dict(data.get("supply_limits", {})).items():
            if name in player.power.supply_limits:
                player.power.supply_limits[name] = float(watts)

    def _output_configs(self, display: DisplayConfig) -> list[OutputConfig]:
        configs = list(display.outputs)
        if self._simulator and not any(c.type == "simulator" for c in configs):
            configs.append(OutputConfig(type="simulator"))
        if self._web_enabled and not any(c.type == "webpreview" for c in configs):
            configs.append(OutputConfig(type="webpreview"))
        return configs

    def _build(self, config: Config, first: bool = False) -> None:
        layout = build_layout(config.display)
        plugins = PluginManager(config.plugins, config.assets_dir, self.cache)
        plugins.discover()
        old_plugins = getattr(self, "plugins", None)
        if (
            old_plugins is not None
            and getattr(self, "config", None)
            and self.config.plugins.sources == config.plugins.sources
        ):
            # Der geladene Store-Index bleibt über ein Neuladen hinweg erhalten
            plugins.store.entries = old_plugins.store.entries
            plugins.store.errors = old_plugins.store.errors

        signature = config.display.model_dump_json()
        if signature != self._display_signature:
            outputs = [create_output(c, config.display) for c in self._output_configs(config.display)]
            for output in outputs:
                output.start(layout)
            for output in self.outputs:
                output.stop()
            self.outputs = outputs
            self.preview = next((o for o in outputs if isinstance(o, WebPreviewOutput)), None)
            self._display_signature = signature

        previous = getattr(self, "player", None)
        if not first:
            self.plugins.shutdown()
        if previous is not None:
            previous.close()
        if config.homeassistant is None:
            self.cache.load(config.dev_states)
        player = Player(config, layout, plugins, HAAccess(self.cache), self.outputs)
        if previous is not None:
            player.power_on = previous.power_on
            player.scheduler.manual_playlist = (
                previous.scheduler.manual_playlist if previous.scheduler.manual_playlist in config.playlists else None
            )
        self.config, self.layout, self.plugins, self.player = config, layout, plugins, player
        self._apply_runtime(player)
        self.cache.clear_listeners()
        self.rules = RuleEngine(config.rules, self.cache, HAAccess(self.cache), player)

    def reload(self) -> bool:
        """Lädt die Konfiguration neu. Bei Fehlern bleibt die bisherige aktiv."""
        try:
            config = load_config(self.config_dir)
            old = self.config
            self._build(config)
        except (ConfigError, LayoutError, ValueError, RuntimeError) as exc:
            self.reload_error = str(exc)
            log.error("Neue Konfiguration abgelehnt, die bisherige bleibt aktiv:\n%s", exc)
            return False
        self.reload_error = None
        log.info("Konfiguration neu geladen")
        if old.homeassistant != config.homeassistant or old.rules != config.rules or old.scenes != config.scenes:
            self._restart_task("homeassistant")
        if old.mqtt != config.mqtt or old.playlists.keys() != config.playlists.keys() or old.scenes != config.scenes:
            self._restart_task("mqtt")
        return True

    def save_layout(self, panels: list[dict[str, Any]]) -> None:
        """Prüft ein neues Panel-Layout, schreibt es nach ``display.yaml`` und lädt neu."""
        display = self.config.display.model_copy(
            update={"panels": [PanelConfig.model_validate(p) for p in panels], "layout": None}
        )
        build_layout(display)  # wirft LayoutError bei Widersprüchen
        for supply in display.power.supplies:
            if any(number >= len(panels) for number in supply.panels):
                raise LayoutError(f"Netzteil '{supply.name}' verweist auf ein Panel, das es nicht mehr gibt")
        path = self.config_dir / "display.yaml"
        raw: dict[str, Any] = (yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None) or {}
        target: dict[str, Any] = raw.get("display", raw)
        target.pop("layout", None)
        target["panels"] = [
            {k: v for k, v in PanelConfig.model_validate(p).model_dump().items() if v not in (None, 0) or k != "flip"}
            for p in panels
        ]
        if path.exists():
            shutil.copy2(path, path.with_suffix(".yaml.bak"))
        path.write_text(yaml.safe_dump(raw, sort_keys=False, allow_unicode=True), encoding="utf-8")
        if not self.reload():
            raise LayoutError(self.reload_error or "Neuladen fehlgeschlagen")

    # --- Aufgaben -----------------------------------------------------------------

    def _restart_task(self, name: str) -> None:
        task = self._tasks.pop(name, None)
        if task is not None:
            task.cancel()
        if name == "homeassistant" and self.config.homeassistant is not None:
            from pixelwand.integrations.ha_ws import HomeAssistantClient

            events = [r.trigger.event for r in self.config.rules if r.trigger.event]
            self.ha_client = HomeAssistantClient(
                self.config.homeassistant, self.cache, events, history_entities(self.config.scenes)
            )
            self._tasks[name] = asyncio.create_task(self.ha_client.run(), name=name)
        elif name == "mqtt" and self.config.mqtt is not None:
            from pixelwand.integrations.mqtt import MqttBridge

            self.mqtt_bridge = MqttBridge(self.config, lambda: self.player, self.save_runtime, self)
            self._tasks[name] = asyncio.create_task(self.mqtt_bridge.run(), name=name)

    async def _frame_loop(self) -> None:
        last_watchdog = 0.0
        deadline = time.monotonic()
        while True:
            started = time.monotonic()
            try:
                self.player.tick()
                self.rules.tick()
            except KeyboardInterrupt:
                self._stop.set()
                return
            except Exception:
                log.exception("Fehler im Frame-Loop")
                await asyncio.sleep(1.0)
            if started - last_watchdog >= 1.0:
                last_watchdog = started
                sd_notify("WATCHDOG=1")
            # Fester Takt: Verzögerungen des Schedulers werden im nächsten Frame ausgeglichen
            deadline = max(deadline + 1.0 / self.config.display.fps, time.monotonic() - 0.05)
            await asyncio.sleep(max(0.0005, deadline - time.monotonic()))

    def request_self_update(self) -> None:
        """Stößt das Update von Pixelwand im Hintergrund an (für MQTT). Fehler landen im Log und im Status."""
        from pixelwand.selfupdate import SelfUpdateError

        async def run() -> None:
            try:
                await self.self_update.install()
            except SelfUpdateError as exc:
                self.self_update.error = str(exc)
                log.warning("Update von Pixelwand abgelehnt: %s", exc)

        self._tasks["self-update-request"] = asyncio.create_task(run(), name="self-update-request")

    async def _update_loop(self) -> None:
        await self.plugins.store.refresh()  # Store auch bei auto_update: off einmal füllen
        self.updates.compute()
        await self.updates.loop()

    async def _watch_config(self) -> None:
        async for changes in awatch(self.config_dir, debounce=600):
            if any(str(path).endswith(".yaml") for _, path in changes):
                self.reload()

    async def _web(self) -> None:
        import uvicorn

        from pixelwand.web.server import create_app

        web = self.config.web
        if web.host not in ("127.0.0.1", "localhost", "::1") and not web.auth_token:
            log.warning("Web-UI ist ohne auth_token aus dem Netz erreichbar (%s:%d)", web.host, web.port)
        server = self._web_server = uvicorn.Server(
            uvicorn.Config(
                create_app(self),
                host=web.host,
                port=web.port,
                log_level="warning",
                ssl_certfile=str(web.ssl_certfile) if web.ssl_certfile else None,
                ssl_keyfile=str(web.ssl_keyfile) if web.ssl_keyfile else None,
            )
        )
        scheme = "https" if web.ssl_certfile else "http"
        log.info("Web-UI: %s://%s:%d", scheme, web.host, web.port)
        await server.serve()

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        for signum in (signal.SIGINT, signal.SIGTERM):
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(signum, self._stop.set)
        self._tasks["frames"] = asyncio.create_task(self._frame_loop(), name="frames")
        self._tasks["config"] = asyncio.create_task(self._watch_config(), name="config")
        self._tasks["updates"] = asyncio.create_task(self._update_loop(), name="updates")
        self._tasks["self-update"] = asyncio.create_task(self.self_update.loop(), name="self-update")
        restart = asyncio.create_task(self.self_update.restart_requested.wait(), name="restart")
        self._tasks["restart"] = restart
        self._restart_task("homeassistant")
        self._restart_task("mqtt")
        web_task = None
        if self._web_enabled and self.config.web.enabled:
            web_task = asyncio.create_task(self._web(), name="web")
            self._tasks["web"] = web_task
        sd_notify("READY=1")
        log.info(
            "Pixelwand läuft: Leinwand %d×%d, %d Panels",
            self.layout.width,
            self.layout.height,
            len(self.layout.panels),
        )
        stop = asyncio.create_task(self._stop.wait())
        watched = {stop, restart, self._tasks["frames"], *([web_task] if web_task else [])}
        done, _ = await asyncio.wait(watched, return_when=asyncio.FIRST_COMPLETED)
        self.restart_requested = restart in done
        for task in done:
            if task is not stop and task is not restart and not task.cancelled() and task.exception():
                log.error("Aufgabe %s beendet: %s", task.get_name(), task.exception())
        await self.shutdown()

    async def shutdown(self) -> None:
        sd_notify("STOPPING=1")
        # Den Webserver geordnet beenden statt abbrechen, sonst protokolliert er einen Abbruchfehler
        web = self._tasks.pop("web", None)
        if web is not None and self._web_server is not None and not web.done():
            self._web_server.should_exit = True
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError, Exception):
                await asyncio.wait_for(asyncio.shield(web), timeout=5)
        tasks = [*self._tasks.values(), *([web] if web is not None else [])]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.player.close()
        self.plugins.shutdown()
        for output in self.outputs:
            with contextlib.suppress(Exception):
                output.stop()
        log.info("Pixelwand beendet")
