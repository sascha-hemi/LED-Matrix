"""Zustandsspeicher für Home-Assistant-Entities mit lokaler Verlaufsaufzeichnung."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from typing import Any


@dataclass
class EntityState:
    state: str
    attributes: dict[str, Any] = field(default_factory=dict)
    last_changed: float = field(default_factory=time.time)


StateListener = Callable[[str, EntityState | None, EntityState], None]
EventListener = Callable[[str, dict[str, Any]], None]


class StateCache:
    """Hält die bekannten Zustände, meldet Änderungen und zeichnet numerische Verläufe auf."""

    HISTORY_SAMPLES = 2000
    HISTORY_MIN_INTERVAL = 30.0

    def __init__(self) -> None:
        self.states: dict[str, EntityState] = {}
        self._history: dict[str, deque[tuple[float, float]]] = {}
        self._state_listeners: list[StateListener] = []
        self._event_listeners: list[EventListener] = []
        self.version = 0

    def on_state(self, listener: StateListener) -> None:
        self._state_listeners.append(listener)

    def on_event(self, listener: EventListener) -> None:
        self._event_listeners.append(listener)

    def clear_listeners(self) -> None:
        self._state_listeners.clear()
        self._event_listeners.clear()

    def set(self, entity_id: str, state: Any, attributes: dict[str, Any] | None = None) -> None:
        old = self.states.get(entity_id)
        new = EntityState(state=str(state), attributes=dict(attributes or {}))
        if old is not None and old.state == new.state:
            new.last_changed = old.last_changed
        self.states[entity_id] = new
        self.version += 1
        self._record(entity_id, new)
        for listener in list(self._state_listeners):
            listener(entity_id, old, new)

    def load(self, values: dict[str, Any]) -> None:
        """Übernimmt ein Mapping ``entity: wert`` oder ``entity: {state, attributes}``."""
        for entity_id, value in values.items():
            if isinstance(value, dict):
                self.set(entity_id, value.get("state", ""), value.get("attributes"))
            else:
                self.set(entity_id, value)

    def fire_event(self, event_type: str, data: dict[str, Any]) -> None:
        for listener in list(self._event_listeners):
            listener(event_type, data)

    def get(self, entity_id: str) -> EntityState | None:
        return self.states.get(entity_id)

    def _record(self, entity_id: str, state: EntityState) -> None:
        try:
            value = float(state.state)
        except ValueError:
            return
        samples = self._history.setdefault(entity_id, deque(maxlen=self.HISTORY_SAMPLES))
        now = time.time()
        if samples and now - samples[-1][0] < self.HISTORY_MIN_INTERVAL:
            samples[-1] = (samples[-1][0], value)
        else:
            samples.append((now, value))

    def backfill(self, entity_id: str, samples: list[tuple[float, float]]) -> None:
        """Ergänzt ältere Messwerte (z. B. aus der HA-History)."""
        existing = self._history.get(entity_id, deque())
        merged = sorted({*samples, *existing})
        self._history[entity_id] = deque(merged[-self.HISTORY_SAMPLES :], maxlen=self.HISTORY_SAMPLES)

    def history(self, entity_id: str, hours: float = 12.0) -> list[tuple[float, float]]:
        cutoff = time.time() - hours * 3600.0
        return [s for s in self._history.get(entity_id, ()) if s[0] >= cutoff]

    def snapshot(self, patterns: list[str] | None = None) -> dict[str, dict[str, Any]]:
        """Zustände als einfache Dicts, optional gefiltert nach Glob-Mustern."""
        return {
            entity_id: {"state": s.state, "attributes": s.attributes}
            for entity_id, s in self.states.items()
            if patterns is None or any(fnmatchcase(entity_id, p) for p in patterns)
        }
