"""Basisklassen für Plugin-Komponenten."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict

from .canvas import Canvas


class ComponentConfig(BaseModel):
    """Basisklasse für Komponenten-Konfigurationen. Unbekannte Schlüssel sind Fehler."""

    model_config = ConfigDict(extra="forbid")


class HAView(Protocol):
    """Lesezugriff auf Home-Assistant-Zustände, gefiltert nach den Rechten des Plugins."""

    def state(self, entity_id: str, default: str | None = None) -> str | None: ...

    def attr(self, entity_id: str, name: str, default: Any = None) -> Any: ...

    def number(self, entity_id: str, default: float = 0.0) -> float: ...

    def history(self, entity_id: str, hours: float = 12.0) -> list[tuple[float, float]]: ...

    def render(self, template: str) -> str: ...


class WidgetFactory(Protocol):
    def __call__(self, type_name: str, options: dict[str, Any], size: tuple[int, int]) -> Widget: ...


@dataclass
class Context:
    """Laufzeitumgebung einer Komponente."""

    size: tuple[int, int]
    ha: HAView
    assets: Path
    storage: Path
    log: logging.Logger = field(default_factory=lambda: logging.getLogger("pixelwand.plugin"))
    create_widget: WidgetFactory | None = None
    find_asset: Callable[[str], Path | None] | None = None

    def asset(self, reference: str) -> Path | None:
        """Sucht eine Datei: im Plugin, in den Benutzer-Assets oder als ``<plugin-id>:<datei>``."""
        local = self.assets / reference
        if ":" not in reference and local.is_file():
            return local
        return self.find_asset(reference) if self.find_asset else None

    @property
    def width(self) -> int:
        return self.size[0]

    @property
    def height(self) -> int:
        return self.size[1]


class _Component:
    Config: ClassVar[type[BaseModel]] = ComponentConfig

    def __init__(self, config: Any, ctx: Context) -> None:
        self.config = config
        self.ctx = ctx

    def setup(self) -> None:
        """Einmalige Vorbereitung (Größe steht in ``self.ctx.size``)."""

    def on_resize(self, width: int, height: int) -> None:
        """Wird bei geänderter Fläche aufgerufen. Standard: neu vorbereiten."""
        self.ctx.size = (width, height)
        self.setup()


class Scene(_Component):
    """Vollflächige Szene."""

    def on_show(self) -> None:
        """Szene wird sichtbar."""

    def on_hide(self) -> None:
        """Szene wird ausgeblendet."""

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        """Zeichnet einen Frame. ``t``: Sekunden seit ``on_show``, ``dt``: Sekunden seit dem letzten Frame."""
        raise NotImplementedError

    def done(self) -> bool:
        """``True`` beendet die Szene vorzeitig (z. B. Lauftext fertig)."""
        return False


class Widget(_Component):
    """Baustein in einem Dashboard. ``render`` bekommt nur die eigene Zelle."""

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        raise NotImplementedError


class Transition(_Component):
    """Übergang zwischen zwei Szenen."""

    def blend(self, old: np.ndarray, new: np.ndarray, progress: float, out: np.ndarray) -> None:
        """Mischt ``old`` und ``new`` (H, W, 3) nach ``out``. ``progress`` läuft von 0 bis 1."""
        raise NotImplementedError
