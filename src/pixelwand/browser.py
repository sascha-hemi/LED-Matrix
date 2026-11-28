"""Simulator für den Browser: der echte Player ohne Hardware, Netzwerk und Prozesse.

Die Projektseite lädt dieses Modul über Pyodide in einem Web Worker. Es läuft genauso unter normalem Python,
deshalb decken die Tests es ohne Browser ab. Alle Aufrufe von außen gehen über :meth:`BrowserSimulator.call`
mit JSON, damit die JavaScript-Seite keine Python-Objekte anfassen muss.
"""

from __future__ import annotations

import json
import math
import random
import time
from pathlib import Path
from typing import Any

import numpy as np
import yaml

import pixelwand
from pixelwand.config import Config, load_config
from pixelwand.config.models import DisplayConfig
from pixelwand.core.player import Player
from pixelwand.engine.rules import RuleEngine
from pixelwand.engine.state import StateCache
from pixelwand.engine.templates import HAAccess
from pixelwand.layout import Layout, build_layout
from pixelwand.outputs.base import Output
from pixelwand.plugins import ComponentError, PluginManager
from pixelwand_sdk.icons import ICONS

MAX_COLUMNS = 6
MAX_ROWS = 4
WATTS_PER_PANEL = 30.0  # Vorgabe für das Limit im Simulator; ein Panel braucht bei Vollweiß etwa 40 W
MAX_SCENE_SOURCE = 20_000

# Anzeigenamen der Szenen aus der mitgelieferten Beispielkonfiguration
SCENE_TITLES = {
    "home": "Dashboard",
    "clock": "Uhr",
    "clock_minimal": "Nachtuhr",
    "plasma": "Plasma",
    "fire": "Feuer",
    "rain": "Matrix-Regen",
    "stars": "Sternenfeld",
    "life": "Game of Life",
    "blobs": "Metaballs",
    "doorbell": "Türklingel",
    "ticker": "Lauftext",
}
EXTRA_SCENES: dict[str, dict[str, Any]] = {
    "ticker": {
        "type": "core.text",
        "text": "Außen {{ states('sensor.aussen_temperatur') }} °C – Solar {{ states('sensor.pv_power') }} W",
        "scroll": "always",
        "color": "#ffd28a",
    },
}


class SimulatorError(Exception):
    """Aufruf aus der Oberfläche ist ungültig. Die Meldung wird dem Besucher angezeigt."""


class _Capture(Output):
    name = "browser"

    def __init__(self) -> None:
        self.frame: np.ndarray | None = None
        self.brightness = 0.0

    def present(self, frame: np.ndarray, brightness: float) -> None:
        self.frame = frame
        self.brightness = brightness


def demo_history(cache: StateCache, entity_id: str = "sensor.pv_power") -> None:
    """Füllt den Verlauf einer Entity mit einem künstlichen Tagesgang, damit Verlaufskurven etwas zeigen."""
    now = time.time()
    generator = random.Random(7)
    samples = [
        (now - 12 * 3600 + i * 600, max(0.0, 2600 * math.sin(i / 72 * math.pi)) + generator.random() * 180)
        for i in range(72)
    ]
    cache.backfill(entity_id, samples)


