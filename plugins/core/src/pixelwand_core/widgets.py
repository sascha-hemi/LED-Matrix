"""Dashboard-Widgets."""

from __future__ import annotations

import math
import time
from datetime import datetime

import numpy as np
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Widget, parse_color

from .scenes import format_date

WEATHER_ICONS = {
    "sunny": "sun",
    "clear-night": "moon",
    "cloudy": "cloud",
    "partlycloudy": "cloud",
    "fog": "fog",
    "rainy": "rain",
    "pouring": "rain",
    "snowy": "snow",
    "snowy-rainy": "snow",
    "hail": "snow",
    "lightning": "storm",
    "lightning-rainy": "storm",
    "windy": "cloud",
    "windy-variant": "cloud",
    "exceptional": "warning",
}


def format_power(watts: float) -> str:
    if abs(watts) >= 10_000:
        return f"{watts / 1000:.0f}kW"
    if abs(watts) >= 1000:
        return f"{watts / 1000:.1f}kW"
    return f"{watts:.0f}W"


def fit_text(canvas: Canvas, text: str, max_width: int, max_height: int, font: str = "default") -> int:
    return canvas.fit_text_size(text or " ", max(4, max_width), max(6, max_height), font)


class ClockWidgetConfig(ComponentConfig):
    format: str = "%H:%M"
    color: str = "white"
    date: bool = True
    date_color: str = "#00c8ff"
    font: str = "default"


