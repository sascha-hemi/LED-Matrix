from __future__ import annotations

import numpy as np
import pytest

from pixelwand.config.models import DisplayConfig
from pixelwand.layout import LayoutError, build_layout, render_identify


def display(panels: list[dict], **hardware: object) -> DisplayConfig:
    return DisplayConfig.model_validate(
        {
            "panel_type": {"rows": 8, "cols": 8},
            "panels": panels,
            "hardware": hardware,
            "outputs": [{"type": "null"}],
        }
    )


def marked(layout) -> np.ndarray:
    """Leinwand, deren Pixel ihre eigene Position kodieren (R = x, G = y)."""
    frame = np.zeros((layout.height, layout.width, 3), dtype=np.uint8)
    frame[..., 0] = np.arange(layout.width)[None, :]
    frame[..., 1] = np.arange(layout.height)[:, None]
    frame[..., 2] = 255
    return frame


def test_canvas_size_and_chains():
    layout = build_layout(
        display(
            [
                {"output": 0, "index": 0, "x": 0, "y": 0},
                {"output": 0, "index": 1, "x": 8, "y": 0},
                {"output": 1, "index": 0, "x": 16, "y": 0},
            ]
        )
    )
    assert (layout.width, layout.height) == (24, 8)
    assert (layout.chain, layout.parallel) == (2, 2)
    assert (layout.phys_width, layout.phys_height) == (16, 16)


def test_far_first_puts_controller_panel_in_last_block():
    layout = build_layout(
        display([{"output": 0, "index": 0, "x": 0, "y": 0}, {"output": 0, "index": 1, "x": 8, "y": 0}])
    )
    physical = layout.to_physical(marked(layout))
    # Panel 0 hängt direkt am Controller: seine Daten werden zuletzt getaktet (rechter Block)
    assert physical[0, 8, 0] == 0 and physical[0, 0, 0] == 8


def test_near_first_keeps_chain_order():
    layout = build_layout(
        display(
            [{"output": 0, "index": 0, "x": 0, "y": 0}, {"output": 0, "index": 1, "x": 8, "y": 0}],
            chain_order="near_first",
        )
    )
    physical = layout.to_physical(marked(layout))
    assert physical[0, 0, 0] == 0 and physical[0, 8, 0] == 8


def test_parallel_outputs_use_row_blocks():
    layout = build_layout(
        display([{"output": 0, "index": 0, "x": 0, "y": 0}, {"output": 1, "index": 0, "x": 0, "y": 8}])
    )
    physical = layout.to_physical(marked(layout))
    assert physical[0, 0, 1] == 0 and physical[8, 0, 1] == 8


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_rotation_shows_upright_image_on_rotated_panel(rotate: int):
    layout = build_layout(display([{"output": 0, "index": 0, "x": 0, "y": 0, "rotate": rotate}]))
    frame = marked(layout)
    physical = layout.to_physical(frame)
    # Ein um 'rotate' Grad im Uhrzeigersinn montiertes Panel zeigt dem Betrachter wieder das Original
    seen = np.rot90(physical, k=-(rotate // 90))
    assert np.array_equal(seen, frame)


def test_flip_mirrors_content():
    layout = build_layout(display([{"output": 0, "index": 0, "x": 0, "y": 0, "flip": "h"}]))
    frame = marked(layout)
    assert np.array_equal(layout.to_physical(frame), frame[:, ::-1])


def test_gaps_stay_dark_and_unequal_chains_work():
    layout = build_layout(
        display(
            [
                {"output": 0, "index": 0, "x": 0, "y": 0},
                {"output": 0, "index": 1, "x": 8, "y": 0},
                {"output": 1, "index": 0, "x": 24, "y": 8},
            ]
        )
    )
    assert (layout.width, layout.height) == (32, 16)
    physical = layout.to_physical(np.full((16, 32, 3), 200, dtype=np.uint8))
    assert physical[8:16, 0:8].sum() == 0  # unbelegter Kettenplatz an Ausgang 1
    assert physical[8:16, 8:16].min() == 200


def test_overlap_is_rejected():
    with pytest.raises(LayoutError, match="überlappen"):
        build_layout(display([{"output": 0, "index": 0, "x": 0, "y": 0}, {"output": 0, "index": 1, "x": 4, "y": 0}]))


def test_chain_gap_is_rejected():
    with pytest.raises(LayoutError, match="lückenlos"):
        build_layout(display([{"output": 0, "index": 0, "x": 0, "y": 0}, {"output": 0, "index": 2, "x": 8, "y": 0}]))


def test_grid_preset_serpentine():
    cfg = DisplayConfig.model_validate(
        {
            "panel_type": {"rows": 8, "cols": 8},
            "layout": {"preset": "grid", "columns": 3, "rows": 2, "wiring": "rows-serpentine", "outputs": 1},
            "outputs": [{"type": "null"}],
        }
    )
    layout = build_layout(cfg)
    assert (layout.width, layout.height, layout.chain, layout.parallel) == (24, 16, 6, 1)
    by_index = {p.index: p for p in layout.panels}
    assert (by_index[3].x, by_index[3].y, by_index[3].rotate) == (16, 8, 180)
    assert (by_index[5].x, by_index[5].y) == (0, 8)


def test_identify_frame_covers_every_panel():
    layout = build_layout(
        display([{"output": 0, "index": 0, "x": 0, "y": 0}, {"output": 1, "index": 0, "x": 8, "y": 0}])
    )
    frame = render_identify(layout)
    for rows, cols in layout.panel_slices():
        assert frame[rows, cols].any()
