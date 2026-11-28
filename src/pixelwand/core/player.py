"""Player: rendert die vom Scheduler gewählte Szene, blendet über und gibt Frames aus."""

from __future__ import annotations

import json
import logging
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from pixelwand.config.models import Config, TransitionConfig
from pixelwand.engine.scheduler import Scheduler, Selection
from pixelwand.engine.templates import HAAccess
from pixelwand.layout import Layout, render_identify
from pixelwand.outputs import Output
from pixelwand.plugins import ComponentError, PluginManager
from pixelwand_sdk import Canvas, Scene, Transition

from .power import PowerLimiter

log = logging.getLogger(__name__)

FALLBACK_SCENE = {"type": "core.clock"}
NOTIFY_DEFAULT_PRIORITY = 5
SLOW_FRAME_LOG_INTERVAL = 30.0


@dataclass
class _Active:
    key: str
    scene: Scene
    shown_at: float
    adhoc: bool


class Player:
    """Implementiert auch das ``Controller``-Protokoll für Regeln, MQTT und Web-UI."""

    def __init__(
        self,
        config: Config,
        layout: Layout,
        plugins: PluginManager,
        ha: HAAccess,
        outputs: list[Output],
    ) -> None:
        self.config = config
        self.layout = layout
        self._plugins = plugins
        self._outputs = outputs
        self.scheduler = Scheduler(config, ha.truthy)
        self.power = PowerLimiter(config.display.power, layout)
        self.brightness = config.display.hardware.brightness  # Prozent
        self.power_on = True
        self.identify = False
        size = (layout.width, layout.height)
        self._size = size
        self._buffers = [Canvas.new(*size) for _ in range(3)]
        self._scenes: dict[str, Scene] = {}
        self._transitions: dict[str, Transition] = {}
        self._current: _Active | None = None
        self._previous: _Active | None = None
        self._transition: tuple[Transition, float, float] | None = None
        self._selection: Selection | None = None
        self._last_frame = time.monotonic()
        self._frame_times: deque[float] = deque(maxlen=120)
        self._render_ms = 0.0
        self._last_slow_log = 0.0
        self._notify_counter = 0
        self._identify_frame: np.ndarray | None = None
        self.last_error: str | None = None

    # --- Controller ---------------------------------------------------------------

    def show(self, scene: str, duration: float | None = None, priority: int = 5) -> None:
        """Zeigt eine Szene: mit Dauer als Unterbrechung, ohne Dauer dauerhaft angeheftet."""
        if scene not in self.config.scenes:
            raise KeyError(f"Unbekannte Szene: {scene}")
        if duration is None:
            self.scheduler.pinned = scene
        else:
            self.scheduler.interrupt(scene, duration, priority)

    def unpin(self) -> None:
        self.scheduler.pinned = None

    def notify(self, payload: dict[str, Any]) -> None:
        """Blendet eine Benachrichtigung ein (Felder: text, icon, color, duration, priority, repeat, scene)."""
        priority = int(payload.get("priority", NOTIFY_DEFAULT_PRIORITY))
        duration = payload.get("duration")
        duration = float(duration) if duration is not None else None
        scene = payload.get("scene")
        if scene:
            if scene not in self.config.scenes:
                raise KeyError(f"Unbekannte Szene: {scene}")
            self.scheduler.interrupt(scene, duration or 15.0, priority)
            return
        text = str(payload.get("text", "")).strip()
        if not text:
            raise ValueError("Benachrichtigung ohne 'text'")
        definition: dict[str, Any] = {"type": "core.notification", "text": text[:500]}
        for name in ("icon", "color", "repeat", "background", "size"):
            if payload.get(name) is not None:
                definition[name] = payload[name]
        self._notify_counter += 1
        self.scheduler.interrupt(f"__notify_{self._notify_counter}", duration, priority, definition)

    def set_brightness(self, percent: int) -> None:
        self.brightness = max(1, min(100, int(percent)))

    def set_power(self, on: bool) -> None:
        self.power_on = bool(on)

    def set_playlist(self, name: str | None) -> None:
        if name is not None and name not in self.config.playlists:
            raise KeyError(f"Unbekannte Playlist: {name}")
        self.scheduler.manual_playlist = name
        self.scheduler.pinned = None

    def next(self) -> None:
        self.scheduler.next()

    # --- Szenenverwaltung ---------------------------------------------------------

    def _scene_for(self, selection: Selection) -> Scene:
        if selection.definition is None and selection.key in self._scenes:
            return self._scenes[selection.key]
        if selection.definition is not None:
            definition = dict(selection.definition)
        elif selection.key == "__fallback":
            definition = dict(FALLBACK_SCENE)
        else:
            definition = dict(self.config.scenes[selection.key])
        type_name = definition.pop("type")
        scene: Scene = self._plugins.create("scene", type_name, definition, self._size)
        if selection.definition is None:
            self._scenes[selection.key] = scene
        return scene

    def update_scene(self, key: str, definition: dict[str, Any]) -> None:
        """Ersetzt die Definition einer Szene im laufenden Betrieb. Wirft ``ComponentError`` bei Fehlern."""
        options = dict(definition)
        type_name = options.pop("type", None)
        if not isinstance(type_name, str):
            raise ComponentError("Szene hat keinen 'type'")
        scene: Scene = self._plugins.create("scene", type_name, options, self._size)
        self.config.scenes[key] = dict(definition)
        self._scenes[key] = scene
        self.scheduler.clear_failed(key)
        if self._current is not None and self._current.key == key and not self._current.adhoc:
            self._hide(self._current)
            self._current = _Active(key, scene, time.monotonic(), adhoc=False)
            scene.on_show()

    def _transition_for(self, config: TransitionConfig) -> Transition:
        key = config.type + json.dumps(config.options, sort_keys=True)
        if key not in self._transitions:
            try:
                self._transitions[key] = self._plugins.create("transition", config.type, config.options, self._size)
            except ComponentError as exc:
                log.warning("Übergang %s nicht verfügbar (%s), nutze Überblenden", config.type, exc)
                self._transitions[key] = self._plugins.create("transition", "core.fade", {}, self._size)
        return self._transitions[key]

    def _switch(self, selection: Selection, now: float) -> None:
        try:
            scene = self._scene_for(selection)
        except (ComponentError, KeyError) as exc:
            self.last_error = f"{selection.key}: {exc}"
            log.error("Szene %s nicht verfügbar: %s", selection.key, exc)
            self.scheduler.mark_failed(selection.key)
            return
        if self._previous is not None:
            self._hide(self._previous)
        self._previous = self._current
        self._current = _Active(selection.key, scene, now, adhoc=selection.definition is not None)
        self._selection = selection
        try:
            scene.on_show()
        except Exception:
            log.exception("on_show von %s fehlgeschlagen", selection.key)
        duration = selection.transition.duration
        if self._previous is not None and duration > 0:
            self._transition = (self._transition_for(selection.transition), now, duration)
        else:
            self._transition = None
            if self._previous is not None:
                self._hide(self._previous)
                self._previous = None

    def _hide(self, active: _Active) -> None:
        try:
            active.scene.on_hide()
        except Exception:
            log.exception("on_hide von %s fehlgeschlagen", active.key)
        if active.adhoc:
            close = getattr(active.scene, "close", None)
            if callable(close):
                close()

    def _render(self, active: _Active, canvas: Canvas, now: float, dt: float) -> bool:
        try:
            active.scene.render(canvas, now - active.shown_at, dt)
            return True
        except Exception as exc:
            self.last_error = f"{active.key}: {type(exc).__name__}: {exc}"
            log.exception("Szene %s ist beim Zeichnen fehlgeschlagen", active.key)
            self._scenes.pop(active.key, None)
            self.scheduler.mark_failed(active.key)
            canvas.clear()
            return False

    # --- Frame --------------------------------------------------------------------

    def tick(self) -> None:
        """Rendert und zeigt genau einen Frame."""
        now = time.monotonic()
        dt = min(0.25, now - self._last_frame)
        self._last_frame = now
        self._frame_times.append(now)

        if not self.power_on:
            self._buffers[0].clear()
            self._present(self._buffers[0].pixels, 0.0, dt)
            return
        if self.identify:
            if self._identify_frame is None:
                self._identify_frame = render_identify(self.layout)
            self._present(self._identify_frame, self.brightness / 100.0, dt)
            return

        done = False
        if self._current is not None and self._transition is None:
            try:
                done = bool(self._current.scene.done())
            except Exception:
                done = True
        selection = self.scheduler.tick(current_done=done)
        if self._current is None or selection.key != self._current.key:
            self._switch(selection, now)
        elif self._selection is not None:
            self._selection = selection
        if self._current is None:
            self._buffers[0].clear()
            self._present(self._buffers[0].pixels, self.brightness / 100.0, dt)
            return

        started = time.perf_counter()
        target, old_buffer, new_buffer = self._buffers
        if self._transition is not None and self._previous is not None:
            transition, begun, duration = self._transition
            progress = min(1.0, (now - begun) / duration)
            self._render(self._previous, old_buffer, now, dt)
            self._render(self._current, new_buffer, now, dt)
            eased = progress * progress * (3.0 - 2.0 * progress)
            try:
                transition.blend(old_buffer.pixels, new_buffer.pixels, eased, target.pixels)
            except Exception:
                log.exception("Übergang fehlgeschlagen")
                target.pixels[:] = new_buffer.pixels
                progress = 1.0
            if progress >= 1.0:
                self._hide(self._previous)
                self._previous = None
                self._transition = None
        else:
            self._render(self._current, target, now, dt)
        self._render_ms = (time.perf_counter() - started) * 1000.0
        budget_ms = 1000.0 / self.config.display.fps
        if self._render_ms > budget_ms * 2 and now - self._last_slow_log > SLOW_FRAME_LOG_INTERVAL:
            self._last_slow_log = now
            log.warning(
                "Szene %s braucht %.1f ms pro Frame (Budget %.1f ms)",
                self._current.key,
                self._render_ms,
                budget_ms,
            )

        percent = selection.brightness if selection.brightness is not None else self.brightness
        self._present(target.pixels, percent / 100.0, dt)

    def _present(self, frame: np.ndarray, brightness: float, dt: float) -> None:
        effective = self.power.apply(frame, brightness, dt) if brightness > 0 else 0.0
        for output in self._outputs:
            output.present(frame, effective)

    def render_once(self, scene_key: str, t: float = 0.0) -> np.ndarray:
        """Rendert eine Szene außerhalb der Wiedergabe (Vorschaubilder, Tests)."""
        selection = Selection(scene_key, "pinned", TransitionConfig(duration=0))
        scene = self._scene_for(selection)
        canvas = Canvas.new(*self._size)
        scene.on_show()
        steps = max(1, int(t * 30))
        for step in range(steps + 1):
            scene.render(canvas, t * step / steps, 1 / 30 if step else 0.0)
        return canvas.pixels

    # --- Auskunft -----------------------------------------------------------------

    @property
    def fps(self) -> float:
        if len(self._frame_times) < 2:
            return 0.0
        span = self._frame_times[-1] - self._frame_times[0]
        return (len(self._frame_times) - 1) / span if span > 0 else 0.0

    def status(self) -> dict[str, Any]:
        report = self.power.report
        selection = self._selection
        return {
            "scene": self._current.key if self._current else None,
            "source": selection.source if selection else None,
            "playlist": self.scheduler.active_playlist(),
            "manual_playlist": self.scheduler.manual_playlist,
            "pinned": self.scheduler.pinned,
            "power": self.power_on,
            "identify": self.identify,
            "brightness": self.brightness,
            "effective_brightness": round(report.effective_brightness * 100, 1),
            "fps": round(self.fps, 1),
            "render_ms": round(self._render_ms, 2),
            "canvas": [self.layout.width, self.layout.height],
            "power_watts": round(report.total_watts, 1),
            "power_supplies": {k: round(v, 1) for k, v in report.supplies.items()},
            "power_limit_enabled": self.power.enabled,
            "power_limit_watts": self.power.max_watts,
            "power_supply_limits": dict(self.power.supply_limits),
            "power_limited": report.limited,
            "last_error": self.last_error,
        }

    def close(self) -> None:
        for active in (self._current, self._previous):
            if active is not None:
                self._hide(active)
        self._current = self._previous = None
