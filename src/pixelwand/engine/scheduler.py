"""Scheduler: entscheidet, welche Szene gerade gezeigt wird.

Drei Ebenen nach Priorität: Unterbrechungen (Benachrichtigungen, Event-Szenen),
eine fest angeheftete Szene, sonst die Rotation der aktiven Playlist.
"""

from __future__ import annotations

import random
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pixelwand.config.models import Config, Playlist, TransitionConfig

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FAILED_RETRY_SECONDS = 60.0
MAX_INTERRUPT_SECONDS = 120.0


@dataclass
class Selection:
    """Was jetzt gezeigt werden soll. ``definition`` ist gesetzt, wenn die Szene nicht in der Konfiguration steht."""

    key: str
    source: str  # "interrupt" | "pinned" | "playlist" | "fallback"
    transition: TransitionConfig
    definition: dict[str, Any] | None = None
    brightness: int | None = None
    playlist: str | None = None


@dataclass
class Interrupt:
    key: str
    priority: int
    duration: float | None
    definition: dict[str, Any] | None = None
    started: float | None = None
    sequence: int = 0
    remaining: float | None = field(default=None)


class Scheduler:
    def __init__(
        self,
        config: Config,
        condition: Callable[[str | None], bool],
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = datetime.now,
    ) -> None:
        self._config = config
        self._condition = condition
        self._clock = clock
        self._wall = wall_clock
        self._queue: list[Interrupt] = []
        self._active: Interrupt | None = None
        self._sequence = 0
        self.pinned: str | None = None
        self.manual_playlist: str | None = None
        self._playlist_name: str | None = None
        self._position = -1
        self._item_started = 0.0
        self._order: list[int] = []
        self._force_next = False
        self._failed: dict[str, float] = {}
        self._default_transition = TransitionConfig()

    # --- Steuerung ----------------------------------------------------------------

    def interrupt(
        self, key: str, duration: float | None, priority: int = 5, definition: dict[str, Any] | None = None
    ) -> None:
        """Reiht eine Unterbrechung ein. Höhere Priorität verdrängt die laufende, gleiche wartet."""
        self._sequence += 1
        entry = Interrupt(key=key, priority=priority, duration=duration, definition=definition, sequence=self._sequence)
        if self._active is not None and priority > self._active.priority:
            paused = self._active
            if paused.duration is not None and paused.started is not None:
                paused.remaining = max(1.0, paused.duration - (self._clock() - paused.started))
            paused.started = None
            self._queue.append(paused)
            self._active = None
        self._queue.append(entry)

    def clear_interrupts(self) -> None:
        self._queue.clear()
        self._active = None

    def next(self) -> None:
        """Springt weiter: beendet die laufende Unterbrechung oder den aktuellen Playlist-Eintrag."""
        if self._active is not None:
            self._active = None
        elif self.pinned is not None:
            self.pinned = None
        else:
            self._force_next = True

    def mark_failed(self, key: str) -> None:
        """Szene ließ sich nicht anzeigen: vorerst überspringen."""
        self._failed[key] = self._clock() + FAILED_RETRY_SECONDS
        if self._active is not None and self._active.key == key:
            self._active = None
        if self.pinned == key:
            self.pinned = None
        self._force_next = True

    def clear_failed(self, key: str) -> None:
        """Szene wurde repariert: wieder zulassen."""
        self._failed.pop(key, None)

    def _is_failed(self, key: str) -> bool:
        until = self._failed.get(key)
        if until is None:
            return False
        if self._clock() >= until:
            del self._failed[key]
            return False
        return True

    # --- Auswahl ------------------------------------------------------------------

    def active_playlist(self) -> str | None:
        """Name der gültigen Playlist: manuell gewählt, sonst nach Zeitplan, sonst Standard."""
        if self.manual_playlist and self.manual_playlist in self._config.playlists:
            return self.manual_playlist
        now = self._wall()
        minute = now.hour * 60 + now.minute
        weekday = WEEKDAYS[now.weekday()]
        for entry in self._config.schedule:
            if entry.days and weekday not in entry.days:
                continue
            start, end = entry.minutes()
            inside = start <= minute < end if start <= end else (minute >= start or minute < end)
            if inside and self._condition(entry.when):
                return entry.playlist
        if self._config.default_playlist:
            return self._config.default_playlist
        return next(iter(self._config.playlists), None)

    def _advance(self, playlist: Playlist) -> bool:
        """Geht zum nächsten Eintrag, dessen Bedingung erfüllt ist. ``False``, wenn keiner passt."""
        count = len(playlist.items)
        if len(self._order) != count:
            self._order = list(range(count))
            if playlist.shuffle:
                random.shuffle(self._order)
        for step in range(1, count + 1):
            position = (self._position + step) % count
            item = playlist.items[self._order[position]]
            if self._is_failed(item.scene) or not self._condition(item.when):
                continue
            if position <= self._position and playlist.shuffle:
                random.shuffle(self._order)
            self._position = position
            self._item_started = self._clock()
            return True
        return False

    def tick(self, current_done: bool = False) -> Selection:
        """Liefert die jetzt gültige Auswahl. ``current_done``: die gezeigte Szene meldet sich fertig."""
        now = self._clock()

        # 1. Unterbrechungen
        if self._active is not None and self._active.started is not None:
            limit = self._active.remaining or self._active.duration or MAX_INTERRUPT_SECONDS
            if now - self._active.started >= limit or (current_done and self._active.duration is None):
                self._active = None
        if self._active is None and self._queue:
            self._queue.sort(key=lambda i: (-i.priority, i.sequence))
            self._active = self._queue.pop(0)
        if self._active is not None:
            if self._active.started is None:
                self._active.started = now
            return Selection(
                key=self._active.key,
                source="interrupt",
                transition=self._default_transition,
                definition=self._active.definition,
            )

        # 2. Angeheftete Szene
        name = self.active_playlist()
        playlist = self._config.playlists.get(name) if name else None
        brightness = playlist.brightness if playlist else None
        transition = playlist.transition if playlist else self._default_transition
        if self.pinned is not None and self.pinned in self._config.scenes:
            return Selection(self.pinned, "pinned", transition, brightness=brightness, playlist=name)

        # 3. Playlist
        if playlist is None:
            return Selection("__fallback", "fallback", self._default_transition)
        if name != self._playlist_name:
            self._playlist_name = name
            self._position = -1
            self._order = []
            self._force_next = True
        item = playlist.items[self._order[self._position]] if 0 <= self._position < len(self._order) else None
        expired = item is not None and item.duration > 0 and now - self._item_started >= item.duration
        if item is None or expired or current_done or self._force_next or self._is_failed(item.scene):
            self._force_next = False
            if not self._advance(playlist):
                return Selection("__fallback", "fallback", transition, brightness=brightness, playlist=name)
            item = playlist.items[self._order[self._position]]
        return Selection(item.scene, "playlist", transition, brightness=brightness, playlist=name)
