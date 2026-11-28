"""Strombegrenzung (ABL): schätzt die Leistung je Frame und reduziert bei Bedarf die Helligkeit."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from pixelwand.config.models import PowerConfig
from pixelwand.layout import Layout


def cie_duty(brightness: float) -> np.ndarray:
    """PWM-Tastgrad (0..1) für die Werte 0..255 bei gegebener Helligkeit (0..1).

    Entspricht der CIE1931-Korrektur des Treibers: Der Strom folgt dem Tastgrad, nicht dem Pixelwert.
    """
    lightness = np.arange(256, dtype=np.float64) * (brightness * 100.0 / 255.0)
    return np.where(lightness <= 8.0, lightness / 902.3, ((lightness + 16.0) / 116.0) ** 3)


@dataclass
class PowerReport:
    total_watts: float = 0.0
    supplies: dict[str, float] = field(default_factory=dict)
    requested_brightness: float = 1.0
    effective_brightness: float = 1.0
    limited: bool = False


class PowerLimiter:
    """Hält Gesamtlimit und Netzteil-Limits gleichzeitig ein. Limits sind zur Laufzeit änderbar."""

    SEARCH_STEPS = 12
    RECOVERY_SECONDS = 0.5

    def __init__(self, config: PowerConfig, layout: Layout) -> None:
        self.enabled = config.enabled
        self.max_watts = config.max_watts
        self.supply_limits: dict[str, float] = {s.name: s.max_watts for s in config.supplies}
        self._supply_panels: dict[str, list[int]] = {s.name: list(s.panels) for s in config.supplies}
        self._idle = config.calibration.idle_watts_per_panel
        self._dynamic = max(0.0, config.calibration.watts_per_panel_white - self._idle)
        self._slices = layout.panel_slices()
        self._subpixels = [p.width * p.height * 3 for p in layout.panels]
        count = len(layout.panels)
        for name, panels in self._supply_panels.items():
            for number in panels:
                if not 0 <= number < count:
                    raise ValueError(f"Netzteil '{name}' verweist auf unbekanntes Panel {number}")
        self._scale = 1.0
        self.report = PowerReport()

    def _panel_watts(self, hist: np.ndarray, brightness: float) -> np.ndarray:
        duty = hist @ cie_duty(brightness)  # je Panel: Summe der Tastgrade
        return self._idle + self._dynamic * duty / np.array(self._subpixels)

    def _within_limits(self, watts: np.ndarray) -> bool:
        if watts.sum() > self.max_watts:
            return False
        return all(
            watts[panels].sum() <= self.supply_limits[name] for name, panels in self._supply_panels.items() if panels
        )

    def apply(self, frame: np.ndarray, brightness: float, dt: float) -> float:
        """Liefert die Helligkeit (0..1), mit der ``frame`` alle Limits einhält."""
        hist = np.stack([np.bincount(frame[rows, cols].ravel(), minlength=256) for rows, cols in self._slices]).astype(
            np.float64
        )
        target = 1.0
        if self.enabled and not self._within_limits(self._panel_watts(hist, brightness)):
            low, high = 0.0, brightness
            for _ in range(self.SEARCH_STEPS):
                mid = (low + high) / 2.0
                if self._within_limits(self._panel_watts(hist, mid)):
                    low = mid
                else:
                    high = mid
            target = low / brightness if brightness > 0 else 0.0

        if target < self._scale:
            self._scale = target  # sofort abregeln
        else:
            self._scale += (target - self._scale) * min(1.0, dt / self.RECOVERY_SECONDS)  # sanft hochregeln
        effective = brightness * self._scale

        watts = self._panel_watts(hist, effective)
        self.report = PowerReport(
            total_watts=float(watts.sum()),
            supplies={name: float(watts[panels].sum()) for name, panels in self._supply_panels.items()},
            requested_brightness=brightness,
            effective_brightness=effective,
            limited=self._scale < 0.999,
        )
        return effective
