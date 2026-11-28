"""Beispielszene: wandernder Farbverlauf."""

import numpy as np
from pydantic import Field

from matrixd_sdk import Canvas, ComponentConfig, Scene, hsv_to_rgb


class ExampleConfig(ComponentConfig):
    speed: float = Field(0.2, ge=0, le=5)


class ExampleScene(Scene):
    Config = ExampleConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
        self._hue = (xs + ys) / (width + height)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        canvas.pixels[:] = hsv_to_rgb(self._hue + t * self.config.speed, 1.0, 1.0)
