"""Schneefall mit drei Tiefenebenen und einer Schneedecke, die langsam wächst."""

import numpy as np
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Scene


class SnowConfig(ComponentConfig):
    flakes: int = Field(180, ge=10, le=2000)
    wind: float = Field(4.0, ge=-40, le=40)
    speed: float = Field(1.0, gt=0, le=5)
    accumulate: bool = True


class SnowScene(Scene):
    Config = SnowConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        self._rng = np.random.default_rng()
        count = self.config.flakes
        self._x = self._rng.uniform(0, width, count).astype(np.float32)
        self._y = self._rng.uniform(0, height, count).astype(np.float32)
        self._depth = self._rng.integers(0, 3, count)  # 0 = fern, 2 = nah
        self._phase = self._rng.uniform(0, 6.28, count).astype(np.float32)
        gradient = np.linspace(0, 1, height, dtype=np.float32)[:, None, None]
        top, bottom = np.array([2, 4, 16], dtype=np.float32), np.array([10, 16, 40], dtype=np.float32)
        self._sky = np.broadcast_to(top + (bottom - top) * gradient, (height, width, 3)).astype(np.uint8)
        self._ground = np.zeros(width, dtype=np.float32)

    def on_show(self) -> None:
        self._ground[:] = 0

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        fall = (8.0 + self._depth * 7.0) * self.config.speed
        self._y += fall * dt
        self._x += (self.config.wind * (0.4 + self._depth * 0.3) + np.sin(t * 1.3 + self._phase) * 3.0) * dt
        self._x %= width
        columns = self._x.astype(np.int32) % width
        floor = height - self._ground[columns]
        landed = self._y >= floor
        if landed.any():
            if self.config.accumulate:
                np.add.at(self._ground, columns[landed], 0.12)
                # Schneedecke glätten und begrenzen; ist sie hoch genug, beginnt sie von vorn
                self._ground = (np.roll(self._ground, 1) + self._ground * 2 + np.roll(self._ground, -1)) / 4
                if self._ground.max() > height * 0.3:
                    self._ground *= 0.0
            self._y[landed] = self._rng.uniform(-6, 0, int(landed.sum()))
            self._x[landed] = self._rng.uniform(0, width, int(landed.sum()))

        canvas.pixels[:] = self._sky
        rows = self._y.astype(np.int32)
        visible = (rows >= 0) & (rows < height)
        brightness = np.array([90, 160, 255], dtype=np.uint8)[self._depth[visible]]
        canvas.pixels[rows[visible], columns[visible]] = brightness[:, None]
        if self.config.accumulate:
            depth = np.ceil(self._ground).astype(np.int32)
            covered = (np.arange(height)[:, None] >= height - depth[None, :]) & (depth[None, :] > 0)
            canvas.pixels[covered] = (225, 232, 245)
