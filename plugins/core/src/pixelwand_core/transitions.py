"""Szenenübergänge."""

from __future__ import annotations

from typing import Literal

import numpy as np

from pixelwand_sdk import ComponentConfig, Transition


class Cut(Transition):
    def blend(self, old: np.ndarray, new: np.ndarray, progress: float, out: np.ndarray) -> None:
        out[:] = new


class Fade(Transition):
    def blend(self, old: np.ndarray, new: np.ndarray, progress: float, out: np.ndarray) -> None:
        weight = round(progress * 256)
        out[:] = ((old.astype(np.uint16) * (256 - weight) + new.astype(np.uint16) * weight) >> 8).astype(np.uint8)


class DirectionConfig(ComponentConfig):
    direction: Literal["left", "right", "up", "down"] = "left"


class Slide(Transition):
    """Die neue Szene schiebt die alte aus dem Bild."""

    Config = DirectionConfig

    def blend(self, old: np.ndarray, new: np.ndarray, progress: float, out: np.ndarray) -> None:
        height, width = out.shape[:2]
        direction = self.config.direction
        if direction in ("left", "right"):
            offset = round(progress * width)
            if offset <= 0:
                out[:] = old
            elif offset >= width:
                out[:] = new
            elif direction == "left":
                out[:, : width - offset] = old[:, offset:]
                out[:, width - offset :] = new[:, :offset]
            else:
                out[:, offset:] = old[:, : width - offset]
                out[:, :offset] = new[:, width - offset :]
        else:
            offset = round(progress * height)
            if offset <= 0:
                out[:] = old
            elif offset >= height:
                out[:] = new
            elif direction == "up":
                out[: height - offset] = old[offset:]
                out[height - offset :] = new[:offset]
            else:
                out[offset:] = old[: height - offset]
                out[:offset] = new[height - offset :]


class Wipe(Transition):
    """Die neue Szene wird über die alte aufgedeckt."""

    Config = DirectionConfig

    def blend(self, old: np.ndarray, new: np.ndarray, progress: float, out: np.ndarray) -> None:
        height, width = out.shape[:2]
        out[:] = old
        direction = self.config.direction
        if direction == "left":
            edge = round(progress * width)
            out[:, width - edge :] = new[:, width - edge :]
        elif direction == "right":
            edge = round(progress * width)
            out[:, :edge] = new[:, :edge]
        elif direction == "up":
            edge = round(progress * height)
            out[height - edge :] = new[height - edge :]
        else:
            edge = round(progress * height)
            out[:edge] = new[:edge]


class Dissolve(Transition):
    """Pixelweises Überblenden in zufälliger Reihenfolge."""

    def setup(self) -> None:
        self._threshold: np.ndarray | None = None

    def blend(self, old: np.ndarray, new: np.ndarray, progress: float, out: np.ndarray) -> None:
        shape = out.shape[:2]
        if self._threshold is None or self._threshold.shape != shape:
            self._threshold = np.random.default_rng(7).random(shape, dtype=np.float32)
        mask = self._threshold < progress
        out[:] = old
        out[mask] = new[mask]
