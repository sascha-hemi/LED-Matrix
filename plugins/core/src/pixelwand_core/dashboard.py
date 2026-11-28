"""Dashboard: ordnet Widgets in einem Raster an."""

from __future__ import annotations

from typing import Any

import numpy as np
from pydantic import Field

from pixelwand_sdk import Canvas, ComponentConfig, Scene, Widget


class GridConfig(ComponentConfig):
    columns: int = Field(1, ge=1, le=16)
    rows: int = Field(1, ge=1, le=16)
    gap: int = Field(1, ge=0, le=16)
    padding: int = Field(1, ge=0, le=16)


class DashboardConfig(ComponentConfig):
    layout: GridConfig = GridConfig()
    widgets: list[dict[str, Any]] = Field(min_length=1)
    background: str = "black"
    grid_color: str | None = None
    refresh: float = Field(0.1, ge=0, le=10)


class DashboardScene(Scene):
    """Jedes Widget nennt ``type``, ``cell: [Spalte, Zeile]`` und optional ``span: [Breite, Höhe]``."""

    Config = DashboardConfig

    def setup(self) -> None:
        if self.ctx.create_widget is None:
            raise RuntimeError("Dashboards brauchen die Widget-Fabrik des Kerns")
        width, height = self.ctx.size
        grid = self.config.layout
        cell_w = (width - 2 * grid.padding - (grid.columns - 1) * grid.gap) / grid.columns
        cell_h = (height - 2 * grid.padding - (grid.rows - 1) * grid.gap) / grid.rows
        self._widgets: list[tuple[Widget, tuple[int, int, int, int]]] = []
        self._failed: set[int] = set()
        for number, raw in enumerate(self.config.widgets):
            options = dict(raw)
            try:
                type_name = options.pop("type")
                column, row = options.pop("cell")
            except (KeyError, ValueError, TypeError) as exc:
                raise ValueError(f"Widget {number}: 'type' und 'cell: [Spalte, Zeile]' sind Pflicht") from exc
            span_w, span_h = options.pop("span", (1, 1))
            if not (column >= 0 and column + span_w <= grid.columns and row >= 0 and row + span_h <= grid.rows):
                raise ValueError(f"Widget {number} ({type_name}) liegt außerhalb des Rasters")
            x = round(grid.padding + column * (cell_w + grid.gap))
            y = round(grid.padding + row * (cell_h + grid.gap))
            w = round(cell_w * span_w + grid.gap * (span_w - 1))
            h = round(cell_h * span_h + grid.gap * (span_h - 1))
            widget = self.ctx.create_widget(type_name, options, (w, h))
            self._widgets.append((widget, (x, y, w, h)))
        self._cache: np.ndarray | None = None
        self._age = 0.0
        self._elapsed = 0.0

    def on_show(self) -> None:
        self._cache = None

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        self._age += dt
        self._elapsed += dt
        if self._cache is not None and self._cache.shape == canvas.pixels.shape and self._age < self.config.refresh:
            canvas.pixels[:] = self._cache
            return
        canvas.clear(self.config.background)
        for number, (widget, (x, y, w, h)) in enumerate(self._widgets):
            cell = canvas.sub(x, y, w, h)
            try:
                widget.render(cell, t, self._elapsed)
            except Exception:
                if number not in self._failed:
                    self._failed.add(number)
                    self.ctx.log.exception("Widget %d ist beim Zeichnen fehlgeschlagen", number)
                cell.icon("warning", 1, 1)
            if self.config.grid_color:
                canvas.rect(x - 1, y - 1, w + 2, h + 2, self.config.grid_color, fill=False)
        self._cache = canvas.pixels.copy()
        self._age = 0.0
        self._elapsed = 0.0
