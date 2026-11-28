"""Ausgabe-Schnittstelle und Fabrik."""

from __future__ import annotations

import numpy as np

from pixelwand.config.models import DisplayConfig, OutputConfig
from pixelwand.layout import Layout


class Output:
    """Nimmt fertige Frames der virtuellen Leinwand entgegen."""

    name = "output"

    def start(self, layout: Layout) -> None:
        """Wird beim Start und nach jeder Layoutänderung aufgerufen."""

    def present(self, frame: np.ndarray, brightness: float) -> None:
        """Zeigt ``frame`` (H, W, 3 uint8) mit der Helligkeit 0..1."""
        raise NotImplementedError

    def stop(self) -> None:
        """Gibt Ressourcen frei."""


class NullOutput(Output):
    name = "null"

    def __init__(self) -> None:
        self.frames = 0

    def present(self, frame: np.ndarray, brightness: float) -> None:
        self.frames += 1


def create_output(config: OutputConfig, display: DisplayConfig) -> Output:
    if config.type == "hub75":
        from .hub75 import Hub75Output

        return Hub75Output(display)
    if config.type == "simulator":
        from .simulator import SimulatorOutput

        return SimulatorOutput(scale=config.scale)
    if config.type == "webpreview":
        from .webpreview import WebPreviewOutput

        return WebPreviewOutput(fps=config.fps)
    return NullOutput()
