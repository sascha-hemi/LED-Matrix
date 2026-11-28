"""Eingebaute 8×8-Pixel-Icons. Plugins können weitere registrieren."""

from __future__ import annotations

import numpy as np

# Zeichen → Farbe; "." ist transparent
_PAL: dict[str, tuple[int, int, int]] = {
    "w": (255, 255, 255),
    "y": (255, 210, 0),
    "o": (255, 130, 0),
    "r": (255, 40, 40),
    "g": (60, 220, 80),
    "b": (40, 120, 255),
    "c": (0, 200, 255),
    "k": (110, 110, 120),
    "d": (60, 60, 70),
    "p": (200, 80, 255),
}

_RAW: dict[str, str] = {
    "sun": "...y....|y..y..y.|..yyy...|.yyyyyy.|yyyyyyy.|..yyy...|y..y..y.|...y....",
    "moon": "..www...|.ww.....|ww......|ww......|ww......|.ww...w.|..wwww..|........",
    "cloud": "........|..ww....|.wwwwww.|wwwwwwww|wwwwwwww|.wwwwww.|........|........",
    "rain": "..ww....|.wwwwww.|wwwwwwww|.wwwwww.|........|b..b..b.|.b..b..b|........",
    "snow": "..ww....|.wwwwww.|wwwwwwww|.wwwwww.|........|w..w..w.|..w..w..|w..w..w.",
    "storm": "..kk....|.kkkkkk.|kkkkkkkk|.kkkkkk.|...yy...|..yy....|...yy...|..y.....",
    "fog": "........|kkkkkkk.|........|.kkkkkkk|........|kkkkkkk.|........|.kkkkkkk",
    "thermometer": "...ww...|...wr...|...wr...|...wr...|...wr...|..wrrw..|..wrrw..|...ww...",
    "drop": "...b....|...b....|..bbb...|..bbb...|.bbbbb..|.bbbbb..|.bbbbb..|..bbb...",
    "bolt": "....yy..|...yy...|..yy....|.yyyyy..|...yy...|..yy....|.yy.....|.y......",
    "home": "...ww...|..wwww..|.wwwwww.|wwwwwwww|.wwwwww.|.ww..ww.|.ww..ww.|.ww..ww.",
    "bell": "...yy...|..yyyy..|..yyyy..|.yyyyyy.|.yyyyyy.|yyyyyyyy|........|...yy...",
    "washing": "wwwwwwww|w.r...cw|wwwwwwww|w..cc..w|w.cccc.w|w.cccc.w|w..cc..w|wwwwwwww",
    "battery": "..wwww..|.wwwwww.|.w....w.|.wggggw.|.wggggw.|.wggggw.|.wggggw.|.wwwwww.",
    "plug": "..w..w..|..w..w..|.wwwwww.|.wwwwww.|.wwwwww.|..wwww..|...ww...|...ww...",
    "solar": "bbbbbbbb|bwbbwbbw|bbbbbbbb|bwbbwbbw|bbbbbbbb|...kk...|...kk...|..kkkk..",
    "grid": "...kk...|..kkkk..|.k.kk.k.|kkkkkkkk|...kk...|..kkkk..|.kk..kk.|kk....kk",
    "heart": ".rr..rr.|rrrrrrrr|rrrrrrrr|rrrrrrrr|.rrrrrr.|..rrrr..|...rr...|........",
    "check": "........|.......g|......gg|g....gg.|gg..gg..|.gggg...|..gg....|........",
    "cross": "r......r|.r....r.|..r..r..|...rr...|...rr...|..r..r..|.r....r.|r......r",
    "info": "...cc...|...cc...|........|..ccc...|...cc...|...cc...|...cc...|..cccc..",
    "warning": "...yy...|...yy...|..yyyy..|..ydyy..|.yydyyy.|.yyyyyy.|yyydyyyy|yyyyyyyy",
    "mail": "........|wwwwwwww|ww....ww|w.w..w.w|w..ww..w|w......w|wwwwwwww|........",
    "music": "...wwwww|...w...w|...w...w|...w...w|.www.www|wwww.www|.ww...w.|........",
    "door": ".oooooo.|.o....o.|.o....o.|.o...yo.|.o....o.|.o....o.|.o....o.|.oooooo.",
    "car": "........|..cccc..|.cwccwc.|cccccccc|cccccccc|kk.cc.kk|kk....kk|........",
    "clock": "..wwww..|.w.w..w.|w..w...w|w..w...w|w..www.w|w......w|.w....w.|..wwww..",
    "wifi": "........|.cccccc.|c......c|..cccc..|.c....c.|...cc...|........|...cc...",
    "tv": "wwwwwwww|w......w|w.bbbb.w|w.bbbb.w|w.bbbb.w|w......w|wwwwwwww|..w..w..",
    "trash": "..kkkk..|kkkkkkkk|.k.kk.k.|.k.kk.k.|.k.kk.k.|.k.kk.k.|.k.kk.k.|.kkkkkk.",
}

ICONS: dict[str, np.ndarray] = {}


def register_icon(name: str, rows: str) -> None:
    """Registriert ein Icon aus Zeilen, getrennt durch ``|``. Ergebnis: RGBA-Array."""
    lines = rows.split("|")
    height = len(lines)
    width = max(len(line) for line in lines)
    arr = np.zeros((height, width, 4), dtype=np.uint8)
    for y, line in enumerate(lines):
        for x, ch in enumerate(line):
            if ch in _PAL:
                arr[y, x, :3] = _PAL[ch]
                arr[y, x, 3] = 255
    ICONS[name] = arr


for _name, _rows in _RAW.items():
    register_icon(_name, _rows)


def get_icon(name: str, scale: int = 1) -> np.ndarray | None:
    """Liefert ein Icon als RGBA-Array, optional ganzzahlig vergrößert."""
    icon = ICONS.get(name)
    if icon is None:
        return None
    if scale > 1:
        icon = np.repeat(np.repeat(icon, scale, axis=0), scale, axis=1)
    return icon
