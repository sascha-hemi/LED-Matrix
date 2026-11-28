"""Web-Vorschau: hält den letzten Frame für die WebSocket-Clients der Web-UI bereit."""

from __future__ import annotations

import asyncio
import struct
import time

import numpy as np

from pixelwand.layout import Layout

from .base import Output


class WebPreviewOutput(Output):
    name = "webpreview"

    def __init__(self, fps: int = 15) -> None:
        self._interval = 1.0 / fps
        self._last = 0.0
        self._packet: bytes | None = None
        self._sequence = 0
        self._event: asyncio.Event | None = None

    def start(self, layout: Layout) -> None:
        self._packet = None

    def present(self, frame: np.ndarray, brightness: float) -> None:
        now = time.monotonic()
        if now - self._last < self._interval:
            return
        self._last = now
        height, width = frame.shape[:2]
        header = struct.pack("<HHB", width, height, max(0, min(255, round(brightness * 255))))
        self._packet = header + frame.tobytes()
        self._sequence += 1
        if self._event is not None:
            self._event.set()

    @property
    def sequence(self) -> int:
        return self._sequence

    async def next_packet(self, after: int) -> tuple[int, bytes]:
        """Wartet auf einen Frame, der neuer als ``after`` ist. Paket: Breite, Höhe (u16), Helligkeit (u8), RGB."""
        if self._event is None:
            self._event = asyncio.Event()
        while self._sequence <= after or self._packet is None:
            self._event.clear()
            await self._event.wait()
        return self._sequence, self._packet
