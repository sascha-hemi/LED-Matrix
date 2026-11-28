"""Zeichenfläche: ein numpy-RGB-Array mit Zeichenhelfern."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw

from .colors import Color, parse_color
from .fonts import FontType, get_font
from .icons import get_icon

ColorLike = str | Color | list[int]

# Der eingebaute Font kennt keine Umlaute und nur wenige Sonderzeichen. Fehlende Zeichen werden ersetzt:
# Umlaute als Grundbuchstabe mit zwei aufgesetzten Punkten, alles andere durch eine lesbare Umschrift.
_REPLACEMENTS = {
    "ß": "ss", "–": "-", "—": "-", "€": "EUR", "×": "x", "µ": "u", "²": "2", "³": "3", "½": "1/2",
    "„": '"', "“": '"', "”": '"', "‚": ",", "‘": "'", "’": "'", "…": "...",
}  # fmt: skip
_DIAERESIS = "\u0308"


@lru_cache(maxsize=512)
def _default_has_glyph(char: str) -> bool:
    font = get_font("default", 12)
    missing = font.getmask("\u0378")  # nicht vergebener Codepunkt: so sieht ein fehlendes Zeichen aus
    mask = font.getmask(char)
    return mask.size != missing.size or bytes(mask) != bytes(missing)


def _bbox(font: FontType, text: str) -> tuple[float, float, float, float]:
    try:
        return font.getbbox(text, mode="1")
    except TypeError:  # Bitmap-Fonts kennen keinen Modus
        return font.getbbox(text)


def _advance(font: FontType, text: str) -> int:
    if not text:
        return 0
    try:
        return round(font.getlength(text, mode="1"))
    except TypeError:
        return round(font.getlength(text))


def _plain_text(text: str) -> tuple[str, list[int]]:
    """Ersetzt Zeichen, die dem eingebauten Font fehlen. Liefert den Text und die Positionen der Umlaute."""
    if text.isascii():
        return text, []
    result: list[str] = []
    umlauts: list[int] = []
    length = 0
    for char in text:
        piece = char
        if not char.isascii() and not _default_has_glyph(char):
            decomposed = unicodedata.normalize("NFD", char)
            if char in _REPLACEMENTS:
                piece = _REPLACEMENTS[char]
            elif len(decomposed) > 1 and decomposed[0].isascii():
                piece = decomposed[0]
                if _DIAERESIS in decomposed[1:]:
                    umlauts.append(length)
            else:
                piece = "?"
        result.append(piece)
        length += len(piece)
    return "".join(result), umlauts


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
    def _measure(text: str, font: str, size: int) -> tuple[FontType, str, list[int], tuple[int, int, int, int], int]:
        """Font, darstellbarer Text, Umlautpositionen, Bounding-Box und Punktgröße der Umlautpunkte."""
        fnt = get_font(font, size)
        plain, umlauts = _plain_text(text) if font == "default" else (text, [])
        # Gemessen wird im selben Modus wie gezeichnet (ohne Antialiasing), sonst stimmen die Abstände nicht
        left, top, right, bottom = (int(v) for v in _bbox(fnt, plain or " "))
        dot = max(1, round(size / 11)) if umlauts else 0
        for index in umlauts:  # Punkte über Großbuchstaben ragen über die Zeile hinaus
            top = min(top, int(_bbox(fnt, plain[index])[1]) - 2 * dot)
        return fnt, plain, umlauts, (left, top, right, bottom), dot

    @classmethod
    def text_size(cls, text: str, font: str = "default", size: int = 10) -> tuple[int, int]:
        _, _, _, (left, top, right, bottom), _ = cls._measure(text, font, size)
        return (right - left, bottom - top)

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
        fnt, plain, umlauts, (left, top, right, bottom), dot = self._measure(text, font, size)
        width, height = right - left, bottom - top
        ox = x - left
        oy = y - top
        if align == "center":
            ox -= width // 2
        elif align == "right":
            ox -= width
        if valign == "middle":
            oy -= height // 2
        elif valign == "bottom":
            oy -= height
        rgb = parse_color(color)
        with self.draw() as d:
            d.text((ox, oy), plain, fill=rgb, font=fnt)
            for index in umlauts:
                glyph_left, glyph_top, glyph_right, _ = (int(v) for v in _bbox(fnt, plain[index]))
                start = ox + _advance(fnt, plain[:index])
                glyph_width = glyph_right - glyph_left
                dots_y = oy + glyph_top - 2 * dot
                first = start + glyph_left + max(0, round(glyph_width * 0.22))
                second = start + glyph_right - max(0, round(glyph_width * 0.22)) - dot
                if second - first < dot + 1:  # schmale Zeichen: Punkte nicht verschmelzen lassen
                    first, second = start + glyph_left, start + glyph_right - dot
                for px in (first, second):
                    d.rectangle((px, dots_y, px + dot - 1, dots_y + dot - 1), fill=rgb)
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
