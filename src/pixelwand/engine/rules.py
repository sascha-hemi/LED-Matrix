"""Regeln: reagieren auf Zustände, Events und Uhrzeiten und lösen Aktionen aus."""

from __future__ import annotations

import ast
import json
import logging
from datetime import datetime
from typing import Any, Protocol

from pixelwand.config.models import Action, Rule

from .state import EntityState, StateCache
from .templates import HAAccess

log = logging.getLogger(__name__)


class Controller(Protocol):
    """Was Regeln, MQTT und Web-UI steuern dürfen."""

    def show(self, scene: str, duration: float | None = None, priority: int = 5) -> None: ...

    def notify(self, payload: dict[str, Any]) -> None: ...

    def set_brightness(self, percent: int) -> None: ...

    def set_power(self, on: bool) -> None: ...

    def set_playlist(self, name: str | None) -> None: ...

    def next(self) -> None: ...


def parse_payload(value: Any) -> dict[str, Any]:
    """Macht aus Text, JSON oder einem Mapping eine Benachrichtigung."""
    if isinstance(value, dict):
        return dict(value)
    text = str(value).strip()
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            try:
                parsed = ast.literal_eval(text)
            except (ValueError, SyntaxError):
                parsed = None
        if isinstance(parsed, dict):
            return parsed
    return {"text": text}


class RuleEngine:
    def __init__(self, rules: list[Rule], cache: StateCache, ha: HAAccess, controller: Controller) -> None:
        self._rules = rules
        self._ha = ha
        self._controller = controller
        self._last_minute: tuple[int, int] | None = None
        self.enabled = True
        cache.on_state(self._on_state)
        cache.on_event(self._on_event)

    def _on_state(self, entity_id: str, old: EntityState | None, new: EntityState) -> None:
        if not self.enabled or old is None or old.state == new.state:
            return  # Erstbefüllung und reine Attributänderungen lösen nichts aus
        for rule in self._rules:
            trigger = rule.trigger
            if trigger.state != entity_id:
                continue
            if trigger.to is not None and new.state != trigger.to:
                continue
            if trigger.from_ is not None and old.state != trigger.from_:
                continue
            context = {"entity_id": entity_id, "from_state": old.state, "to_state": new.state}
            self._run(rule, context)

    def _on_event(self, event_type: str, data: dict[str, Any]) -> None:
        if not self.enabled:
            return
        for rule in self._rules:
            if rule.trigger.event == event_type:
                self._run(rule, {"event": {"event_type": event_type, "data": data}})

    def tick(self, now: datetime | None = None) -> None:
        """Prüft Zeit-Trigger; einmal pro Frame aufrufen."""
        moment = now or datetime.now()
        minute = (moment.hour, moment.minute)
        if minute == self._last_minute:
            return
        first = self._last_minute is None
        self._last_minute = minute
        if first or not self.enabled:
            return
        stamp = f"{moment.hour:02d}:{moment.minute:02d}"
        for rule in self._rules:
            if rule.trigger.time is not None and _normalize(rule.trigger.time) == stamp:
                self._run(rule, {"time": stamp})

    def _run(self, rule: Rule, trigger: dict[str, Any]) -> None:
        try:
            if not self._ha.truthy(rule.condition, trigger=trigger):
                return
            self._execute(rule.action, trigger)
        except Exception:
            log.exception("Regel %s ist fehlgeschlagen", rule.name or rule.trigger)

    def _execute(self, action: Action, trigger: dict[str, Any]) -> None:
        if action.notify is not None:
            if isinstance(action.notify, dict):
                payload = {
                    k: self._ha.render_with(v, trigger=trigger) if isinstance(v, str) else v
                    for k, v in action.notify.items()
                }
            else:
                payload = parse_payload(self._ha.render_with(action.notify, trigger=trigger))
            payload.setdefault("priority", action.priority)
            if action.duration is not None:
                payload.setdefault("duration", action.duration)
            self._controller.notify(payload)
        if action.show is not None:
            self._controller.show(action.show, action.duration, action.priority)
        if action.brightness is not None:
            self._controller.set_brightness(action.brightness)
        if action.power is not None:
            self._controller.set_power(action.power)
        if action.playlist is not None:
            self._controller.set_playlist(None if action.playlist == "auto" else action.playlist)
        if action.next:
            self._controller.next()


def _normalize(value: str) -> str:
    hours, _, minutes = value.partition(":")
    return f"{int(hours):02d}:{int(minutes or 0):02d}"
