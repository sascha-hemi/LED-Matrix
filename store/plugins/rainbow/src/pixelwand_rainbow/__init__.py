"""Wandernder Regenbogen."""

import numpy as np
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Scene, hsv_to_rgb


class RainbowConfig(ComponentConfig):
    speed: float = Field(0.2, ge=0, le=5)
    angle: float = Field(45.0, ge=0, le=360)
    bands: float = Field(1.0, gt=0, le=10)
    saturation: float = Field(1.0, ge=0, le=1)


class RainbowScene(Scene):
    Config = RainbowConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
        angle = np.deg2rad(self.config.angle)
        self._hue = (xs * np.cos(angle) + ys * np.sin(angle)) / max(width, height) * self.config.bands

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        canvas.pixels[:] = hsv_to_rgb(self._hue - t * self.config.speed, self.config.saturation, 1.0)
