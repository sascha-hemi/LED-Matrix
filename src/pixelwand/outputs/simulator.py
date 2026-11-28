"""Simulator: zeigt die Leinwand in einem Pygame-Fenster (Entwicklung ohne Panels)."""

from __future__ import annotations

import numpy as np

from pixelwand.layout import Layout

from .base import Output


class SimulatorOutput(Output):
    name = "simulator"

    def __init__(self, scale: int = 4) -> None:
        self._scale = scale
        self._screen = None
        self._pygame = None

    def start(self, layout: Layout) -> None:
        try:
            import pygame
        except ImportError as exc:  # pragma: no cover
            raise RuntimeError("Simulator braucht pygame: 'uv sync --extra simulator'") from exc
        self._pygame = pygame
        pygame.init()
        pygame.display.set_caption("Pixelwand Simulator")
        self._screen = pygame.display.set_mode((layout.width * self._scale, layout.height * self._scale))

    def present(self, frame: np.ndarray, brightness: float) -> None:
        pygame = self._pygame
        if pygame is None or self._screen is None:
            return
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                raise KeyboardInterrupt
        shown = (frame.astype(np.float32) * (0.25 + 0.75 * brightness)).astype(np.uint8)
        surface = pygame.surfarray.make_surface(np.transpose(shown, (1, 0, 2)))
        self._screen.blit(pygame.transform.scale(surface, self._screen.get_size()), (0, 0))
        pygame.display.flip()

    def stop(self) -> None:
        if self._pygame is not None:
            self._pygame.quit()
            self._pygame = None
            self._screen = None
