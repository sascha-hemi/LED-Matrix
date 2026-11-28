"""Farbhelfer."""

from __future__ import annotations

import numpy as np

Color = tuple[int, int, int]

_NAMED: dict[str, Color] = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "yellow": (255, 220, 0),
    "orange": (255, 140, 0),
    "cyan": (0, 200, 255),
    "magenta": (255, 0, 200),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
}


def parse_color(value: str | Color | list[int]) -> Color:
    """Wandelt ``#rrggbb``, ``#rgb``, Farbnamen oder ein Tripel in ein RGB-Tupel."""
    if isinstance(value, (tuple, list)):
        if len(value) != 3:
            raise ValueError(f"Farbe braucht 3 Komponenten: {value!r}")
        r, g, b = (max(0, min(255, int(c))) for c in value)
        return (r, g, b)
    text = value.strip().lower()
    if text in _NAMED:
        return _NAMED[text]
    if text.startswith("#"):
        digits = text[1:]
        if len(digits) == 3:
            digits = "".join(c * 2 for c in digits)
        if len(digits) == 6:
            return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16))
    raise ValueError(f"Unbekannte Farbe: {value!r}")


def hsv_to_rgb(h: np.ndarray, s: np.ndarray | float, v: np.ndarray | float) -> np.ndarray:
    """Vektorisierte HSV→RGB-Umrechnung. Eingaben 0..1, Ausgabe uint8 (..., 3)."""
    h = np.asarray(h, dtype=np.float32) % 1.0
    s = np.broadcast_to(np.asarray(s, dtype=np.float32), h.shape)
    v = np.broadcast_to(np.asarray(v, dtype=np.float32), h.shape)
    i = np.floor(h * 6.0).astype(np.int32) % 6
    f = h * 6.0 - np.floor(h * 6.0)
    p = v * (1.0 - s)
    q = v * (1.0 - f * s)
    t = v * (1.0 - (1.0 - f) * s)
    r = np.choose(i, [v, q, p, p, t, v])
    g = np.choose(i, [t, v, v, q, p, p])
    b = np.choose(i, [p, p, t, v, v, q])
    return (np.stack([r, g, b], axis=-1) * 255.0).clip(0, 255).astype(np.uint8)


_PALETTES: dict[str, list[Color]] = {
    "rainbow": [(255, 0, 0), (255, 200, 0), (0, 255, 80), (0, 160, 255), (160, 0, 255), (255, 0, 0)],
    "sunset": [(20, 0, 60), (160, 0, 120), (255, 80, 40), (255, 200, 60), (20, 0, 60)],
    "ocean": [(0, 10, 40), (0, 60, 140), (0, 180, 200), (180, 255, 240), (0, 10, 40)],
    "fire": [(0, 0, 0), (120, 0, 0), (255, 60, 0), (255, 200, 0), (255, 255, 200)],
    "forest": [(0, 20, 0), (0, 90, 30), (60, 180, 40), (200, 240, 100), (0, 20, 0)],
    "mono": [(0, 0, 0), (255, 255, 255)],
}


def palette(name: str, size: int = 256) -> np.ndarray:
    """Liefert eine Farbtabelle (size, 3) uint8 für ``name``."""
    stops = _PALETTES.get(name, _PALETTES["rainbow"])
    xs = np.linspace(0.0, 1.0, len(stops))
    pos = np.linspace(0.0, 1.0, size)
    arr = np.array(stops, dtype=np.float32)
    out = np.stack([np.interp(pos, xs, arr[:, c]) for c in range(3)], axis=-1)
    return out.astype(np.uint8)


def palette_names() -> list[str]:
    return sorted(_PALETTES)
