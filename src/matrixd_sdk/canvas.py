"""Zeichenfläche: ein numpy-RGB-Array mit Zeichenhelfern."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import numpy as np
from PIL import Image, ImageDraw

from .colors import Color, parse_color
from .fonts import FontType, get_font
from .icons import get_icon

ColorLike = str | Color | list[int]


class Canvas:
    """RGB-Zeichenfläche. ``pixels`` hat die Form (Höhe, Breite, 3), dtype uint8.

    Eine Canvas kann eine Sicht auf einen Teilbereich einer anderen sein (``sub``);
    Zeichnen wirkt dann direkt auf die übergeordnete Fläche.
    """

    def __init__(self, pixels: np.ndarray) -> None:
        if pixels.ndim != 3 or pixels.shape[2] != 3 or pixels.dtype != np.uint8:
            raise ValueError("pixels muss (H, W, 3) uint8 sein")
        self.pixels = pixels

    @classmethod
    def new(cls, width: int, height: int) -> Canvas:
        return cls(np.zeros((height, width, 3), dtype=np.uint8))

    @property
    def width(self) -> int:
        return int(self.pixels.shape[1])

    @property
    def height(self) -> int:
        return int(self.pixels.shape[0])

    @property
    def size(self) -> tuple[int, int]:
        return (self.width, self.height)

    def clear(self, color: ColorLike = (0, 0, 0)) -> None:
        self.pixels[:] = parse_color(color)

    def sub(self, x: int, y: int, width: int, height: int) -> Canvas:
        """Teilbereich als eigene Canvas (teilt sich den Speicher)."""
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + width), min(self.height, y + height)
        return Canvas(self.pixels[y0:y1, x0:x1])

    @contextmanager
    def draw(self) -> Iterator[ImageDraw.ImageDraw]:
        """Kontext mit einem Pillow-``ImageDraw``; Änderungen werden beim Verlassen übernommen."""
        image = Image.fromarray(np.ascontiguousarray(self.pixels), "RGB")
        drawer = ImageDraw.Draw(image)
        drawer.fontmode = "1"  # kein Antialiasing: scharfe Pixelkanten
        yield drawer
        self.pixels[:] = np.asarray(image)

    # --- Text -----------------------------------------------------------------

    @staticmethod
    def font(name: str = "default", size: int = 10) -> FontType:
        return get_font(name, size)

    @staticmethod
    def text_size(text: str, font: str = "default", size: int = 10) -> tuple[int, int]:
        left, top, right, bottom = get_font(font, size).getbbox(text or " ")
        return (int(right - left), int(bottom - top))

    def text(
        self,
        x: int,
        y: int,
        text: str,
        color: ColorLike = "white",
        font: str = "default",
        size: int = 10,
        align: str = "left",
        valign: str = "top",
    ) -> int:
        """Zeichnet Text. (x, y) bezieht sich auf die Ecke/Mitte der sichtbaren Glyphen. Liefert die Breite."""
        if not text:
            return 0
        fnt = get_font(font, size)
        left, top, right, bottom = fnt.getbbox(text)
        width, height = int(right - left), int(bottom - top)
        ox = x - int(left)
        oy = y - int(top)
        if align == "center":
            ox -= width // 2
        elif align == "right":
            ox -= width
        if valign == "middle":
            oy -= height // 2
        elif valign == "bottom":
            oy -= height
        with self.draw() as d:
            d.text((ox, oy), text, fill=parse_color(color), font=fnt)
        return width

    def fit_text_size(self, text: str, max_width: int, max_height: int, font: str = "default") -> int:
        """Größte Fontgröße, bei der ``text`` in die Fläche passt."""
        best = 6
        for size in range(6, max(7, max_height * 2)):
            w, h = self.text_size(text, font, size)
            if w > max_width or h > max_height:
                break
            best = size
        return best

    # --- Formen ---------------------------------------------------------------

    def pixel(self, x: int, y: int, color: ColorLike) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.pixels[y, x] = parse_color(color)

    def rect(self, x: int, y: int, width: int, height: int, color: ColorLike, fill: bool = True) -> None:
        if width <= 0 or height <= 0:
            return
        rgb = parse_color(color)
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + width), min(self.height, y + height)
        if x0 >= x1 or y0 >= y1:
            return
        if fill:
            self.pixels[y0:y1, x0:x1] = rgb
        else:
            with self.draw() as d:
                d.rectangle((x, y, x + width - 1, y + height - 1), outline=rgb)

    def line(self, x0: int, y0: int, x1: int, y1: int, color: ColorLike, width: int = 1) -> None:
        with self.draw() as d:
            d.line((x0, y0, x1, y1), fill=parse_color(color), width=width)

    def circle(self, cx: int, cy: int, radius: int, color: ColorLike, fill: bool = True) -> None:
        rgb = parse_color(color)
        box = (cx - radius, cy - radius, cx + radius, cy + radius)
        with self.draw() as d:
            if fill:
                d.ellipse(box, fill=rgb)
            else:
                d.ellipse(box, outline=rgb)

    # --- Bilder ---------------------------------------------------------------

    def blit(self, image: np.ndarray, x: int, y: int) -> None:
        """Kopiert ein RGB- oder RGBA-Array an (x, y); RGBA wird mit Alpha überblendet."""
        h, w = image.shape[:2]
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + w), min(self.height, y + h)
        if x0 >= x1 or y0 >= y1:
            return
        src = image[y0 - y : y1 - y, x0 - x : x1 - x]
        dst = self.pixels[y0:y1, x0:x1]
        if src.shape[2] == 4:
            alpha = src[..., 3:4].astype(np.uint16)
            dst[:] = ((src[..., :3].astype(np.uint16) * alpha + dst.astype(np.uint16) * (255 - alpha)) // 255).astype(
                np.uint8
            )
        else:
            dst[:] = src

    def icon(self, name: str, x: int, y: int, scale: int = 1) -> bool:
        """Zeichnet ein registriertes Icon. Liefert ``False``, wenn es das Icon nicht gibt."""
        icon = get_icon(name, scale)
        if icon is None:
            return False
        self.blit(icon, x, y)
        return True