class BrowserSimulator:
    def __init__(
        self,
        config_dir: Path,
        plugin_dirs: list[Path] | None = None,
        data_dir: Path | None = None,
        columns: int = 3,
        rows: int = 2,
    ) -> None:
        self.cache = StateCache()
        self.config: Config = load_config(Path(config_dir))
        self.config.homeassistant = None
        self.config.mqtt = None
        self.config.plugins.sources = []
        self.config.plugins.isolate = False  # im Browser gibt es keine Prozesse
        self.config.plugins.dirs = [Path(p) for p in plugin_dirs or []]
        if data_dir is not None:
            self.config.plugins.data_dir = Path(data_dir)
        self.cache.load(self.config.dev_states)
        demo_history(self.cache)
        self.plugins = PluginManager(self.config.plugins, self.config.assets_dir, self.cache)
        self.plugins.discover()
        self._ha = HAAccess(self.cache)
        self._titles = dict(SCENE_TITLES)
        self._min_canvas: dict[str, tuple[int, int]] = {}
        self._add_scenes()
        self._capture = _Capture()
        self._brightness = self.config.display.hardware.brightness
        self.columns = 0
        self.rows = 0
        self.layout: Layout
        self.player: Player
        self.rules: RuleEngine
        self._build(columns, rows)
        if self.config.playlists:
            self.player.set_playlist(next(iter(self.config.playlists)))

    # --- Aufbau -------------------------------------------------------------------

    def _add_scenes(self) -> None:
        """Ergänzt Beispielszenen und je eine Szene für jede Szenen-Komponente der Store-Plugins."""
        for key, definition in EXTRA_SCENES.items():
            self.config.scenes.setdefault(key, dict(definition))
        for plugin in self.plugins.plugins.values():
            if plugin.bundled or not plugin.enabled:
                continue
            for component in plugin.manifest.components:
                if component.type != "scene" or component.id is None:
                    continue
                key = component.id if component.id not in self.config.scenes else f"{plugin.manifest.id}/{component.id}"
                self.config.scenes[key] = {"type": plugin.manifest.component_name(component, False)}
                self._titles[key] = plugin.manifest.plugin.name
                self._min_canvas[key] = plugin.manifest.plugin.min_canvas

    def _build(self, columns: int, rows: int) -> None:
        if not (1 <= columns <= MAX_COLUMNS and 1 <= rows <= MAX_ROWS):
            raise SimulatorError(
                f"Möglich sind 1 bis {MAX_COLUMNS} Panels nebeneinander und 1 bis {MAX_ROWS} übereinander"
            )
        count = columns * rows
        data = self.config.display.model_dump(mode="json")
        data["panels"] = []
        data["layout"] = {"preset": "grid", "columns": columns, "rows": rows, "outputs": min(3, rows)}
        data["power"]["supplies"] = []
        data["power"]["max_watts"] = WATTS_PER_PANEL * count
        data["outputs"] = [{"type": "null"}]
        display = DisplayConfig.model_validate(data)
        layout = build_layout(display)
        previous = getattr(self, "player", None)
        if previous is not None:
            previous.close()
        self.config.display = display
        self.cache.clear_listeners()
        player = Player(self.config, layout, self.plugins, self._ha, [self._capture])
        player.set_brightness(self._brightness)
        if previous is not None:
            player.scheduler.manual_playlist = previous.scheduler.manual_playlist
            player.scheduler.pinned = previous.scheduler.pinned
            player.power.enabled = previous.power.enabled
        self.player, self.layout = player, layout
        self.rules = RuleEngine(self.config.rules, self.cache, self._ha, player)
        self.columns, self.rows = columns, rows

    # --- Frames -------------------------------------------------------------------

    @property
    def width(self) -> int:
        return self.layout.width

    @property
    def height(self) -> int:
        return self.layout.height

    @property
    def brightness(self) -> float:
        """Helligkeit 0..1 des letzten Frames, nach der Strombegrenzung."""
        return float(self._capture.brightness)

    def tick(self) -> bytes:
        """Rendert einen Frame und liefert ihn als RGB-Bytes (Zeile für Zeile, 3 Byte je Pixel)."""
        self.rules.tick()
        self.player.tick()
        frame = self._capture.frame
        if frame is None:
            return bytes(self.width * self.height * 3)
        return frame.tobytes()

    # --- Aufrufe aus der Oberfläche ---------------------------------------------------

    def call(self, method: str, arguments: str = "{}") -> str:
        """Führt einen Aufruf aus. Antwort: ``{"ok": true, "value": …}`` oder ``{"ok": false, "error": …}``."""
        handler = getattr(self, f"do_{method}", None)
        try:
            if handler is None:
                raise SimulatorError(f"Unbekannter Aufruf: {method}")
            value = handler(**dict(json.loads(arguments or "{}")))
        except (SimulatorError, ComponentError, KeyError, ValueError, TypeError) as exc:
            message = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
            return json.dumps({"ok": False, "error": str(message)})
        return json.dumps({"ok": True, "value": value})

    def do_info(self) -> dict[str, Any]:
        """Alles, was die Oberfläche für ihre Bedienelemente braucht."""
        size = (self.width, self.height)
        scenes = []
        for key, definition in self.config.scenes.items():
            needed = self._min_canvas.get(key, (1, 1))
            scenes.append(
                {
                    "key": key,
                    "type": definition.get("type"),
                    "title": self._titles.get(key, key),
                    "plugin": key in self._min_canvas,
                    "fits": size[0] >= needed[0] and size[1] >= needed[1],
                    "min_canvas": list(needed),
                }
            )
        return {
            "version": pixelwand.__version__,
            "canvas": list(size),
            "columns": self.columns,
            "rows": self.rows,
            "panels": len(self.layout.panels),
            "limits": {"columns": MAX_COLUMNS, "rows": MAX_ROWS},
            "scenes": scenes,
            "playlists": list(self.config.playlists),
            "icons": sorted(ICONS),
            "states": self.cache.snapshot(),
            "status": self.do_status(),
        }

    def do_status(self) -> dict[str, Any]:
        return self.player.status()

    def do_show(self, scene: str) -> None:
        """Heftet eine Szene an, bis wieder eine Playlist gewählt wird."""
        self.player.scheduler.clear_failed(scene)
        self.player.show(scene)

    def do_playlist(self, name: str | None = None) -> None:
        """Wählt eine Playlist. Ohne Namen gilt der Zeitplan aus der Konfiguration."""
        self.player.set_playlist(name or None)

    def do_next(self) -> None:
        self.player.next()

    def do_notify(self, text: str, icon: str | None = None, color: str | None = None) -> None:
        payload: dict[str, Any] = {"text": text}
        if icon:
            payload["icon"] = icon
        if color:
            payload["color"] = color
        self.player.notify(payload)

    def do_set_state(self, entity: str, state: Any, attributes: dict[str, Any] | None = None) -> None:
        """Setzt einen Home-Assistant-Wert. Regeln aus der Konfiguration reagieren darauf wie im Betrieb."""
        current = self.cache.get(entity)
        merged = dict(current.attributes) if current is not None else {}
        merged.update(attributes or {})
        self.cache.set(entity, state, merged)

    def do_set_brightness(self, percent: int) -> None:
        self.player.set_brightness(int(percent))
        self._brightness = self.player.brightness

    def do_set_power_limit(self, enabled: bool, watts: float | None = None) -> None:
        self.player.power.enabled = bool(enabled)
        if watts is not None:
            self.player.power.max_watts = max(1.0, float(watts))

    def do_set_identify(self, on: bool) -> None:
        """Testbild, das Nummer, Ausgang und Kettenposition jedes Panels zeigt."""
        self.player.identify = bool(on)

    def do_set_layout(self, columns: int, rows: int) -> dict[str, Any]:
        self._build(int(columns), int(rows))
        return self.do_info()

    def do_scene_source(self, scene: str) -> str:
        """Definition einer Szene als YAML, so wie sie in ``scenes.yaml`` stünde."""
        if scene not in self.config.scenes:
            raise SimulatorError(f"Unbekannte Szene: {scene}")
        text: str = yaml.safe_dump(
            self.config.scenes[scene], allow_unicode=True, sort_keys=False, default_flow_style=None, width=78
        )
        return text

    def do_update_scene(self, scene: str, source: str) -> None:
        """Übernimmt eine geänderte Szenendefinition. Fehler kommen als Meldung zurück."""
        if scene not in self.config.scenes:
            raise SimulatorError(f"Unbekannte Szene: {scene}")
        if len(source) > MAX_SCENE_SOURCE:
            raise SimulatorError("Die Definition ist zu lang")
        try:
            definition = yaml.safe_load(source)
        except yaml.YAMLError as exc:
            raise SimulatorError(f"YAML-Fehler: {exc}") from exc
        if not isinstance(definition, dict):
            raise SimulatorError("Die Definition muss ein Mapping mit 'type' sein")
        self.player.update_scene(scene, definition)