class ClockWidget(Widget):
    Config = ClockWidgetConfig

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        now = datetime.now()
        width, height = canvas.size
        text = now.strftime(self.config.format)
        time_height = int(height * (0.55 if self.config.date else 0.8))
        size = fit_text(canvas, "8" * len(text), width - 2, time_height, self.config.font)
        y = height // 2 - (height // 8 if self.config.date else 0)
        canvas.text(width // 2, y, text, self.config.color, self.config.font, size, "center", "middle")
        if self.config.date:
            date_size = max(8, min(size // 2, height // 4))
            canvas.text(
                width // 2,
                height - 2,
                format_date(now),
                self.config.date_color,
                self.config.font,
                date_size,
                "center",
                "bottom",
            )


class TextWidgetConfig(ComponentConfig):
    text: str
    color: str = "white"
    size: int | None = Field(None, ge=6, le=100)
    font: str = "default"


class TextWidget(Widget):
    Config = TextWidgetConfig

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        text = self.ctx.ha.render(self.config.text)
        width, height = canvas.size
        size = self.config.size or fit_text(canvas, text, width - 2, height - 2, self.config.font)
        canvas.text(width // 2, height // 2, text, self.config.color, self.config.font, size, "center", "middle")


class ValueWidgetConfig(ComponentConfig):
    text: str
    label: str | None = None
    icon: str | None = None
    color: str = "white"
    label_color: str = "gray"
    font: str = "default"


class ValueWidget(Widget):
    """Icon, großer Wert und optionale Beschriftung."""

    Config = ValueWidgetConfig

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        text = self.ctx.ha.render(self.config.text)
        label = self.ctx.ha.render(self.config.label) if self.config.label else ""
        top = 1
        if self.config.icon:
            scale = max(1, min(height // 24, width // 24))
            if canvas.icon(self.config.icon, (width - 8 * scale) // 2, top, scale):
                top += 8 * scale + 2
        bottom = height - 1
        if label:
            label_size = min(max(8, min(10, height // 6)), fit_text(canvas, label, width - 2, 12, self.config.font))
            canvas.text(
                width // 2,
                bottom,
                label,
                self.config.label_color,
                self.config.font,
                label_size,
                "center",
                "bottom",
            )
            bottom -= label_size + 1
        size = fit_text(canvas, text, width - 2, min(bottom - top, height // 2), self.config.font)
        canvas.text(
            width // 2,
            (top + bottom) // 2,
            text,
            self.config.color,
            self.config.font,
            size,
            "center",
            "middle",
        )


class WeatherWidgetConfig(ComponentConfig):
    entity: str
    color: str = "white"
    detail_color: str = "#00c8ff"
    font: str = "default"


class WeatherWidget(Widget):
    """Zeigt Zustand (Icon), Temperatur und Luftfeuchte einer ``weather.*``-Entity."""

    Config = WeatherWidgetConfig

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        ha = self.ctx.ha
        condition = ha.state(self.config.entity)
        if condition is None:
            canvas.text(width // 2, height // 2, "?", "gray", size=12, align="center", valign="middle")
            return
        scale = max(1, min(height // 20, width // 20))
        icon = WEATHER_ICONS.get(condition, "cloud")
        canvas.icon(icon, (width - 8 * scale) // 2, 2, scale)
        top = 2 + 8 * scale + 2
        temperature = ha.attr(self.config.entity, "temperature")
        unit = ha.attr(self.config.entity, "temperature_unit", "°C")
        text = f"{float(temperature):.0f}{unit}" if temperature is not None else condition
        humidity = ha.attr(self.config.entity, "humidity")
        detail_size = max(8, min(10, height // 7))
        bottom = height - 1 - (detail_size + 1 if humidity is not None else 0)
        size = fit_text(canvas, text, width - 2, bottom - top, self.config.font)
        canvas.text(
            width // 2,
            (top + bottom) // 2,
            text,
            self.config.color,
            self.config.font,
            size,
            "center",
            "middle",
        )
        if humidity is not None:
            canvas.text(
                width // 2,
                height - 1,
                f"{float(humidity):.0f}%",
                self.config.detail_color,
                self.config.font,
                detail_size,
                "center",
                "bottom",
            )


class SparklineConfig(ComponentConfig):
    entity: str
    hours: float = Field(12.0, gt=0, le=168)
    color: str = "#00c8ff"
    fill: bool = True
    label: str | None = None
    unit: str = ""
    min: float | None = None
    max: float | None = None
    font: str = "default"


class SparklineWidget(Widget):
    """Verlaufskurve eines numerischen Sensors mit aktuellem Wert."""

    Config = SparklineConfig

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        ha = self.ctx.ha
        color = parse_color(self.config.color)
        current = ha.state(self.config.entity)
        header = 0
        if height >= 24:
            header = max(8, min(10, height // 5))
            label = self.config.label or ""
            if label:
                canvas.text(1, 1, label, "gray", self.config.font, header)
            try:
                value_text = f"{float(current or ''):.0f}{self.config.unit}"
            except ValueError:
                value_text = current or "-"
            canvas.text(width - 1, 1, value_text, "white", self.config.font, header, "right")
            header += 3
        samples = ha.history(self.config.entity, self.config.hours)
        plot_h = height - header - 1
        if len(samples) < 2 or plot_h < 3:
            canvas.rect(0, height - 1, width, 1, (40, 40, 45))
            return
        times = np.array([s[0] for s in samples])
        values = np.array([s[1] for s in samples])
        end = time.time()
        start = end - self.config.hours * 3600.0
        grid = np.linspace(start, end, width)
        series = np.interp(grid, times, values, left=np.nan)
        low = self.config.min if self.config.min is not None else float(np.nanmin(series))
        high = self.config.max if self.config.max is not None else float(np.nanmax(series))
        if math.isclose(low, high):
            high = low + 1.0
        dim = tuple(c // 5 for c in color)
        for x in range(width):
            if np.isnan(series[x]):
                continue
            level = (min(max(series[x], low), high) - low) / (high - low)
            y = header + plot_h - 1 - round(level * (plot_h - 1))
            if self.config.fill and y + 1 < header + plot_h:
                canvas.pixels[y + 1 : header + plot_h, x] = dim
            canvas.pixels[y, x] = color


class EnergyFlowConfig(ComponentConfig):
    pv: str | None = None
    grid: str | None = None
    battery: str | None = None
    home: str | None = None
    battery_level: str | None = None
    font: str = "default"


class EnergyFlowWidget(Widget):
    """Energiefluss: Quellen links, Haus rechts, animierte Punkte zeigen die Richtung.

    Vorzeichen: ``grid`` > 0 = Bezug, < 0 = Einspeisung. ``battery`` > 0 = Entladen, < 0 = Laden.
    """

    Config = EnergyFlowConfig

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        width, height = canvas.size
        ha = self.ctx.ha
        nodes: list[tuple[str, float, tuple[int, int, int]]] = []
        pv = ha.number(self.config.pv) if self.config.pv else 0.0
        grid = ha.number(self.config.grid) if self.config.grid else 0.0
        battery = ha.number(self.config.battery) if self.config.battery else 0.0
        if self.config.pv:
            nodes.append(("solar", pv, (255, 210, 0)))
        if self.config.battery:
            nodes.append(("battery", battery, (60, 220, 80) if battery >= 0 else (0, 200, 255)))
        if self.config.grid:
            nodes.append(("grid", grid, (255, 60, 60) if grid > 0 else (60, 220, 80)))
        home = ha.number(self.config.home) if self.config.home else max(0.0, pv + grid + battery)

        columns = len(nodes) + 1
        column_w = width / columns
        scale = max(1, min(int(column_w) // 14, height // 28))
        icon_size = 8 * scale
        text_size = max(8, min(11, height // 5))
        icon_y = max(1, (height - icon_size - text_size - 8) // 2)
        line_y = icon_y + icon_size + 3
        text_y = line_y + 4
        home_x = round(column_w * (columns - 0.5))

        for number, (icon, watts, color) in enumerate(nodes):
            cx = round(column_w * (number + 0.5))
            canvas.icon(icon, cx - icon_size // 2, icon_y, scale)
            label = format_power(abs(watts))
            size = min(text_size, fit_text(canvas, label, int(column_w) - 3, text_size + 2, self.config.font))
            canvas.text(cx, text_y, label, color, self.config.font, size, "center")
            if icon == "battery" and self.config.battery_level:
                level = ha.number(self.config.battery_level)
                canvas.text(cx, text_y + text_size + 2, f"{level:.0f}%", "gray", self.config.font, text_size, "center")
            if abs(watts) < 5:
                continue
            # Punkte laufen bei positiver Leistung zum Haus, sonst vom Haus weg
            direction = 1 if watts > 0 else -1
            span = max(1, home_x - cx)
            lane = line_y + (number % 2)
            speed = 14.0 + min(40.0, abs(watts) / 100.0)
            for dot in range(0, span, 6):
                position = int((dot + direction * t * speed) % span)
                canvas.pixel(cx + position, lane, color)
        canvas.icon("home", home_x - icon_size // 2, icon_y, scale)
        canvas.text(home_x, text_y, format_power(home), "white", self.config.font, text_size, "center")
