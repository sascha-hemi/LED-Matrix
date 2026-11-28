"""Grundszenen: Uhr, Text, Benachrichtigung, Farbe, Medien."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

import numpy as np
from PIL import Image, ImageSequence
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Scene, parse_color

WEEKDAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def format_date(now: datetime) -> str:
    return f"{WEEKDAYS[now.weekday()]} {now.day:02d}.{now.month:02d}."


class ColorConfig(ComponentConfig):
    color: str = "black"


class ColorScene(Scene):
    Config = ColorConfig

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        canvas.clear(self.config.color)


class ClockConfig(ComponentConfig):
    color: str = "white"
    accent: str = "#00c8ff"
    seconds: bool = True
    date: bool = True
    blink: bool = True
    font: str = "default"


class ClockScene(Scene):
    Config = ClockConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        probe = Canvas.new(1, 1)
        time_height = int(height * (0.5 if self.config.date else 0.7))
        self._size = probe.fit_text_size("88:88", int(width * 0.86), time_height, self.config.font)
        self._date_size = max(8, min(self._size // 3, height // 6))

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        now = datetime.now()
        width, height = canvas.size
        canvas.clear()
        colon = ":" if not self.config.blink or now.microsecond < 500_000 else " "
        center_y = height // 2 - (self._date_size // 2 + 2 if self.config.date else 0)
        # Stunden und Minuten getrennt setzen, damit der blinkende Doppelpunkt nichts verschiebt
        colon_width = canvas.text_size(":", self.config.font, self._size)[0]
        gap = max(1, self._size // 10)
        left_edge = width // 2 - colon_width // 2 - gap
        right_edge = width // 2 + (colon_width + 1) // 2 + gap
        font, size, color = self.config.font, self._size, self.config.color
        canvas.text(left_edge, center_y, f"{now.hour:02d}", color, font, size, "right", "middle")
        canvas.text(right_edge, center_y, f"{now.minute:02d}", color, font, size, "left", "middle")
        if colon == ":":
            canvas.text(width // 2, center_y, ":", self.config.accent, font, size, "center", "middle")
        if self.config.date:
            canvas.text(
                width // 2,
                center_y + self._size // 2 + 4,
                format_date(now),
                self.config.accent,
                font,
                self._date_size,
                "center",
                "top",
            )
        if self.config.seconds:
            fraction = (now.second + now.microsecond / 1e6) / 60.0
            canvas.rect(0, height - 2, width, 2, (25, 25, 30))
            canvas.rect(0, height - 2, round(width * fraction), 2, self.config.accent)


class TextConfig(ComponentConfig):
    text: str
    color: str = "white"
    background: str = "black"
    size: int | None = Field(None, ge=6, le=200)
    font: str = "default"
    scroll: Literal["auto", "always", "never"] = "auto"
    speed: float = Field(40.0, gt=0, le=500)
    repeat: int = Field(0, ge=0)


class TextScene(Scene):
    """Zeigt Text mittig; ist er breiter als die Fläche, läuft er durch."""

    Config = TextConfig

    def setup(self) -> None:
        self._loops = 0
        self._offset = 0.0
        self._static = 0.0

    def on_show(self) -> None:
        self._loops = 0
        self._offset = 0.0
        self._static = 0.0

    def _font_size(self, canvas: Canvas) -> int:
        return self.config.size or max(8, min(canvas.height // 3, 32))

    def _text_top(self, canvas: Canvas) -> int:
        return canvas.height // 2

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        canvas.clear(self.config.background)
        self._draw_text(canvas, dt, 0, canvas.width)

    def _draw_text(self, canvas: Canvas, dt: float, left: int, right: int) -> None:
        text = self.ctx.ha.render(self.config.text)
        size = self._font_size(canvas)
        text_width = canvas.text_size(text, self.config.font, size)[0]
        area = right - left
        scroll = self.config.scroll == "always" or (self.config.scroll == "auto" and text_width > area)
        y = self._text_top(canvas)
        region = canvas.sub(left, 0, area, canvas.height)
        if not scroll:
            self._static += dt
            region.text(area // 2, y, text, self.config.color, self.config.font, size, "center", "middle")
            return
        self._offset += self.config.speed * dt
        span = area + text_width
        if self._offset >= span:
            self._offset -= span
            self._loops += 1
        region.text(area - int(self._offset), y, text, self.config.color, self.config.font, size, "left", "middle")

    def done(self) -> bool:
        return self.config.repeat > 0 and self._loops >= self.config.repeat


class NotificationConfig(TextConfig):
    icon: str | None = None
    repeat: int = Field(2, ge=0)
    speed: float = Field(90.0, gt=0, le=500)
    hold: float = Field(8.0, gt=0, le=600)


class NotificationScene(TextScene):
    """Benachrichtigung: Icon links, Text daneben, farbige Linien oben und unten."""

    Config = NotificationConfig

    def done(self) -> bool:
        # Kurzer Text läuft nicht durch: nach 'hold' Sekunden ist die Meldung fertig
        return super().done() or self._static >= self.config.hold

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        canvas.clear(self.config.background)
        size = self._font_size(canvas)
        left = 0
        if self.config.icon:
            scale = max(1, min(size // 8 + 1, height // 12))
            icon_size = 8 * scale
            if canvas.icon(self.config.icon, 3, (height - icon_size) // 2, scale):
                left = icon_size + 6
        self._draw_text(canvas, dt, left, width)
        pulse = 0.6 + 0.4 * np.sin(t * 4.0)
        red, green, blue = parse_color(self.config.color)
        line = (int(red * pulse), int(green * pulse), int(blue * pulse))
        canvas.rect(0, 0, width, 2, line)
        canvas.rect(0, height - 2, width, 2, line)


class MediaConfig(ComponentConfig):
    file: str
    fit: Literal["cover", "contain", "stretch"] = "contain"
    smooth: bool = False
    speed: float = Field(1.0, gt=0, le=10)
    background: str = "black"
    max_frames: int = Field(600, ge=1, le=5000)


class MediaScene(Scene):
    """Spielt GIF/APNG/WebP-Animationen oder zeigt ein Bild."""

    Config = MediaConfig

    def setup(self) -> None:
        self._frames: list[np.ndarray] = []
        self._durations: list[float] = []
        path = self.ctx.asset(self.config.file)
        if path is None:
            raise FileNotFoundError(f"Datei nicht gefunden: {self.config.file}")
        width, height = self.ctx.size
        resample = Image.Resampling.LANCZOS if self.config.smooth else Image.Resampling.NEAREST
        with Image.open(path) as image:
            for index, frame in enumerate(ImageSequence.Iterator(image)):
                if index >= self.config.max_frames:
                    break
                self._frames.append(self._fit(frame.convert("RGBA"), width, height, resample))
                self._durations.append(max(0.02, frame.info.get("duration", 100) / 1000.0))
        self._total = sum(self._durations)
        self._ends = np.cumsum(self._durations)

    def _fit(self, frame: Image.Image, width: int, height: int, resample: Image.Resampling) -> np.ndarray:
        if self.config.fit == "stretch":
            return np.asarray(frame.resize((width, height), resample))
        ratio_w, ratio_h = width / frame.width, height / frame.height
        ratio = max(ratio_w, ratio_h) if self.config.fit == "cover" else min(ratio_w, ratio_h)
        scaled = frame.resize((max(1, round(frame.width * ratio)), max(1, round(frame.height * ratio))), resample)
        return np.asarray(scaled)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        canvas.clear(self.config.background)
        if not self._frames:
            return
        position = (t * self.config.speed) % self._total if len(self._frames) > 1 else 0.0
        index = min(int(np.searchsorted(self._ends, position, side="right")), len(self._frames) - 1)
        frame = self._frames[index]
        canvas.blit(frame, (canvas.width - frame.shape[1]) // 2, (canvas.height - frame.shape[0]) // 2)
