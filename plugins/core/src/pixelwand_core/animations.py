"""Prozedurale Animationen (numpy)."""

from __future__ import annotations

import numpy as np
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Scene, palette, parse_color


class PlasmaConfig(ComponentConfig):
    speed: float = Field(0.6, ge=0, le=10)
    scale: float = Field(1.0, gt=0, le=10)
    palette: str = "rainbow"


class PlasmaScene(Scene):
    Config = PlasmaConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        scale = self.config.scale / 16.0
        ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
        self._x, self._y = xs * scale, ys * scale
        self._radial = np.sqrt((xs - width / 2) ** 2 + (ys - height / 2) ** 2) * scale
        self._palette = palette(self.config.palette)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        time = t * self.config.speed
        value = (
            np.sin(self._x + time)
            + np.sin(self._y * 1.3 + time * 1.7)
            + np.sin((self._x + self._y) * 0.7 + time * 0.6)
            + np.sin(self._radial - time * 2.0)
        )
        index = ((value + 4.0) * 32.0 + time * 20.0).astype(np.int32) % 256
        canvas.pixels[:] = self._palette[index]


class FireConfig(ComponentConfig):
    cooling: float = Field(0.035, ge=0, le=0.5)
    intensity: float = Field(1.0, ge=0.1, le=2)
    palette: str = "fire"


class FireScene(Scene):
    Config = FireConfig
    STEP = 1.0 / 30.0

    def setup(self) -> None:
        width, height = self.ctx.size
        self._heat = np.zeros((height + 2, width), dtype=np.float32)
        self._palette = palette(self.config.palette)
        self._rng = np.random.default_rng()
        self._pending = 0.0

    def _step(self) -> None:
        heat = self._heat
        width = heat.shape[1]
        heat[-2:] = self._rng.random((2, width), dtype=np.float32) * self.config.intensity
        below = heat[1:]
        spread = (np.roll(below, 1, axis=1) + below * 2 + np.roll(below, -1, axis=1)) / 4.0
        cooling = self._rng.random(spread.shape, dtype=np.float32) * self.config.cooling * 2
        heat[:-1] = np.clip(spread - cooling * (64.0 / max(8, heat.shape[0])) * 1.2, 0.0, 1.0)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        self._pending += min(dt, 0.2)
        while self._pending >= self.STEP:
            self._pending -= self.STEP
            self._step()
        index = (np.clip(self._heat[:-2], 0.0, 1.0) * 255).astype(np.uint8)
        canvas.pixels[:] = self._palette[index]


class MatrixRainConfig(ComponentConfig):
    color: str = "#00ff46"
    speed: float = Field(1.0, gt=0, le=5)
    density: float = Field(0.5, gt=0, le=1)


class MatrixRainScene(Scene):
    Config = MatrixRainConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        self._rng = np.random.default_rng()
        self._trail = np.zeros((height, width), dtype=np.float32)
        self._head = self._rng.uniform(-height, height, width).astype(np.float32)
        self._speed = self._rng.uniform(12, 40, width).astype(np.float32)
        self._active = self._rng.random(width) < self.config.density
        self._color = np.array(parse_color(self.config.color), dtype=np.float32)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        height = self._trail.shape[0]
        self._trail *= max(0.0, 1.0 - dt * 2.2)
        previous = self._head.copy()
        self._head += self._speed * self.config.speed * dt
        columns = np.nonzero(self._active)[0]
        for column in columns:  # wenige Spalten, die Schleife ist billig
            start, end = int(max(0, previous[column])), int(min(height - 1, self._head[column]))
            if end >= start and end >= 0:
                self._trail[start : end + 1, column] = 1.0
        finished = self._head > height + 8
        count = int(finished.sum())
        if count:
            self._head[finished] = self._rng.uniform(-height / 2, 0, count)
            self._speed[finished] = self._rng.uniform(12, 40, count)
            self._active[finished] = self._rng.random(count) < self.config.density
        frame = self._trail[..., None] ** 1.6 * self._color
        heads = self._trail > 0.97
        frame[heads] = (220, 255, 220)
        canvas.pixels[:] = frame.astype(np.uint8)


class StarfieldConfig(ComponentConfig):
    stars: int = Field(250, ge=10, le=3000)
    speed: float = Field(1.0, gt=0, le=5)
    color: str = "white"


