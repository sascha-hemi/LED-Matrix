from __future__ import annotations

import numpy as np
import pytest

from pixelwand.config.models import DisplayConfig
from pixelwand.core.power import PowerLimiter, cie_duty
from pixelwand.layout import build_layout


def setup(power: dict) -> tuple[PowerLimiter, np.ndarray]:
    display = DisplayConfig.model_validate(
        {
            "panel_type": {"rows": 16, "cols": 16},
            "layout": {"preset": "grid", "columns": 2, "rows": 1},
            "power": power,
            "outputs": [{"type": "null"}],
        }
    )
    layout = build_layout(display)
    return PowerLimiter(display.power, layout), np.zeros((layout.height, layout.width, 3), dtype=np.uint8)


def test_duty_curve_endpoints():
    assert cie_duty(1.0)[0] == 0.0
    assert cie_duty(1.0)[255] == pytest.approx(1.0)
    assert cie_duty(0.5)[255] < 0.25  # halbe Helligkeit braucht deutlich weniger als den halben Strom


def test_full_white_matches_calibration():
    limiter, frame = setup({"max_watts": 1000})
    frame[:] = 255
    assert limiter.apply(frame, 1.0, 0.016) == pytest.approx(1.0)
    assert limiter.report.total_watts == pytest.approx(80.0, rel=0.01)


def test_black_frame_draws_idle_power():
    limiter, frame = setup({"max_watts": 1000})
    limiter.apply(frame, 1.0, 0.016)
    assert limiter.report.total_watts == pytest.approx(3.0)


def test_total_limit_reduces_brightness():
    limiter, frame = setup({"max_watts": 30})
    frame[:] = 255
    effective = limiter.apply(frame, 1.0, 0.016)
    assert effective < 1.0
    assert limiter.report.total_watts <= 30.0
    assert limiter.report.total_watts > 28.0  # Limit wird ausgenutzt, nicht übererfüllt
    assert limiter.report.limited


def test_supply_limit_applies_even_if_total_is_fine():
    limiter, frame = setup(
        {
            "max_watts": 1000,
            "supplies": [
                {"name": "a", "panels": [0], "max_watts": 10},
                {"name": "b", "panels": [1], "max_watts": 100},
            ],
        }
    )
    frame[:, :16] = 255  # nur Panel 0 hell
    limiter.apply(frame, 1.0, 0.016)
    assert limiter.report.supplies["a"] <= 10.0
    assert limiter.report.limited


def test_limits_can_change_at_runtime_and_disable():
    limiter, frame = setup({"max_watts": 30})
    frame[:] = 255
    limiter.apply(frame, 1.0, 0.016)
    limiter.max_watts = 1000
    for _ in range(100):
        effective = limiter.apply(frame, 1.0, 0.05)
    assert effective == pytest.approx(1.0, abs=0.01)
    limiter.max_watts = 10
    limiter.enabled = False
    limiter._scale = 1.0
    assert limiter.apply(frame, 1.0, 0.016) == pytest.approx(1.0)


def test_recovery_is_gradual():
    limiter, frame = setup({"max_watts": 30})
    frame[:] = 255
    limited = limiter.apply(frame, 1.0, 0.016)
    frame[:] = 0
    after = limiter.apply(frame, 1.0, 0.016)
    assert limited < after < 1.0


def test_unknown_panel_in_supply_is_rejected():
    with pytest.raises(ValueError, match="unbekanntes Panel"):
        setup({"supplies": [{"name": "a", "panels": [7], "max_watts": 10}]})
