"""Deutsche Wortuhr im klassischen 11×10-Buchstabenraster."""

from datetime import datetime

from pixelwand_sdk import Canvas, ComponentConfig, Scene

GRID = [
    "ESKISTLFÜNF",
    "ZEHNZWANZIG",
    "DREIVIERTEL",
    "TGNACHVORJM",
    "HALBQZWÖLFP",
    "ZWEINSIEBEN",
    "KDREIRHFÜNF",
    "ELFNEUNVIER",
    "WACHTZEHNRS",
    "BSECHSFMUHR",
]

# Wort → (Zeile, erste Spalte, Länge)
WORDS = {
    "ES": (0, 0, 2),
    "IST": (0, 3, 3),
    "FÜNF_M": (0, 7, 4),
    "ZEHN_M": (1, 0, 4),
    "ZWANZIG": (1, 4, 7),
    "VIERTEL": (2, 4, 7),
    "NACH": (3, 2, 4),
    "VOR": (3, 6, 3),
    "HALB": (4, 0, 4),
    "UHR": (9, 8, 3),
}
HOURS = {
    1: (5, 2, 4),
    2: (5, 0, 4),
    3: (6, 1, 4),
    4: (7, 7, 4),
    5: (6, 7, 4),
    6: (9, 1, 5),
    7: (5, 5, 6),
    8: (8, 1, 4),
    9: (7, 3, 4),
    10: (8, 5, 4),
    11: (7, 0, 3),
    12: (4, 5, 5),
}
EIN = (5, 2, 3)  # "EIN UHR" statt "EINS UHR"


def lit_words(hour: int, minute: int) -> list[tuple[int, int, int]]:
    """Liefert die leuchtenden Wörter als (Zeile, Spalte, Länge)."""
    step = minute // 5
    words = [WORDS["ES"], WORDS["IST"]]
    phrases = {
        1: ["FÜNF_M", "NACH"],
        2: ["ZEHN_M", "NACH"],
        3: ["VIERTEL", "NACH"],
        4: ["ZWANZIG", "NACH"],
        5: ["FÜNF_M", "VOR", "HALB"],
        6: ["HALB"],
        7: ["FÜNF_M", "NACH", "HALB"],
        8: ["ZWANZIG", "VOR"],
        9: ["VIERTEL", "VOR"],
        10: ["ZEHN_M", "VOR"],
        11: ["FÜNF_M", "VOR"],
    }
    words += [WORDS[name] for name in phrases.get(step, [])]
    shown = hour if step < 5 else hour + 1  # ab "fünf vor halb" zählt die nächste Stunde
    shown = (shown - 1) % 12 + 1
    if step == 0:
        words.append(EIN if shown == 1 else HOURS[shown])
        words.append(WORDS["UHR"])
    else:
        words.append(HOURS[shown])
    return words


class WordClockConfig(ComponentConfig):
    color: str = "#ffd28a"
    dim: str = "#1c1c20"
    background: str = "black"
    font: str = "default"


class WordClockScene(Scene):
    Config = WordClockConfig

    def setup(self) -> None:
        width, height = self.ctx.size
        self._cell_w = width // 11
        self._cell_h = (height - 4) // 10
        self._left = (width - self._cell_w * 11) // 2
        self._size = Canvas.new(1, 1).fit_text_size("W", self._cell_w - 1, self._cell_h - 1, self.config.font)

    def render(self, canvas: Canvas, t: float, dt: float) -> None:
        now = datetime.now()
        lit = set()
        for row, column, length in lit_words(now.hour, now.minute):
            lit.update((row, column + offset) for offset in range(length))
        canvas.clear(self.config.background)
        for row, line in enumerate(GRID):
            for column, letter in enumerate(line):
                color = self.config.color if (row, column) in lit else self.config.dim
                x = self._left + column * self._cell_w + self._cell_w // 2
                y = row * self._cell_h + self._cell_h // 2
                canvas.text(x, y, letter, color, self.config.font, self._size, "center", "middle")
        # Vier Punkte am unteren Rand zeigen die Minuten zwischen den Fünferschritten
        spacing = canvas.width // 5
        for dot in range(now.minute % 5):
            canvas.rect(spacing * (dot + 1) - 1, canvas.height - 3, 3, 2, self.config.color)
