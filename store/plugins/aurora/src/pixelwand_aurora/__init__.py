"""Polarlicht: zwei wogende Lichtschleier über einem Sternenhimmel."""

import numpy as np
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Scene, parse_color


class AuroraConfig(ComponentConfig):
    speed: float = Field(1.0, gt=0, le=5)
    color: str = "#28ff8c"
    accent: str = "#a040ff"
    stars: int = Field(40, ge=0, le=500)


class AuroraScene(Scene):
    Config = AuroraConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        self._x = np.arange(width, dtype=np.float32)[None, :]
        self._y = np.arange(height, dtype=np.float32)[:, None]
        self._color = np.array(parse_color(self.config.color), dtype=np.float32)
        self._accent = np.array(parse_color(self.config.accent), dtype=np.float32)
        rng = np.random.default_rng(11)
        count = self.config.stars
        self._star_x = rng.integers(0, width, count)
        self._star_y = rng.integers(0, max(1, int(height * 0.7)), count)
        self._star_phase = rng.uniform(0, 6.28, count).astype(np.float32)

    def _curtain(self, t: float, offset: float, level: float) -> np.ndarray:
        """Helligkeit eines Schleiers: scharfe Unterkante, nach oben weich auslaufend."""
        height = self.ctx.size[1]
        x = self._x / self.ctx.size[0] * 6.0
        base = height * (
            level + 0.10 * np.sin(x * 0.9 + t * 0.35 + offset) + 0.05 * np.sin(x * 2.3 - t * 0.5 + offset * 2)
        )
        above = np.clip(base - self._y, 0, None)
        below = np.clip(self._y - base, 0, None)
        glow = np.exp(-above / (height * 0.28)) * np.exp(-below / 1.5)
        rays = 0.55 + 0.45 * np.sin(x * 9.0 + np.sin(t * 0.6 + x * 0.7 + offset) * 2.5)
        return glow * rays

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        time = t * self.config.speed
        front = self._curtain(time, 0.0, 0.70)
        back = self._curtain(time * 0.7, 2.1, 0.52)
        frame = front[..., None] * self._color + back[..., None] * self._accent * 0.7
        frame += np.array([2.0, 4.0, 14.0], dtype=np.float32)  # Nachthimmel
        twinkle = 120 + 100 * np.sin(time * 2.0 + self._star_phase)
        frame[self._star_y, self._star_x] += twinkle[:, None]
        canvas.pixels[:] = np.clip(frame, 0, 255).astype(np.uint8)
