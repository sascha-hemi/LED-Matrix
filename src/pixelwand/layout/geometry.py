"""Panel-Layout: bildet die virtuelle Leinwand auf den physischen Framebuffer ab.

Der Treiber (hzeller) erwartet ein Bild der Größe ``cols*chain × rows*parallel``.
Jede parallele Kette belegt einen Zeilenblock, jedes Panel der Kette einen Spaltenblock.
Wir berechnen einmalig eine Indextabelle und sortieren jeden Frame mit numpy um.
Das erlaubt freie Positionen, Rotation und Spiegelung unabhängig von der Treiberversion.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from pixelwand.config.models import DisplayConfig, LayoutPreset, PanelConfig
from pixelwand_sdk import Canvas


class LayoutError(Exception):
    """Layout ist widersprüchlich."""


@dataclass(frozen=True)
class ResolvedPanel:
    number: int  # laufende Nummer in der Konfiguration
    output: int
    index: int
    x: int
    y: int
    width: int  # Größe auf der Leinwand (nach Rotation)
    height: int
    rotate: int
    flip: str | None


@dataclass
class Layout:
    width: int
    height: int
    chain: int
    parallel: int
    phys_width: int
    phys_height: int
    panels: list[ResolvedPanel]
    index_map: np.ndarray  # (phys_height, phys_width) → Index in die flache Leinwand, Lücken → width*height

    def to_physical(self, frame: np.ndarray) -> np.ndarray:
        """Sortiert einen Leinwand-Frame (H, W, 3) in den physischen Framebuffer um."""
        if frame.shape[0] != self.height or frame.shape[1] != self.width:
            raise ValueError("Frame passt nicht zur Leinwand")
        flat = np.concatenate([frame.reshape(-1, 3), np.zeros((1, 3), dtype=np.uint8)])
        return flat[self.index_map]

    def panel_slices(self) -> list[tuple[slice, slice]]:
        """Bereiche der Panels auf der Leinwand als (Zeilen, Spalten)."""
        return [(slice(p.y, p.y + p.height), slice(p.x, p.x + p.width)) for p in self.panels]


def expand_preset(preset: LayoutPreset, cols: int, rows: int) -> list[PanelConfig]:
    """Erzeugt die Panel-Liste für ein Raster."""
    path: list[tuple[int, int, int]] = []  # (Spalte, Zeile, Rotation)
    by_rows = preset.wiring.startswith("rows")
    serpentine = preset.wiring.endswith("serpentine")
    outer = preset.rows if by_rows else preset.columns
    inner = preset.columns if by_rows else preset.rows
    for o in range(outer):
        reverse = serpentine and o % 2 == 1
        order = range(inner - 1, -1, -1) if reverse else range(inner)
        for i in order:
            col, row = (i, o) if by_rows else (o, i)
            # Bei Schlangenlinien-Verkabelung sind Panels der Rückrichtung um 180° gedreht montiert
            path.append((col, row, 180 if reverse and by_rows else 0))
    per_chain = math.ceil(len(path) / preset.outputs)
    panels: list[PanelConfig] = []
    for n, (col, row, rotation) in enumerate(path):
        panels.append(
            PanelConfig(
                output=n // per_chain,
                index=n % per_chain,
                x=col * cols,
                y=row * rows,
                rotate=rotation,
            )
        )
    return panels


def build_layout(display: DisplayConfig) -> Layout:
    """Baut das Layout aus der Anzeige-Konfiguration und prüft es."""
    cols, rows = display.panel_type.cols, display.panel_type.rows
    configs = display.panels or expand_preset(display.layout, cols, rows)  # type: ignore[arg-type]
    if not configs:
        raise LayoutError("Keine Panels konfiguriert")

    panels: list[ResolvedPanel] = []
    for number, cfg in enumerate(configs):
        swap = cfg.rotate in (90, 270)
        panels.append(
            ResolvedPanel(
                number=number,
                output=cfg.output,
                index=cfg.index,
                x=cfg.x,
                y=cfg.y,
                width=rows if swap else cols,
                height=cols if swap else rows,
                rotate=cfg.rotate,
                flip=cfg.flip,
            )
        )

    # Ketten müssen lückenlos ab 0 belegt sein
    by_output: dict[int, list[int]] = {}
    for p in panels:
        by_output.setdefault(p.output, []).append(p.index)
    for output, indices in by_output.items():
        if sorted(indices) != list(range(len(indices))):
            raise LayoutError(
                f"Ausgang {output}: Kettenindizes müssen lückenlos ab 0 und eindeutig sein, gefunden {sorted(indices)}"
            )

    # Überlappungen auf der Leinwand
    for a in panels:
        for b in panels:
            if a.number < b.number and (
                a.x < b.x + b.width and b.x < a.x + a.width and a.y < b.y + b.height and b.y < a.y + a.height
            ):
                raise LayoutError(f"Panel {a.number} und Panel {b.number} überlappen sich")

    width = max(p.x + p.width for p in panels)
    height = max(p.y + p.height for p in panels)
    chain = max(len(v) for v in by_output.values())
    parallel = max(by_output) + 1
    phys_w, phys_h = cols * chain, rows * parallel

    gap = width * height
    index_map = np.full((phys_h, phys_w), gap, dtype=np.int64)
    canvas_index = np.arange(width * height, dtype=np.int64).reshape(height, width)
    far_first = display.hardware.chain_order == "far_first"
    for p in panels:
        region = canvas_index[p.y : p.y + p.height, p.x : p.x + p.width]
        if p.flip == "h":
            region = region[:, ::-1]
        elif p.flip == "v":
            region = region[::-1, :]
        # Panel ist um 'rotate' Grad im Uhrzeigersinn gedreht montiert → Inhalt gegenläufig drehen
        block = np.rot90(region, k=p.rotate // 90)
        slot = (chain - 1 - p.index) if far_first else p.index
        px, py = slot * cols, p.output * rows
        index_map[py : py + rows, px : px + cols] = block

    return Layout(
        width=width,
        height=height,
        chain=chain,
        parallel=parallel,
        phys_width=phys_w,
        phys_height=phys_h,
        panels=panels,
        index_map=index_map,
    )


_IDENT_COLORS = [(255, 60, 60), (60, 255, 60), (80, 120, 255), (255, 220, 0), (255, 0, 220), (0, 220, 255)]


def render_identify(layout: Layout) -> np.ndarray:
    """Testbild: jedes Panel zeigt Nummer, Ausgang, Kettenindex und einen Pfeil nach oben."""
    canvas = Canvas.new(layout.width, layout.height)
    for p in layout.panels:
        color = _IDENT_COLORS[p.number % len(_IDENT_COLORS)]
        cell = canvas.sub(p.x, p.y, p.width, p.height)
        cell.rect(0, 0, p.width, p.height, color, fill=False)
        cx = p.width // 2
        size = max(10, min(p.width, p.height) // 3)
        cell.text(cx, p.height // 2 - size // 3, str(p.number), color, size=size, align="center", valign="middle")
        cell.text(cx, p.height - 4, f"A{p.output} K{p.index}", "white", size=9, align="center", valign="bottom")
        # Pfeil nach oben
        cell.line(cx, 3, cx, 11, "white")
        cell.line(cx, 3, cx - 3, 6, "white")
        cell.line(cx, 3, cx + 3, 6, "white")
    return canvas.pixels