class StarfieldScene(Scene):
    Config = StarfieldConfig

    def setup(self) -> None:
        self._rng = np.random.default_rng()
        count = self.config.stars
        self._pos = self._rng.uniform(-1, 1, (count, 2)).astype(np.float32)
        self._depth = self._rng.uniform(0.05, 1, count).astype(np.float32)
        self._color = np.array(parse_color(self.config.color), dtype=np.float32)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        self._depth -= dt * 0.35 * self.config.speed
        reset = self._depth <= 0.02
        count = int(reset.sum())
        if count:
            self._pos[reset] = self._rng.uniform(-1, 1, (count, 2))
            self._depth[reset] = 1.0
        scale = max(width, height) / 2
        px = (self._pos[:, 0] / self._depth * scale + width / 2).astype(np.int32)
        py = (self._pos[:, 1] / self._depth * scale + height / 2).astype(np.int32)
        visible = (px >= 0) & (px < width) & (py >= 0) & (py < height)
        brightness = np.clip(1.2 - self._depth[visible], 0.1, 1.0)[:, None]
        canvas.pixels[:] = 0
        canvas.pixels[py[visible], px[visible]] = (self._color * brightness).astype(np.uint8)


class LifeConfig(ComponentConfig):
    cell: int = Field(2, ge=1, le=8)
    interval: float = Field(0.12, ge=0.02, le=2)
    palette: str = "ocean"


class LifeScene(Scene):
    Config = LifeConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        self._rng = np.random.default_rng()
        self._shape = (max(1, height // self.config.cell), max(1, width // self.config.cell))
        self._palette = palette(self.config.palette)
        self._pending = 0.0
        self._seed()

    def _seed(self) -> None:
        self._alive = self._rng.random(self._shape) < 0.3
        self._age = np.zeros(self._shape, dtype=np.int32)
        self._stale = 0
        self._last_count = -1

    def on_show(self) -> None:
        self._seed()

    def _step(self) -> None:
        alive = self._alive.astype(np.int8)
        neighbours = sum(
            np.roll(np.roll(alive, dy, 0), dx, 1) for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dy, dx) != (0, 0)
        )
        born = (~self._alive) & (neighbours == 3)
        survive = self._alive & ((neighbours == 2) | (neighbours == 3))
        self._age = np.where(survive, self._age + 1, 0)
        self._alive = born | survive
        count = int(self._alive.sum())
        self._stale = self._stale + 1 if abs(count - self._last_count) <= 1 else 0
        self._last_count = count
        if count == 0 or self._stale > 60:
            self._seed()

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        self._pending += min(dt, 0.5)
        while self._pending >= self.config.interval:
            self._pending -= self.config.interval
            self._step()
        index = np.where(self._alive, np.clip(60 + self._age * 12, 60, 220), 0).astype(np.uint8)
        cells = self._palette[index]
        cells[~self._alive] = 0
        cell = self.config.cell
        big = np.repeat(np.repeat(cells, cell, axis=0), cell, axis=1)
        canvas.pixels[:] = 0
        height, width = min(canvas.height, big.shape[0]), min(canvas.width, big.shape[1])
        canvas.pixels[:height, :width] = big[:height, :width]


class MetaballsConfig(ComponentConfig):
    balls: int = Field(5, ge=1, le=12)
    speed: float = Field(1.0, gt=0, le=5)
    palette: str = "sunset"


class MetaballsScene(Scene):
    Config = MetaballsConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        rng = np.random.default_rng(3)
        count = self.config.balls
        self._phase = rng.uniform(0, 6.28, (count, 2)).astype(np.float32)
        self._freq = rng.uniform(0.3, 1.1, (count, 2)).astype(np.float32)
        self._radius = rng.uniform(0.10, 0.20, count).astype(np.float32) * min(width, height)
        ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
        self._x, self._y = xs, ys
        self._palette = palette(self.config.palette)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        time = t * self.config.speed
        field = np.zeros((height, width), dtype=np.float32)
        for i in range(self.config.balls):
            cx = (np.sin(time * self._freq[i, 0] + self._phase[i, 0]) * 0.4 + 0.5) * width
            cy = (np.sin(time * self._freq[i, 1] + self._phase[i, 1]) * 0.4 + 0.5) * height
            field += self._radius[i] ** 2 / ((self._x - cx) ** 2 + (self._y - cy) ** 2 + 1.0)
        index = (np.clip(field * 0.55, 0.0, 1.0) * 255).astype(np.uint8)
        canvas.pixels[:] = self._palette[index]
