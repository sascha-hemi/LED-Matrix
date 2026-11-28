"""pixelwand-sdk: stabile API für Plugins (Szenen, Widgets, Übergänge)."""

from .base import ComponentConfig, Context, HAView, Scene, Transition, Widget
from .canvas import Canvas
from .colors import Color, hsv_to_rgb, palette, parse_color
from .icons import ICONS, get_icon

API_VERSION = "1.0"

__all__ = [
    "API_VERSION",
    "ICONS",
    "Canvas",
    "Color",
    "ComponentConfig",
    "Context",
    "HAView",
    "Scene",
    "Transition",
    "Widget",
    "get_icon",
    "hsv_to_rgb",
    "palette",
    "parse_color",
]
