"""HUB75-Ausgabe über hzeller/rpi-rgb-led-matrix (nur auf dem Raspberry Pi verfügbar)."""

from __future__ import annotations

import logging
from typing import Any

import numpy as np
from PIL import Image

from pixelwand.config.models import DisplayConfig
from pixelwand.layout import Layout

from .base import Output

log = logging.getLogger(__name__)


class Hub75Output(Output):
    name = "hub75"

    def __init__(self, display: DisplayConfig) -> None:
        self._display = display
        self._matrix: Any = None
        self._offscreen: Any = None
        self._layout: Layout | None = None

    def start(self, layout: Layout) -> None:
        try:
            from rgbmatrix import RGBMatrix, RGBMatrixOptions
        except ImportError as exc:  # pragma: no cover - nur ohne Pi-Bibliothek
            raise RuntimeError(
                "Die Python-Bindings 'rgbmatrix' fehlen. Auf dem Pi hzeller/rpi-rgb-led-matrix bauen "
                "(siehe docs/hardware.md) oder einen anderen Output wählen."
            ) from exc

        self.stop()
        hw, panel = self._display.hardware, self._display.panel_type
        options = RGBMatrixOptions()
        options.rows = panel.rows
        options.cols = panel.cols
        options.chain_length = layout.chain
        options.parallel = layout.parallel
        options.hardware_mapping = hw.mapping
        options.gpio_slowdown = hw.slowdown_gpio
        options.pwm_bits = hw.pwm_bits
        options.pwm_lsb_nanoseconds = hw.pwm_lsb_nanoseconds
        options.limit_refresh_rate_hz = hw.limit_refresh_hz
        options.row_address_type = panel.row_addr_type
        options.multiplexing = panel.multiplexing
        options.led_rgb_sequence = hw.led_rgb_sequence
        options.drop_privileges = hw.drop_privileges
        if panel.panel_type:
            options.panel_type = panel.panel_type
        options.brightness = 100
        self._matrix = RGBMatrix(options=options)
        self._offscreen = self._matrix.CreateFrameCanvas()
        self._layout = layout
        log.info(
            "HUB75 gestartet: %d×%d physisch (chain=%d, parallel=%d), Leinwand %d×%d",
            layout.phys_width,
            layout.phys_height,
            layout.chain,
            layout.parallel,
            layout.width,
            layout.height,
        )

    def present(self, frame: np.ndarray, brightness: float) -> None:
        if self._matrix is None or self._layout is None:
            return
        physical = self._layout.to_physical(frame)
        # Helligkeit über den Treiber: er skaliert vor der CIE-Korrektur in voller PWM-Auflösung
        self._matrix.brightness = max(1, min(100, round(brightness * 100)))
        if brightness <= 0.004:
            physical = np.zeros_like(physical)
        self._offscreen.SetImage(Image.fromarray(physical, "RGB"), 0, 0, False)
        self._offscreen = self._matrix.SwapOnVSync(self._offscreen)

    def stop(self) -> None:
        if self._matrix is not None:
            self._matrix.Clear()
            self._matrix = None
            self._offscreen = None
