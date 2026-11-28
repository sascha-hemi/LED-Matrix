"""Font-Verwaltung: eingebauter Standardfont plus Fonts aus Plugin-/Asset-Ordnern."""

from __future__ import annotations

import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import BdfFontFile, ImageFont

FontType = ImageFont.ImageFont | ImageFont.FreeTypeFont

_font_dirs: list[Path] = []


def add_font_dir(path: Path) -> None:
    """Registriert einen Ordner mit ``.ttf``, ``.otf``, ``.bdf`` oder ``.pil``-Fonts."""
    if path.is_dir() and path not in _font_dirs:
        _font_dirs.append(path)
        get_font.cache_clear()


def _find(name: str) -> Path | None:
    for directory in _font_dirs:
        for ext in (".ttf", ".otf", ".bdf", ".pil"):
            candidate = directory / f"{name}{ext}"
            if candidate.is_file():
                return candidate
    return None


def _load_bdf(path: Path) -> FontType:
    cache = Path(tempfile.gettempdir()) / "pixelwand-fonts"
    cache.mkdir(exist_ok=True)
    target = cache / path.stem
    if not target.with_suffix(".pil").exists():
        with path.open("rb") as fp:
            BdfFontFile.BdfFontFile(fp).save(str(target))
    return ImageFont.load(str(target.with_suffix(".pil")))


@lru_cache(maxsize=128)
def get_font(name: str = "default", size: int = 10) -> FontType:
    """Lädt einen Font. Unbekannte Namen fallen auf den eingebauten Font zurück."""
    if name != "default":
        path = _find(name)
        if path is not None:
            if path.suffix == ".bdf":
                return _load_bdf(path)
            if path.suffix == ".pil":
                return ImageFont.load(str(path))
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default(size)
